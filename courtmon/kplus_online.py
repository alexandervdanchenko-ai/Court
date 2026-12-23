"""КонсультантПлюс онлайн (online*.consultant.ru) через браузер ego lite.

Вход: если сеанса нет, программа запускает КонсультантПлюс с флешки и нажимает в его стартовом окне «Перейти в
онлайн-версию» - комплект открывает онлайн-версию в браузере по умолчанию (ego) с доступом по ключу флешки, без
логина и пароля (kplus_local.launcher_choose). Запасной путь - вход пользователя в ego на login.consultant.ru с
отметкой «Запомнить меня». Вход хранится в профиле ego и общий для всех пространств задач, поэтому программа работает во вкладке своего пространства (мост ego.py) и окна на
экран не выводит. Страницы онлайн-версии получают данные от сервера в виде JSON - программа делает те же запросы
из своей вкладки (с её cookie), а не разбирает отображаемую страницу:

    поиск          POST online.cgi  req=query&mode=splus&content=list&SEARCHPLUS=<запрос>[&PRESET=<раздел>]
    текст          GET  online.cgi?req=doc&base=<банк>&n=<номер>[&dst=<метка>]&content=text   (карта частей + начало)
    часть текста   GET  ...&content=zone&zone=<с абзаца>-<по абзац>                           (любой диапазон абзацев)
    оглавление     GET  ...&content=contents&op=attached        (заголовки с номерами абзацев p)

Разделы быстрого поиска (PRESET): без параметра - все, 0 - законодательство, 1 - административная практика,
2 - судебная практика, 3 - консультации, 4 - формы документов.
"""
import json
import re
import time
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlencode, urlparse, parse_qs

from .consultant import ConsultantError, Doc, Quote

START = "https://login.consultant.ru/"
HOST_RE = re.compile(r"^https://online\d*\.consultant\.ru/")
PRESETS = {"all": None, "law": "0", "admin": "1", "court": "2", "consult": "3", "forms": "4"}
SECTION_NAMES = {"all": "все", "law": "законодательство", "admin": "административная практика",
                 "court": "судебная практика", "consult": "консультации", "forms": "формы документов"}
ZONE = 400                      # абзацев в одном запросе части текста
MAX_CHARS = 400000              # предел текста документа целиком (кодексы - по статьям или словам)

# кодексы: короткое имя -> запрос, по которому кодекс первым находится в быстром поиске
CODES = {
    "ТК": "Трудовой кодекс", "ГК": "Гражданский кодекс", "ГПК": "Гражданский процессуальный кодекс",
    "АПК": "Арбитражный процессуальный кодекс", "КАС": "Кодекс административного судопроизводства",
    "КОАП": "Кодекс об административных правонарушениях", "УК": "Уголовный кодекс",
    "УПК": "Уголовно-процессуальный кодекс", "СК": "Семейный кодекс", "ЖК": "Жилищный кодекс",
    "НК": "Налоговый кодекс", "ЗК": "Земельный кодекс", "БК": "Бюджетный кодекс",
    "ГРК": "Градостроительный кодекс", "ЛК": "Лесной кодекс", "ВК": "Водный кодекс",
    "УИК": "Уголовно-исполнительный кодекс", "КОНСТИТУЦИЯ": "Конституция Российской Федерации",
}


class OnlineError(ConsultantError):
    pass


class LoginRequired(OnlineError):
    pass


# ---------------------------------------------------------------- разбор ответов (без браузера)
class _Text(HTMLParser):
    """HTML части документа -> абзацы [(номер абзаца, текст, вставка КонсультантПлюс?)]. Пропускаются всплывающие
    примечания (блоки notes - ссылки «Основные изменения…», «Как кадровику…»). Вставки КонсультантПлюс - сворачиваемые
    блоки (insert PB: «Путеводители по…», «Список изменяющих документов») и строки «(см. текст в предыдущей редакции)»
    (insert pmr) - к тексту нормы не относятся: их абзацы отмечаются, чтобы по умолчанию их не выводить. Отметки об
    изменениях «(в ред. Федерального закона …)» (insert red) остаются в тексте."""

    SKIP = ("notes", "arrow", "btnExpand")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pars, self.stack, self.cur, self.skip, self.insert = [], [], None, 0, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        skip = any(c in self.SKIP for c in cls)
        if tag in ("br",):
            if self.cur is not None and not self.skip:
                self.cur[1].append("\n")
            return
        if tag in ("img", "hr", "input", "meta", "link", "wbr"):
            return
        ins = "insert" in cls and "red" not in cls     # «insert red» - отметки «(в ред. …)», их оставляем
        self.stack.append((tag, skip, ins))
        if skip:
            self.skip += 1
        if ins:
            self.insert += 1
        if a.get("parnum") is not None and not self.skip:
            self.cur = [int(a["parnum"]), [], self.insert > 0]
            self.pars.append(self.cur)

    def handle_endtag(self, tag):
        while self.stack:
            t, skip, ins = self.stack.pop()
            if skip:
                self.skip -= 1
            if ins:
                self.insert -= 1
            if t == tag:
                break

    def handle_data(self, data):
        if self.cur is not None and not self.skip:
            self.cur[1].append(data)


def paragraphs(html: str, inserts=False) -> list:
    """[(номер абзаца, текст)]; inserts - включать вставки КонсультантПлюс (путеводители, список изменяющих актов)."""
    p = _Text()
    p.feed(html or "")
    out = []
    for num, parts, ins in p.pars:
        if ins and not inserts:
            continue
        t = "".join(parts).replace("\u00a0", " ")
        t = "\n".join(re.sub(r"[ \t]+", " ", x).strip() for x in t.split("\n")).strip()
        out.append((num, t))
    return out


def plain(html: str) -> str:
    """Короткий HTML (заголовок, фрагмент) -> текст."""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", html or ""))).strip()


def join_pars(pars) -> str:
    return "\n".join(t for _n, t in pars if t)


def parse_item(it: dict, index: int = None) -> Doc:
    """Элемент списка быстрого поиска -> Doc. В title - название и строки о редакции/источнике; аннотация практики
    (Категория спора, Требования, Обстоятельства, Решение) - в annotation; фрагменты с найденными словами - в quotes."""
    lines, ann, kind, key = [], {}, "", None
    for t in it.get("title") or []:
        cls, text = t.get("class", ""), plain(t.get("html", ""))
        if not text:
            continue
        if cls == "NS":                                   # подпись поля аннотации («Решение:»)
            key = text.rstrip(":").strip()
            continue
        if key is not None and cls == "TR":
            ann[key] = text
            key = None
            continue
        if not lines and not kind and text.endswith(":") and len(text) < 60:
            kind = text.rstrip(":")                       # «Готовое решение», «Статья», «Форма»
            continue
        lines.append(text)
    quotes, contents, label = [], "", it.get("dst")
    for x in it.get("extraTitle") or []:
        text = plain(x.get("html", ""))
        if not text:
            continue
        if x.get("class") == "C":                         # найденный элемент оглавления («Статья 236. …»)
            contents = text
            label = x.get("dst") or label
        else:
            quotes.append(Quote(text=text))
    if not kind and len(lines) > 1 and lines[0].endswith(".") and len(lines[0]) < 80:   # «Путеводитель по трудовым спорам.»
        kind = lines.pop(0).rstrip(".")
    return Doc(title="\n".join(lines), bank=it.get("base", ""), num=it.get("nd"), label=label, quotes=quotes,
               contents=contents, origin="online", kind=kind, annotation=ann, index=index,
               uid=_uid(" ".join(lines)))


def _uid(text):
    m = re.search(r"УИД\s*([0-9A-ZА-Я]{2}[0-9A-ZА-Я-]{10,})", text or "")
    return m.group(1) if m else ""


def parse_list(data: dict) -> list:
    items = []
    for pane in (data.get("list") or {}).get("listpanes") or []:
        items.extend(pane.get("items") or (pane.get("block") or {}).get("items") or [])
    return [parse_item(it, i + 1) for i, it in enumerate(items)]


def article_bounds(titles: list, number) -> tuple:
    """Оглавление (attachedTitles) -> (абзац начала статьи, абзац начала следующего заголовка, название статьи)."""
    n = str(number).strip().rstrip(".")
    rx = re.compile(r"^\s*Статья\s+" + re.escape(n) + r"(\.|\s|$)")
    for i, t in enumerate(titles):
        if rx.match(t.get("name") or ""):
            start = int(t["p"])
            nxt = next((int(x["p"]) for x in titles[i + 1:] if int(x.get("p", 0)) > start), None)
            return start, nxt, (t.get("name") or "").strip()
    return None, None, ""


def code_query(code: str) -> str:
    c = (code or "").upper().replace("РФ", "").replace(" ", "").replace(".", "")
    return CODES.get(c, code)


# ---------------------------------------------------------------- работа через ego
class Online:
    """КонсультантПлюс онлайн во вкладке программы в ego."""

    def __init__(self, browser=None, flash=True):
        from . import pilot_integrations as PI
        PI.require_real(OnlineError)
        self.flash = flash              # при отсутствии сеанса - вход через флешку (кнопка «Перейти в онлайн-версию»)
        if browser is None:
            from .ego import Ego
            browser = Ego()
        self.browser = browser
        self._tab = None
        self.origin = ""
        self.rnd = ""

    # --- вкладка и сессия
    def _session(self, tab):
        from . import pilot_integrations as PI
        PI.require_real(OnlineError)
        url = tab.eval("location.href") or ""
        if HOST_RE.match(url):
            u = urlparse(url)
            self.origin = f"{u.scheme}://{u.netloc}"
            self.rnd = (parse_qs(u.query).get("rnd") or [""])[0]
            return True
        return False

    def tab(self):
        from . import pilot_integrations as PI
        PI.require_real(OnlineError)
        if self._tab is not None:
            try:
                if self._session(self._tab):
                    return self._tab
            except Exception:  # noqa — вкладку закрыли
                self._tab = None
        b = self.browser
        if not b.running():
            b.launch()
        tab = None
        for p in b.pages():
            if HOST_RE.match(p.get("url", "")):
                from .ego import EgoTab
                tab = EgoTab(b, p["label"])
                break
        if tab is None:
            tab = b.tab("https://online", url=START)
            tab.wait("document.readyState === 'complete' && /consultant\\.ru/.test(location.host)", 40)
            t0 = time.time()
            while time.time() - t0 < 20 and not self._session(tab):
                time.sleep(0.5)
        if not self._session(tab) and self.flash:
            note = self._flash_login(tab)
            if note:
                raise LoginRequired(note)
        if not self._session(tab):
            raise LoginRequired("КонсультантПлюс онлайн: нужен вход. Вставьте флешку КонсультантПлюс (программа сама "
                                "откроет онлайн-версию через неё) или войдите в ego на login.consultant.ru с отметкой "
                                "«Запомнить меня» и повторите.")
        self._tab = tab
        return tab

    def _flash_login(self, tab, timeout=60):
        from . import pilot_integrations as PI
        PI.require_real(OnlineError)
        """Вход через флешку: стартовое окно КонсультантПлюс → «Перейти в онлайн-версию». Онлайн-версия открывается в
        браузере по умолчанию; сеанс общий для профиля ego, поэтому вкладка программы после этого входит сама.
        Возвращает None при успехе или текст причины."""
        from . import kplus_local as KL
        try:
            if not KL.launcher_choose("online"):
                return ("КонсультантПлюс онлайн: стартовое окно КонсультантПлюс с флешки не появилось. "
                        "Запустите CONS.exe с флешки и нажмите «Перейти в онлайн-версию».")
        except KL.LocalError as ex:
            return f"КонсультантПлюс онлайн: нужен вход - {ex}"
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(3)
            try:
                tab.navigate(START)
                tab.wait("document.readyState === 'complete' && /consultant\\.ru/.test(location.host)", 20)
                for _ in range(10):
                    if self._session(tab):
                        return None
                    time.sleep(0.5)
            except Exception:  # noqa — страница ещё грузится
                pass
        return ("КонсультантПлюс онлайн: после «Перейти в онлайн-версию» вход не появился в ego. Проверьте, что ego - "
                "браузер по умолчанию в Windows (онлайн-версия с флешки открывается в браузере по умолчанию).")

    def _fetch(self, path, data=None, timeout=60):
        from . import pilot_integrations as PI
        PI.require_real(OnlineError)
        tab = self.tab()
        url = self.origin + "/cgi/online.cgi" + path
        opts = {"credentials": "include", "headers": {"x-requested-with": "XMLHttpRequest"}}
        if data is not None:
            opts.update(method="POST", body=urlencode(data))
            opts["headers"]["content-type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        js = ("(async () => { const r = await fetch(%s, %s); "
              "return {s: r.status, ct: r.headers.get('content-type') || '', u: r.url, b: await r.text()}; })()"
              % (json.dumps(url), json.dumps(opts)))
        r = tab.eval(js, timeout=timeout) or {}
        body = r.get("b") or ""
        if "json" not in (r.get("ct") or ""):
            if "login.consultant.ru" in (r.get("u") or "") or "LoginForm" in body:
                self._tab = None
                raise LoginRequired("КонсультантПлюс онлайн: сеанс завершён - войдите заново в ego (login.consultant.ru).")
            m = re.search(r'<span class="text">([^<]{3,200})</span>\s*<div class="details"', body)
            raise OnlineError(f"КонсультантПлюс онлайн ответил ошибкой {r.get('s')}: "
                              + (m.group(1).strip() if m else plain(body)[:200]))
        try:
            return json.loads(body)
        except ValueError:
            raise OnlineError("КонсультантПлюс онлайн: непонятный ответ сервера")

    def _q(self, **kw):
        kw["rnd"] = self.rnd
        return "?" + urlencode({k: v for k, v in kw.items() if v not in (None, "")})

    # --- поиск
    def search(self, query, section="all", limit=10):
        self.tab()
        data = {"req": "query", "mode": "splus", "content": "list", "SEARCHPLUS": query, "rnd": self.rnd}
        preset = PRESETS.get(section or "all")
        if preset is not None:
            data["PRESET"] = preset
        res = self._fetch("?rnd=" + self.rnd, data)
        docs = parse_list(res)
        return docs[:max(1, min(int(limit or 10), 100))], int((res.get("list") or {}).get("n") or len(docs))

    # --- документ
    def text_meta(self, bank, num, dst=None):
        return self._fetch(self._q(req="doc", base=bank, n=num, dst=dst, content="text"))

    def zone(self, bank, num, a, b):
        res = self._fetch(self._q(req="doc", base=bank, n=num, content="zone", zone=f"{int(a)}-{int(b)}"))
        return (res.get("text") or {}).get("content") or ""

    def contents(self, bank, num):
        res = self._fetch(self._q(req="doc", base=bank, n=num, content="contents", op="attached"))
        return (res.get("contents") or {}).get("attachedTitles") or []

    def title(self, bank, num):
        """Название документа с редакцией - из заголовка страницы документа."""
        tab = self.tab()
        url = self.origin + "/cgi/online.cgi" + self._q(req="doc", base=bank, n=num)
        html = tab.eval("fetch(%s, {credentials: 'include'}).then(r => r.text())" % json.dumps(url), timeout=60) or ""
        m = re.search(r"<title>(.*?)</title>", html, re.S)
        t = unescape(m.group(1)).strip() if m else ""
        return re.sub(r"\s*-\s*КонсультантПлюс\s*$", "", t)

    def document(self, bank, num, dst=None, max_chars=MAX_CHARS):
        """Текст документа целиком (части дозагружаются диапазонами). Возвращает dict: text, pars, size, brief."""
        meta = self.text_meta(bank, num, dst)
        zones = (meta.get("text") or {}).get("zones") or []
        last = max((int(z.get("to", 0)) for z in zones), default=0)
        have, pars, size = {}, [], 0
        for z in zones:
            if z.get("content"):
                have[int(z["from"])] = z["content"]
        pos = 0
        while pos <= last and size < max_chars:
            if pos in have:
                z = next(z for z in zones if int(z["from"]) == pos)
                html, end = have[pos], int(z["to"])
            else:
                end = min(last, pos + ZONE - 1)
                nxt = [f for f in have if pos < f <= end]
                if nxt:
                    end = min(nxt) - 1
                html = self.zone(bank, num, pos, end)
            got = paragraphs(html)
            pars.extend(got)
            size += sum(len(t) for _n, t in got)
            pos = end + 1
        text = join_pars(pars)
        out = {"text": text, "paragraphs": last + 1, "truncated": pos <= last}
        brief = meta.get("aiBrief")
        if isinstance(brief, dict):
            brief = brief.get("content") or ""
        if brief:                                          # краткий пересказ судебного акта (КонсультантПлюс)
            out["brief"] = join_pars(paragraphs(brief)) or plain(brief)
        return out

    def fragment(self, bank, num, a, b):
        return join_pars(paragraphs(self.zone(bank, num, a, b)))

    def article_text(self, bank, num, number):
        titles = self.contents(bank, num)
        start, nxt, name = article_bounds(titles, number)
        if start is None:
            return None, ""
        end = (nxt - 1) if nxt else start + 300
        return self.fragment(bank, num, start, end), name

    def find_code(self, code, number):
        """Кодекс (Doc) по короткому имени; при номере статьи - тот из найденных, где есть эта статья."""
        q = code_query(code)
        docs, _n = self.search(f"{q} статья {number}", section="law", limit=10)
        laws = [d for d in docs if d.bank == "LAW"]
        rx = re.compile(r"^\s*Статья\s+" + re.escape(str(number).strip().rstrip(".")) + r"\.")
        for d in laws:
            if d.contents and rx.match(d.contents):
                return d
        name = q.lower()
        for d in laws:
            if name.split()[0] in d.name.lower() and "кодекс" in d.name.lower() or name in d.name.lower():
                return d
        return laws[0] if laws else None

    def article(self, code, number):
        d = self.find_code(code, number)
        if d is None:
            raise OnlineError(f"КонсультантПлюс онлайн: кодекс «{code}» не найден")
        text, name = self.article_text(d.bank, d.num, number)
        if text is None:
            raise OnlineError(f"В документе «{d.name}» статья {number} не найдена")
        return {"code": code, "article": str(number), "document": d.name, "edition": d.edition, "heading": name,
                "bank": d.bank, "doc_num": d.num, "link": self.link(d.bank, d.num, d.label), "text": text,
                "source": "online"}

    def link(self, bank, num, dst=None):
        base = self.origin or "https://login.consultant.ru"
        return f"{base}/link/?req=doc&base={bank}&n={num}" + (f"&dst={dst}" if dst else "")


def status(browser=None) -> dict:
    """Готовность онлайн-режима: есть ли ego, выполнен ли вход (без открытия окон на экране)."""
    from . import pilot_integrations as PI
    if PI.active():
        return {"ego": False, "logged_in": False, "simulated": True, "note": PI.NOTICE}
    from . import ego
    st = {"ego": ego.available(), "logged_in": False}
    if not st["ego"]:
        st["note"] = "браузер ego lite не найден"
        return st
    try:
        o = Online(browser, flash=False)          # проверка без запуска КонсультантПлюс и окон на экране
        o.tab()
        st.update(logged_in=True, host=o.origin)
    except LoginRequired as ex:
        st["note"] = str(ex)
    except Exception as ex:  # noqa
        st["note"] = f"нет связи: {ex}"
    return st
