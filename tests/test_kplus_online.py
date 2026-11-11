"""КонсультантПлюс онлайн через ego (courtmon/kplus_online.py), общие инструменты (consultant_tools.py), отдельный
коннектор «consultant» (mcp_consultant.py) и его запись в настройках Claude Desktop.

Ответы сервера - сокращённые образцы настоящих ответов online11.consultant.ru (быстрый поиск, текст, часть текста,
оглавление). Браузер ego заменён поддельной вкладкой: она получает сценарий fetch и отвечает по адресу запроса."""
import json
import re

import pytest

from courtmon import claude_desktop as CD
from courtmon import consultant_tools as CT
from courtmon import kplus_online as KO

ORIGIN = "https://online11.consultant.ru"


def _span(t):
    return f'<span class="blk"><span>{t}</span></span>'


LIST_LAW = {"list": {"listpanes": [{"items": [
    {"order": 0, "number": 1, "base": "LAW", "dst": 2252, "nd": 527116, "shortTitle": "ТК РФ",
     "title": [{"class": "TH", "html": _span('"Трудовой кодекс Российской Федерации" от 30.12.2001 N 197-ФЗ')},
               {"class": "TR", "html": _span("(ред. от 25.05.2026)")}],
     "extraTitle": [{"class": "C", "dst": 2252, "html": _span("Статья 236. Материальная ответственность работодателя "
                                                              "за задержку выплаты заработной платы")}]}]}],
    "n": 1, "pageSize": 10}, "histid": "1", "cacheid": "X", "mode": "fullsplus"}

LIST_COURT = {"list": {"listpanes": [
    {"block": {"name": "Аналитические материалы КонсультантПлюс", "items": [
        {"order": 0, "number": 1, "base": "PTS", "nd": 5,
         "title": [{"class": "T", "html": _span("Путеводитель по трудовым спорам.")},
                   {"class": "TH", "html": _span("Спорные ситуации при увольнении за прогул")}],
         "extraTitle": []}]}},
    {"items": [
        {"order": 1, "number": 2, "base": "ARB", "nd": 806837,
         "title": [{"class": "TH", "html": _span("Определение Судебной коллегии по гражданским делам Верховного Суда "
                                                 "Российской Федерации от 04.03.2024 N 4-КГ23-92-К1 "
                                                 "(УИД 50RS0042-01-2022-005393-37)")},
                   {"class": "NS", "html": _span("Категория спора:")},
                   {"class": "TR", "html": _span(" Защита прав и интересов работника.")},
                   {"class": "NS", "html": _span("Решение:")},
                   {"class": "TR", "html": _span(" Дело направлено на новое рассмотрение.")}],
         "extraTitle": [{"class": "S", "html": '<span class="blk"><span>...о признании незаконным </span>'
                                               '<span class="b">увольнения</span><span> за прогул...</span></span>'}]},
        {"order": 2, "number": 3, "base": "PBI", "nd": 238014,
         "title": [{"class": "TH", "html": _span("Готовое решение:")},
                   {"class": "TH", "html": _span("Как уволить за невыход на работу")},
                   {"class": "TR", "html": _span("(КонсультантПлюс, 2026)")}],
         "extraTitle": []}]}],
    "n": 49, "pageSize": 10}, "histid": "2", "cacheid": "Y", "mode": "fullsplus"}

NOTE = ('<div class="notes"><div class="arrow"></div><div class="content"><a href="#">Основные изменения в трудовом '
        'законодательстве в 2026 году</a></div></div>')


def _par(n, text, cls="U"):
    return f'<div id="p{n}" class="{cls}" parnum="{n}">{text}</div>'


ART = (_par(4626, NOTE + "Статья 236. Материальная ответственность работодателя за задержку выплаты заработной платы",
            "U") +
       '<div class="insert PB" p="4627"><div id="hiddenText" class="newstyle h_closed"><div class="ZV"><table>'
       '<tr><td><div id="p4627" class="UV" parnum="4627">Путеводители по кадровым вопросам</div></td></tr></table>'
       '</div></div></div>' +
       '<div class="insert red pmrf" p="4627">' + _par(4627, "(в ред. Федерального закона от 30.06.2006 N 90-ФЗ)") +
       '</div><div class="insert pmr pmrl" p="4627"><div id="p4627" class="UP" parnum="4627">(см. текст в предыдущей '
       'редакции)</div></div>' +
       _par(4628, "При нарушении работодателем установленного срока выплаты заработной платы работодатель "
                  "обязан выплатить их с уплатой процентов (денежной компенсации)<br>в размере не ниже одной "
                  "сто пятидесятой ключевой ставки") +
       _par(4640, "Статья 237. Возмещение морального вреда, причиненного работнику"))

HEAD = (_par(0, '<span class="nobr">\u00a0</span>') + _par(1, "30 декабря 2001 года N 197-ФЗ<br>") +
        _par(2, NOTE + "<hr>", "U MPP") + _par(4, "ТРУДОВОЙ КОДЕКС РОССИЙСКОЙ ФЕДЕРАЦИИ", "HC"))

CONTENTS = {"contents": {"attachedTitles": [
    {"p": 4, "name": " ТРУДОВОЙ КОДЕКС РОССИЙСКОЙ ФЕДЕРАЦИИ"},
    {"p": 93, "name": " Статья 1. Цели и задачи трудового законодательства"},
    {"p": 4626, "name": " Статья 236. Материальная ответственность работодателя за задержку выплаты заработной платы"},
    {"p": 4640, "name": " Статья 237. Возмещение морального вреда, причиненного работнику"}]}}


# ---------------------------------------------------------------- разбор
def test_paragraphs_skip_notes_and_keep_breaks():
    pars = dict(KO.paragraphs(ART))
    assert pars[4626].startswith("Статья 236.") and "Основные изменения" not in pars[4626]
    assert pars[4627].startswith("(в ред.")       # «Путеводители…» и «(см. текст в предыдущей редакции)» пропущены
    assert any("Путеводители" in t for _n, t in KO.paragraphs(ART, inserts=True))
    assert "компенсации)\nв размере" in pars[4628]
    assert KO.paragraphs(HEAD)[1] == (1, "30 декабря 2001 года N 197-ФЗ")


def test_parse_list_law_and_court():
    d = KO.parse_list(LIST_LAW)[0]
    assert (d.bank, d.num, d.label, d.origin, d.index) == ("LAW", 527116, 2252, "online", 1)
    assert d.name.startswith('"Трудовой кодекс') and d.edition == "(ред. от 25.05.2026)"
    assert d.contents.startswith("Статья 236.")
    docs = KO.parse_list(LIST_COURT)
    assert [x.index for x in docs] == [1, 2, 3]
    assert docs[0].kind == "Путеводитель по трудовым спорам" and docs[0].name == "Спорные ситуации при увольнении за прогул"
    arb = docs[1]
    assert arb.annotation == {"Категория спора": "Защита прав и интересов работника.",
                              "Решение": "Дело направлено на новое рассмотрение."}
    assert arb.uid == "50RS0042-01-2022-005393-37" and "увольнения за прогул" in arb.quotes[0].text
    assert docs[2].kind == "Готовое решение" and docs[2].name == "Как уволить за невыход на работу"


def test_article_bounds_and_code_query():
    t = CONTENTS["contents"]["attachedTitles"]
    assert KO.article_bounds(t, "236")[:2] == (4626, 4640)
    assert KO.article_bounds(t, "23")[0] is None            # «Статья 236» не принимается за статью 23
    assert KO.code_query("ТК РФ") == "Трудовой кодекс" and KO.code_query("КоАП") == "Кодекс об административных правонарушениях"


# ---------------------------------------------------------------- работа через поддельную вкладку ego
class FakeTab:
    def __init__(self, url=ORIGIN + "/cgi/online.cgi?req=home&rnd=AbCdEf", logged=True):
        self.url, self.logged, self.calls = url, logged, []

    def eval(self, js, timeout=60):
        if js == "location.href":
            return self.url
        m = re.search(r'fetch\("([^"]+)"', js)
        url = m.group(1)
        opts = re.search(r'fetch\("[^"]+", (\{.*\})\); return', js)
        body = json.loads(opts.group(1)).get("body", "") if opts else ""
        self.calls.append((url, body))
        if not self.logged:
            return {"s": 200, "ct": "text/html", "u": "https://login.consultant.ru/", "b": "<form>LoginForm</form>"}
        if "content=list" in body:
            data = LIST_COURT if "PRESET=2" in body else LIST_LAW
        elif "content=contents" in url:
            data = CONTENTS
        elif "content=zone" in url:
            a, b = map(int, re.search(r"zone=(\d+)-(\d+)", url).groups())
            html = "".join(p for p in re.findall(r'<div id="p\d+".*?parnum="\d+">.*?</div>(?=<div id="p|$)', ART)
                           if a <= int(re.search(r'parnum="(\d+)"', p).group(1)) <= b)
            data = {"text": {"content": html}}
        elif "content=text" in url:
            data = {"settings": {}, "text": {"zones": [{"from": 0, "to": 4, "content": HEAD},
                                                       {"from": 5, "to": 4639}, {"from": 4640, "to": 4640}],
                                             "refPara": 0}, "aiBrief": {"content": '<div id="pa0" class="T" parnum="0">Суд указал…</div>'}}
        else:                                          # страница документа (title): сценарий возвращает текст
            return "<title>Документ - КонсультантПлюс</title>"
        return {"s": 200, "ct": "application/json;charset=utf-8", "u": url, "b": json.dumps(data, ensure_ascii=False)}


_Online = KO.Online


def online(tab):
    o = _Online(browser=object())
    o._tab = tab
    return o


def test_online_search_sections_and_session():
    tab = FakeTab()
    o = online(tab)
    docs, n = o.search("увольнение за прогул", section="court", limit=2)
    assert n == 49 and [d.bank for d in docs] == ["PTS", "ARB"]
    url, body = tab.calls[-1]
    assert url == ORIGIN + "/cgi/online.cgi?rnd=AbCdEf" and "PRESET=2" in body and "SEARCHPLUS=" in body
    o.search("ст. 236 ТК РФ")                       # «все» - без PRESET
    assert "PRESET" not in tab.calls[-1][1]


def test_online_article_and_document():
    tab = FakeTab()
    o = online(tab)
    art = o.article("ТК", "236")
    assert art["edition"] == "(ред. от 25.05.2026)" and art["text"].startswith("Статья 236.")
    assert "компенсации)\nв размере" in art["text"] and "Статья 237" not in art["text"]
    assert "zone=4626-4639" in tab.calls[-1][0]
    doc = o.document("LAW", 527116)
    assert "ТРУДОВОЙ КОДЕКС" in doc["text"] and "Статья 237" in doc["text"] and doc["brief"] == "Суд указал…"
    assert not doc["truncated"]


def test_online_login_required():
    o = online(FakeTab(logged=False))
    with pytest.raises(KO.LoginRequired):
        o.search("налоги")
    tab = FakeTab(url="https://login.consultant.ru/")
    o = KO.Online(browser=object())
    o._tab = tab
    assert not o._session(tab)


# ---------------------------------------------------------------- инструменты и коннектор
class DB:
    def __init__(self, **s):
        self.s = s

    def get_setting(self, k, d=""):
        return self.s.get(k, d)


def test_order_of_sources():
    assert CT.order(DB()) == ["local", "online", "api"]
    assert CT.order(DB(cons_auto_order="online,api")) == ["online", "api"]
    assert CT.order(DB(cons_mode="online")) == ["online"]
    assert CT.order(DB(), "api") == ["api"]


def test_tools_search_falls_back_to_online_and_open(monkeypatch, tmp_path):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    tab = FakeTab()
    monkeypatch.setattr(KO, "Online", lambda browser=None: online(tab))

    class NoFlash:
        def __init__(self, db=None):
            pass

        def search(self, *a):
            raise KO.ConsultantError("флешка не найдена")
    import courtmon.kplus_local as KL
    monkeypatch.setattr(KL, "KPlus", NoFlash)
    r = CT.t_search(DB(cons_auto_order="local,online"), {"query": "увольнение за прогул", "section": "court"})
    assert r["source"] == "online" and r["documents"][1]["annotation"]["Решение"] and "флешка" in r["skipped"][0]
    o = CT.t_open(DB(), {"index": 1, "article": "236", "find": ""})       # № 1 последнего списка - путеводитель PTS
    assert o["bank"] == "PTS" and o["source"] == "online"
    o = CT.t_open(DB(), {"bank": "LAW", "doc_num": 527116, "find": "сто пятидесятой"})
    assert o["fragments"] and "сто пятидесятой" in o["fragments"][0]
    c = CT.t_contents(DB(), {"bank": "LAW", "doc_num": 527116, "filter": "статья 236"})
    assert c["count"] == 1 and c["contents"][0]["p"] == 4626


def test_consultant_server_protocol():
    from courtmon import mcp_server as M
    from courtmon.mcp_consultant import CONSULTANT
    init = M.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, lambda: None, CONSULTANT)
    assert init["result"]["serverInfo"]["name"] == "consultant"
    tools = M.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, lambda: None, CONSULTANT)["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"consultant_search", "consultant_open", "consultant_article", "consultant_contents"} <= names
    assert "list_cases" not in names
    src = next(t for t in tools if t["name"] == "consultant_search")["inputSchema"]["properties"]["source"]["enum"]
    assert src == ["auto", "online", "api"]                    # флешка - в отдельном коннекторе
    court = M.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, lambda: None)["result"]["tools"]
    assert {"list_cases", "consultant_search", "consultant_contents"} <= {t["name"] for t in court}


def test_claude_desktop_two_connectors(tmp_path):
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir()
    entry = {"command": "C:/Программы/CourtMonitor.exe", "args": ["--mcp"]}
    cfg.write_text(json.dumps({"mcpServers": {"court-monitor": entry}}), encoding="utf-8")
    CD.install([cfg], entry)
    data = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]
    assert data["consultant"] == {"command": "C:/Программы/CourtMonitor.exe", "args": ["--mcp-consultant"]}
    assert data["consultant-flash"] == {"command": "C:/Программы/CourtMonitor.exe", "args": ["--mcp-flash"]}
    CD.uninstall([cfg])
    assert json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"] == {}


def test_flash_connector_app_on_flash(monkeypatch, tmp_path):
    """«consultant-flash»: приложение на флешке - локальная версия и онлайн-версия через флешку, без API."""
    from courtmon import mcp_server as M
    from courtmon.mcp_consultant import FLASH
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    init = M.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, lambda: None, FLASH)
    assert init["result"]["serverInfo"]["name"] == "consultant-flash"
    tools = {t["name"]: t for t in M.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, lambda: None,
                                            FLASH)["result"]["tools"]}
    assert set(tools) == {"consultant_search", "consultant_open", "consultant_article", "consultant_status",
                          "consultant_contents", "consultant_launch"}
    assert tools["consultant_search"]["inputSchema"]["properties"]["source"]["enum"] == ["auto", "local", "online"]
    assert tools["consultant_launch"]["inputSchema"]["properties"]["mode"]["enum"] == ["online", "local", "update"]

    calls = []

    class Flash:
        _last = {}

        def __init__(self, db=None):
            pass

        def search(self, query, section, limit):
            calls.append((query, section))
            return [{"index": 1, "title": "Трудовой кодекс Российской Федерации", "source": "(ред. от 25.05.2026)"}]

        def open_result(self, index, expect=None, keep_open=False):
            return {"index": index, "title": "Трудовой кодекс", "text": "Статья 81. Расторжение\nтекст", "edition": ""}
    import courtmon.kplus_local as KL
    monkeypatch.setattr(KL, "KPlus", Flash)
    monkeypatch.setattr(KO, "Online", lambda browser=None: (_ for _ in ()).throw(AssertionError("онлайн не нужен")))
    db = DB(cons_auto_order="online,api,local", cons_mode="online")      # настройки не выводят из флешки
    r = FLASH.handlers["consultant_search"](db, {"query": "ст 81 ТК", "section": "law", "source": "local"})
    assert r["source"] == "local" and calls == [("ст 81 ТК", "law")]
    o = FLASH.handlers["consultant_open"](db, {"index": 1, "find": "Расторжение"})
    assert o["source"] == "local" and o["fragments"]
    with pytest.raises(ValueError):
        FLASH.handlers["consultant_search"](db, {"query": "x", "source": "api"})
    assert (tmp_path / "consultant" / "last_search_flash.json").exists()
    st = FLASH.handlers["consultant_status"](db, {"online": False})
    assert set(st) == {"local", "auto_order"} and st["auto_order"] == ["online", "local"]
