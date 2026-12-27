"""Суды общей юрисдикции г. Москвы: портал mos-gorsud.ru.

Разметка проверена на страницах от 28.09.2026:
- карточки дел: гражданское дело первой инстанции (Бутырский районный суд), гражданское дело апелляционной
  инстанции (Московский городской суд), материал по уголовному делу (ст. 125 УПК РФ) и заявление в порядке
  исполнения по гражданскому делу (Мещанский районный суд);
- личный кабинет: «Мои документы» (подача процессуальных документов в электронном виде), «Мои ходатайства»
  (доступ к материалам судебного дела).

Карточка дела: блок .card-sud (строки .row: .left — наименование, .right — значение), вкладки
.tablist__panel («Движение дела»: история состояний и местонахождения; «Судебные заседания»; «Документы»: опись,
исполнительные документы). Ссылки на карточки вышестоящей и нижестоящей инстанций — в строках «Номер дела в суде
вышестоящей (нижестоящей) инстанции». Тексты документов — по ссылкам «Скачать файл» (…/cases/docs/content/…).

Страницы загружаются обычным запросом; если сайт вместо страницы вернёт проверку или ошибку, а окно браузера
программы (см. gas.py) открыто, страница читается в его фоновой вкладке.
"""
import base64
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

from .sudrf import checkpoint, BeautifulSoup, CaseCard, Event, SudrfError   # bs4 - при первом разборе страницы (Н15)

HOST = "mos-gorsud.ru"
BASE = "https://www.mos-gorsud.ru"
LK_DOCS = BASE + "/lk/docs/list"
LK_ACCESS = BASE + "/lk/access/list"
SEARCH = BASE + "/search"

# вид дела по адресу раздела (…/services/cases/<раздел>/details/…)
SECTION_KIND = [("criminal-materials", "Материалы по уголовным делам"), ("appeal-criminal", "Уголовные дела"),
                ("cassation-criminal", "Уголовные дела"), ("criminal", "Уголовные дела"),
                ("kas", "Административные дела (КАС РФ)"), ("appeal-admin", "Административные дела (КАС РФ)"),
                ("admin-offense", "Дела об административных правонарушениях"),
                ("administrative", "Дела об административных правонарушениях"),
                ("civil", "Гражданские дела")]


_MOS_HOSTS = frozenset(("mos-gorsud.ru", "www.mos-gorsud.ru", "m.mos-gorsud.ru"))
_CARD_PATH = re.compile(r"/(?:mgs|(?:rs|ms)/[\w-]+)/services/cases/[\w-]+/details/[\w-]+/?\Z")
_DOC_PATH = re.compile(r"/(?:mgs|(?:rs|ms)/[\w-]+)/cases/docs/content/[\w-]+/?\Z")


def is_mos(url):
    if not isinstance(url, str) or any(ch.isspace() or ch == "\\" or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return False
    try:
        p = urlparse(url or "")
        return (p.scheme in ("http", "https") and p.hostname in _MOS_HOSTS
                and p.username is None and p.password is None and p.port is None
                and not p.params and not p.fragment)
    except ValueError:
        return False


def canonical_card_url(url):
    """Official desktop route for card links from mobile/legacy/search pages."""
    if not is_mos(url):
        return None
    p = urlparse(url)
    return BASE + p.path.rstrip("/") if _CARD_PATH.fullmatch(p.path) else None


def canonical_doc_url(url):
    """Only public MGS court-card document routes, no query/token/userinfo."""
    if not is_mos(url):
        return None
    p = urlparse(url)
    return BASE + p.path.rstrip("/") if not p.query and _DOC_PATH.fullmatch(p.path) else None


def is_card_url(url):
    return canonical_card_url(url) is not None


def is_doc_url(url):
    return canonical_doc_url(url) is not None

def court_path(url):
    """«/rs/butyrskij» или «/mgs» — раздел суда на портале."""
    parts = [p for p in urlparse(url or "").path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("rs", "ms"):
        return f"/{parts[0]}/{parts[1]}"
    if parts and parts[0] == "mgs":
        return "/mgs"
    return ""


def court_url(url):
    p = court_path(url)
    return BASE + p if p else ""


def section_of(url):
    m = re.search(r"/services/cases/([\w-]+)/details/", url or "")
    return m.group(1) if m else ""


def instance_of(url):
    s = section_of(url)
    if s.startswith("appeal"):
        return "Апелляция"
    if s.startswith("cassation"):
        return "Кассация"
    return "Первая инстанция"


def _t(el):
    if el is None:
        return ""
    for x in el.select(".copy__copy, .copy__copied, .hint"):
        x.decompose()
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).replace(" ,", ",").strip()


DATE_TAIL = re.compile(r",?\s*(\d{2}\.\d{2}\.\d{4})\s*$")


def _split_date(value):
    """«Удовлетворено, 23.12.2025» -> («Удовлетворено», «23.12.2025»)."""
    m = DATE_TAIL.search(value or "")
    if not m:
        return (value or "").strip(), ""
    return value[:m.start()].strip(" ,"), m.group(1)


def _parties(right):
    """«<p>Истец</p>Иванов И.И.<br/>…» -> [(ИСТЕЦ, Иванов И.И.), …]; текст между переводами строк — одна запись."""
    out, role, buf = [], "", []

    def flush():
        text = re.sub(r"\s+", " ", " ".join(buf)).strip()
        if text:
            out.append((role or "УЧАСТНИК", text))
        buf.clear()
    for node in right.children:
        name = getattr(node, "name", None)
        if name == "p":
            flush()
            role = _t(node).upper()
        elif name == "br":
            flush()
        else:
            buf.append(node.get_text(" ", strip=True) if name else str(node))
    flush()
    return out


def _rows(table):
    heads = [_t(th).lower() for th in table.select("thead th")]
    rows = []
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        rows.append(([_t(td) for td in tds], tr))
    return heads, rows


def _col(heads, row, *keys):
    for i, h in enumerate(heads):
        if any(k in h for k in keys) and i < len(row):
            return row[i]
    return ""


def parse_card(html, url):
    """Карточка дела mos-gorsud.ru -> CaseCard (те же поля, что и для сайтов sudrf.ru)."""
    soup = BeautifulSoup(html or "", "lxml")
    for x in soup(["script", "style", "svg", "noscript"]):
        x.decompose()
    box = soup.select_one(".card-sud")
    if box is None:
        if re.search(r"Доступ ограничен|Access denied|DDoS|проверк\w+ браузер", html or "", re.I):
            raise SudrfError("Сайт mos-gorsud.ru запросил проверку браузера.")
        raise SudrfError("Страница не похожа на карточку дела mos-gorsud.ru (возможно, сайт изменил разметку).")
    card = CaseCard(url=url, layout="mos")
    crumbs = [(_t(li), (li.find("a") or {}).get("href", "") if li.find("a") else "") for li in soup.select("ul.breadcrumb li")]
    court = next(((t, h) for t, h in crumbs if re.search(r"\bсуд\b", t, re.I)), ("", ""))
    card.court_name = court[0]
    section = next((t for t, _h in crumbs if t.startswith("Информация по") and "судебным делам" not in t), "")
    inst = instance_of(url)
    card.instance = inst
    kind = next((k for key, k in SECTION_KIND if key in section_of(url)), "")
    # заголовок в том виде, в каком его понимает классификатор картотек (вид дела и инстанция)
    card.title = f"{section or kind} — " + {"Первая инстанция": "первая инстанция", "Апелляция": "апелляция",
                                            "Кассация": "кассация"}[inst]
    links = []
    for row in box.select(".row"):
        left, right = row.select_one(".left"), row.select_one(".right")
        if left is None or right is None:
            continue
        label = _t(left).replace("Cудья", "Судья")          # на сайте в слове «Судья» латинская «C»
        a = right.find("a", href=True)
        if label in ("Стороны", "Заявитель", "Лица", "Участники", "Подсудимый", "Лицо, в отношении которого ведется производство"):
            parts = _parties(right)
            if label != "Стороны" and parts and parts[0][0] == "УЧАСТНИК":
                parts = [(label.upper(), n) for _r, n in parts]
            card.parties += parts
            continue
        value = _t(right)
        card.info[label] = value
        if a is not None and is_card_url(urljoin(url, a["href"])):
            links.append((label, canonical_card_url(urljoin(url, a["href"]))))
        if label.startswith("Номер дела") or label.startswith("Номер жалобы"):
            if "связанного" in label or "инстанции" in label:
                continue
            main = re.split(r"\s*[∼~]\s*|\s+\(", value)
            card.number = main[0].strip()
            rest = value[len(main[0]):].strip(" ∼~()")
            if rest:
                card.info["Номер материала (жалобы)" if "∼" in value or "~" in value else "Прежний номер"] = rest.strip(" ∼~()")
    card.links = links
    info = card.info
    # единые наименования сведений (как на сайтах sudrf.ru): дата поступления, судья, результат, первая инстанция
    for k in ("Дата поступления", "Дата регистрации", "Дата поступления дела в апелляционную инстанцию",
              "Дата поступления дела в кассационную инстанцию"):
        if info.get(k):
            info.setdefault("Дата поступления", info[k])
            break
    for k in ("Решение первой инстанции", "Результат рассмотрения", "Решение по заявлению", "Решение суда"):
        if info.get(k):
            res, when = _split_date(info[k])
            if k != "Результат рассмотрения":
                info["Результат рассмотрения"] = res
            else:
                info[k] = res
            if when:
                info["Дата рассмотрения"] = when
            break
    if not info.get("Дата рассмотрения"):
        for k in ("Дата рассмотрения дела в первой инстанции", "Дата окончания"):
            if info.get(k):
                info["Дата рассмотрения"] = info[k]
                break
    lower_num = info.get("Номер дела в суде нижестоящей инстанции")
    if lower_num:
        info["Номер дела в первой инстанции"] = lower_num
    lower = info.get("Суд первой инстанции, судья")
    if lower:
        m = re.match(r"(.+?)\s*\((.+)\)\s*$", lower)
        info["Суд (судебный участок) первой инстанции"] = (m.group(1) if m else lower).strip()
        if m:
            info["Судья первой инстанции"] = m.group(2).strip()

    # вкладки
    panels = soup.select("li.tablist__panel")
    names = {li.get("data-tab"): _t(li).upper() for li in soup.select("li.tablist__tab")}
    states = []
    for p in panels:
        tab = names.get(p.get("data-tab"), "")
        if tab:
            card.tabs.append(tab)
            if not p.find("table") and len(_t(p)) <= len(tab) + 40:
                card.empty_tabs.append(tab)
        for table in p.find_all("table"):
            heads, rows = _rows(table)
            h = " ".join(heads)
            if "состояние" in h:
                for c, _tr in rows:
                    if c and c[0]:
                        ev = Event(_col(heads, c, "состояние"), _col(heads, c, "дата"), basis=_col(heads, c, "основание"))
                        card.events.append(ev)
                        states.append(ev)
            elif "местонахождение" in h:
                for c, _tr in rows:
                    if c and c[0]:
                        card.events.append(Event("Местонахождение дела: " + _col(heads, c, "местонахождение"),
                                                 _col(heads, c, "дата"), note=_col(heads, c, "комментарий")))
            elif "зал" in h or "стадия" in h:
                for c, _tr in rows:
                    when = _col(heads, c, "дата и время", "дата")
                    if not when:
                        continue
                    d, _s, tm = when.partition(" ")
                    # Some public layouts use separate date and time columns.
                    if not tm.strip():
                        tm = c[heads.index("время")] if "время" in heads and heads.index("время") < len(c) else ""
                    hall = _col(heads, c, "зал")
                    card.events.append(Event(_col(heads, c, "стадия") or "Судебное заседание", d, tm.strip(),
                                             f"зал {hall}" if hall else "", _col(heads, c, "результат"),
                                             _col(heads, c, "основание"), _col(heads, c, "тип")))
            elif "вид документа" in h:
                for c, tr in rows:
                    kind_ = _col(heads, c, "вид документа")
                    when = _col(heads, c, "дата документа", "дата")
                    if not kind_:
                        continue
                    a = next((x for x in tr.find_all("a", href=True) if is_doc_url(urljoin(url, x["href"]))), None)
                    prohibited = tr.find("a", class_="jsProhibitedAct") is not None
                    card.events.append(Event("Документ: " + kind_, when, note="публикация запрещена" if prohibited else ""))
                    if a is not None and not prohibited:
                        href = canonical_doc_url(urljoin(url, a["href"]))
                        name = f"{kind_} от {when}" if when else kind_
                        if href not in [x[1] for x in card.acts]:
                            card.acts.append((name, href))
            elif "серия" in h or "исполнени" in h or "бланка" in h:
                n = 0
                for c, _tr in rows:
                    parts = [x for x in (_col(heads, c, "наименование"), _col(heads, c, "серия"), _col(heads, c, "номер документа"),
                                         _col(heads, c, "статус"), _col(heads, c, "кому")) if x]
                    if parts:
                        n += 1
                        card.info[f"Исполнительный лист {n}"] = "; ".join(parts)
    # результат для материалов без строки «Решение…»: состояние на дату рассмотрения
    if not info.get("Результат рассмотрения") and info.get("Дата рассмотрения"):
        same = [e for e in states if e.date == info["Дата рассмотрения"] and not re.match(r"вступил|обжалован", e.name, re.I)]
        if same:
            info["Результат рассмотрения"] = same[-1].name
    return card


# ---------- загрузка страниц ----------
READY_JS = {
    "card": "document.querySelector('.card-sud')",
    "search": "document.querySelector('table.search-form__table') || /Ничего не найдено|не найдено/i.test(document.body.innerText)",
    "other": "document.readyState === 'complete' && document.body && document.body.innerText.length > 200",
}
CAPTCHA_JS = ("!!document.querySelector('iframe[title*=\"SmartCaptcha\"], iframe[src*=\"smartcaptcha\"], .smart-captcha') "
              "|| /Я не робот|подтвердите, что вы не робот|проверк\\w* браузер/i.test(document.body ? document.body.innerText : '')")


def _kind(url):
    if "/services/cases/" in url and "/details/" in url:
        return "card"
    if "/search" in url:
        return "search"
    return "other"


def _good(html, kind):
    if kind == "card":
        return "card-sud" in html
    if kind == "search":
        return "search-form__table" in html or bool(re.search(r"Ничего не найдено|не найдено", html))
    return bool(html)


def _browser_html(port, url, timeout=40, visible_wait=120, *, check=None):
    """Страница через окно браузера программы: сначала в фоновой вкладке; если портал показывает проверку
    «Я не робот» (Yandex SmartCaptcha), страница открывается на переднем плане и программа ждёт, пока вы её пройдёте."""
    from .cdp import Chrome, hold, handoff
    from .gas import profile_dir
    def request_check():
        checkpoint()
        if check:
            check()

    request_check()
    ch = Chrome(profile_dir(), port)
    if not port or not ch.running():
        return None
    kind = _kind(url)
    ready = READY_JS[kind]
    with ch.background_tab() as tab:
        request_check()
        tab.navigate(url, timeout=timeout)
        ok = tab.wait(ready, 25)
        if tab.eval("location.href", timeout=10) != url:
            raise SudrfError("Адрес ответа Мосгорсуда отличается от запрошенного.")
        html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
        captcha = bool(tab.eval(CAPTCHA_JS))  # видимая проверка важнее старых данных под ней
        request_check()
        if ok and _good(html, kind) and not captcha:
            return html
    request_check()
    if not captcha:
        _snapshot_html(html, url, "страница без сведений")
        return html
    request_check()
    with hold(ch.key, "ручная проверка браузера Мосгорсуда"), ch.tab(url, url) as t:
        t.call("Page.bringToFront")
        ok = t.wait(f"({ready}) && !({CAPTCHA_JS})", visible_wait)
        if t.eval("location.href", timeout=10) != url:
            raise SudrfError("Адрес ответа Мосгорсуда отличается от запрошенного.")
        html = t.eval("document.documentElement.outerHTML", timeout=30) or ""
        captcha = bool(t.eval(CAPTCHA_JS))
        request_check()
        if ok and _good(html, kind) and not captcha:
            return html
        if captcha:
            handoff(t, "ручная проверка браузера Мосгорсуда")
    request_check()
    _snapshot_html(html, url, "проверка «Я не робот» не пройдена")
    raise SudrfError("портал mos-gorsud.ru запросил проверку «Я не робот» — пройдите её в окне браузера программы "
                     "и повторите")


def _snapshot_html(html, url, what):
    """Копия страницы в папку «Отчёты об ошибках» — для разбора, если портал ответил не так, как ожидалось."""
    try:
        from . import actionlog
        folder = actionlog.reports_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"mos-gorsud {what} {datetime.now():%Y-%m-%d %H-%M-%S}.html"
        path.write_text(f"<!-- {url} -->\n" + (html or ""), encoding="utf-8")
        actionlog.record(f"mos-gorsud.ru: {what}; копия страницы — {path.name}")
    except Exception:  # noqa
        pass


def fetch(session, url, port=None):
    """HTML страницы. Если окно браузера программы открыто, страница читается через него (портал формирует часть
    страниц в браузере и может запросить проверку «Я не робот»); иначе — обычным запросом."""
    if not is_mos(url):
        raise SudrfError("Недопустимый адрес Мосгорсуда.")
    p = urlparse(url)
    url = BASE + p.path + ("?" + p.query if p.query else "")
    check = getattr(session, "_batch_request_check", None)

    def request_check():
        checkpoint()
        if check:
            check()

    request_check()
    kind = _kind(url)
    errors = []
    browser = False
    if port:
        try:
            from .cdp import Chrome
            from .gas import profile_dir
            browser = Chrome(profile_dir(), port).running()
        except Exception:  # noqa
            browser = False
    request_check()
    if browser:
        try:
            html = _browser_html(port, url, check=check) if check else _browser_html(port, url)
            request_check()
            if html and _good(html, kind):
                return html
            errors.append("окно браузера: страница не содержит сведений")
        except SudrfError:
            raise
        except Exception as ex:  # noqa
            errors.append(f"окно браузера: {ex}")
    request_check()
    try:
        html = session.get_exact(url, encoding="utf-8")
        request_check()
        if _good(html, kind):
            return html
        errors.append("портал вернул страницу без сведений (вероятно, проверку «Я не робот»)")
        _snapshot_html(html, url, "ответ без сведений")
    except SudrfError as ex:
        errors.append(str(ex))
    request_check()
    if port and not browser:
        # обычный запрос не дал сведений — открываем окно браузера программы и читаем страницу через него
        try:
            from .cdp import Chrome
            from .gas import profile_dir
            request_check()
            Chrome(profile_dir(), port).launch("about:blank", minimized=True)
            html = _browser_html(port, url, check=check) if check else _browser_html(port, url)
            request_check()
            if html and _good(html, kind):
                return html
            errors.append("окно браузера: страница не содержит сведений")
        except SudrfError:
            raise
        except Exception as ex:  # noqa
            errors.append(f"окно браузера не открылось: {ex}")
    request_check()
    raise SudrfError("mos-gorsud.ru: " + "; ".join(errors) + ". Копия ответа портала сохранена в папке «Отчёты об ошибках».")


def fetch_card(session, url, port=None):
    url = canonical_card_url(url)
    if url is None:
        raise SudrfError("Недопустимый адрес карточки Мосгорсуда.")
    return parse_card(fetch(session, url, port), url)


CHUNK = 64 * 1024          # порция потокового скачивания документа


class _Incomplete(Exception):
    """Документ получен не полностью (длина не совпала с Content-Length или файл пуст)."""


class _LocalWrite(Exception):
    """Ошибка записи на диск (не сети): передаётся вызывающему коду как прежде, OSError."""

    def __init__(self, err):
        super().__init__(str(err))
        self.err = err


PART_PREFIX = ".cm-"           # временный файл скачивания: .cm-<случайное>.part (короткое имя: MAX_PATH)
PART_SUFFIX = ".part"
PART_STALE = 3600              # свой .part старше часа - остаток прерванного скачивания, удаляется
REPLACE_TRIES = 5              # os.replace при PermissionError (OneDrive, антивирус, открытый просмотрщик)
REPLACE_PAUSE = 0.3            # пауза между попытками, с (растёт: 0,3; 0,6; 0,9; 1,2)
# Прежнее имя временного файла этой же программы (до исправлений рецензии): .<до 40 знаков имени>.<8 знаков>.part
_OLD_PART = re.compile(r"^\..{1,40}\.[a-z0-9_]{8}\.part$")
_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_NORMAL = 0x80
_FILE_ATTRIBUTE_TEMPORARY = 0x100


def _set_attrs(path: Path, attrs):
    """Windows: атрибуты файла (скрытый и временный - чтобы .part не мелькал в Проводнике и OneDrive). Ошибка
    безопасно игнорируется; на других системах ничего не делает."""
    import sys
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs))
    except Exception:  # noqa
        return False


def _is_own_part(name):
    return (name.startswith(PART_PREFIX) and name.endswith(PART_SUFFIX)) or bool(_OLD_PART.match(name))


def _cleanup_parts(folder: Path, now=None):
    """Удалить собственные остатки прерванных скачиваний (программу закрыли или компьютер выключили во время
    записи): только файлы по шаблону имени этой программы, только в этой папке, только старше PART_STALE.
    Свежий .part может писать другой процесс программы прямо сейчас - он не трогается."""
    import os
    import time
    now = time.time() if now is None else now
    try:
        it = os.scandir(folder)
    except OSError:
        return 0
    n = 0
    with it:
        for e in it:
            try:
                if not _is_own_part(e.name) or not e.is_file(follow_symlinks=False):
                    continue
                if now - e.stat(follow_symlinks=False).st_mtime < PART_STALE:
                    continue
                _set_attrs(Path(e.path), _FILE_ATTRIBUTE_NORMAL)   # снять «только чтение», если стоит
                os.unlink(e.path)
                n += 1
            except OSError:
                continue
    return n


def _tmp_beside(path: Path):
    """Временный файл в той же папке (os.replace атомарен только в пределах одного тома). Перед созданием
    удаляются собственные давние .part этой папки; на Windows файл скрытый и временный."""
    import os
    import tempfile
    _cleanup_parts(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=PART_PREFIX, suffix=PART_SUFFIX, dir=str(path.parent))
    tmp = Path(tmp)
    _set_attrs(tmp, _FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_TEMPORARY)
    return os.fdopen(fd, "wb"), tmp


def _unlink(p: Path):
    try:
        p.unlink()
    except OSError:
        pass


def _busy_name(path: Path, n):
    return path.with_name(f"{path.stem} ({n}){path.suffix}")


def _replace(tmp: Path, path: Path, sleep=None) -> Path:
    """os.replace временного файла в целевой с повторами при PermissionError: на Windows новый файл сразу после
    записи может держать OneDrive или антивирус, а прежний файл с тем же именем - просмотрщик. Если целевой файл
    так и остался занят, документ сохраняется под свободным именем «<имя> (2)» и т. д. (не теряется). Возвращает
    путь, под которым файл сохранён. Атрибуты «скрытый, временный» снимаются до замены: переименование их
    сохраняет."""
    import os
    import time
    sleep = sleep or time.sleep
    _set_attrs(tmp, _FILE_ATTRIBUTE_NORMAL)
    for i in range(REPLACE_TRIES):
        try:
            checkpoint()
            os.replace(tmp, path)
            return path
        except PermissionError:
            if i + 1 < REPLACE_TRIES:
                sleep(REPLACE_PAUSE * (i + 1))
    if path.exists():                      # занят именно целевой файл: сохранить рядом под свободным именем
        for n in range(2, 100):
            alt = _busy_name(path, n)
            if alt.exists():
                continue
            try:
                checkpoint()
                os.replace(tmp, alt)
                return alt
            except PermissionError:
                continue
    checkpoint()
    os.replace(tmp, path)                  # последняя попытка: ошибка уходит вызывающему коду
    return path


def _write_atomic(path: Path, data: bytes) -> Path:
    """Запись целиком во временный файл рядом и атомарная замена: частичного файла не остаётся. Возвращает путь
    сохранённого файла (другой, если целевой занят, см. _replace)."""
    f, tmp = _tmp_beside(path)
    try:
        with f:
            f.write(data)
        return _replace(tmp, path)
    except BaseException:
        _unlink(tmp)
        raise


# ---- общая атомарная запись файлов (W6-A, переходящая задача №13): публичные имена для monitor, kad и других модулей.
# Реализация остаётся в закрытых функциях выше: их подменяют тесты (повторы os.replace, атрибуты Windows), и
# публичные имена всегда вызывают текущие закрытые - поведение одно для всех вызывающих.

def write_atomic(path: Path, data: bytes) -> Path:
    """Записать файл целиком атомарно: временный скрытый .part рядом и os.replace с повторами при PermissionError
    (OneDrive, антивирус, просмотрщик). Частичного файла не остаётся. Возвращает путь сохранённого файла: если
    целевой файл так и остался занят - «<имя> (2)» и т. д. Ошибка диска - OSError."""
    return _write_atomic(Path(path), data)


def write_document(path: Path, data: bytes) -> Path:
    """Immutable publication used only for commercial ordinary court acts."""
    from .act_storage import publish
    f, tmp = _tmp_beside(path)
    try:
        with f:
            f.write(data)
        _set_attrs(tmp, _FILE_ATTRIBUTE_NORMAL)
        return publish(tmp, path, checkpoint=checkpoint)
    except BaseException:
        _unlink(tmp)
        raise


def tmp_beside(path: Path):
    """(открытый на запись файл, путь) временного .part рядом с path для потоковой записи; затем replace_file.
    При ошибке до замены временный файл удаляет вызывающий код (см. kad.download_doc)."""
    return _tmp_beside(Path(path))


def replace_file(tmp: Path, path: Path) -> Path:
    """Атомарная замена path временным файлом tmp с повторами; возвращает итоговый путь (см. write_atomic)."""
    return _replace(Path(tmp), Path(path))


def _expected_length(r):
    """Content-Length, если по нему можно проверить полученное: при сжатии (Content-Encoding) requests отдаёт
    распакованные байты, и заголовок их длину не описывает."""
    enc = (r.headers.get("Content-Encoding") or "").strip().lower()
    if enc not in ("", "identity"):
        return None
    try:
        n = int((r.headers.get("Content-Length") or "").strip())
    except ValueError:
        return None
    return n if n >= 0 else None


def _save_stream(r, path: Path, *, immutable=False):
    """Потоковое сохранение ответа: порциями CHUNK во временный файл рядом с path, затем os.replace (с повторами,
    см. _replace). Документ сохраняется полностью или не сохраняется вовсе. Ошибки сети пробрасываются как есть,
    неполное или пустое тело - _Incomplete, ошибки диска - _LocalWrite. Возвращает (число байт, путь файла)."""
    expected = _expected_length(r)
    try:
        f, tmp = _tmp_beside(path)
    except OSError as e:
        raise _LocalWrite(e)
    size = 0
    try:
        with f:
            for chunk in r.iter_content(CHUNK):
                if not chunk:
                    continue
                try:
                    f.write(chunk)
                except OSError as e:
                    raise _LocalWrite(e)
                size += len(chunk)
        if size == 0:
            raise _Incomplete("сайт суда вернул пустой файл")
        if expected is not None and size != expected:
            raise _Incomplete(f"файл получен не полностью: {size} из {expected} байт")
        try:
            if immutable:
                from .act_storage import publish
                _set_attrs(tmp, _FILE_ATTRIBUTE_NORMAL)
                final = publish(tmp, path, checkpoint=checkpoint)
            else:
                final = _replace(tmp, path)
        except OSError as e:
            raise _LocalWrite(e)
    except BaseException:
        _unlink(tmp)
        raise
    return size, final


def download_doc(session, url, folder: Path, name, port=None):
    """Документ по ссылке «Скачать файл»: сохраняется в папку дела. Возвращает путь к файлу.
    Ответ сайта пишется на диск потоком (без копии всего файла в памяти) во временный файл рядом с целевым;
    целевой файл появляется только после полного успешного скачивания (os.replace)."""
    url = canonical_doc_url(url)
    if url is None:
        raise SudrfError("Недопустимый адрес документа Мосгорсуда.")
    from .monitor import safe_name
    stamp = f"{datetime.now():%Y-%m-%d} {name}"
    from .product_scope import commercial
    immutable = commercial()
    if immutable:
        from .act_storage import destination
    path, ext, why = None, "", ""
    try:
        checkpoint()
        with session.s.get(url, timeout=60, stream=True, allow_redirects=False) as r:
            checkpoint()
            if getattr(r, "history", ()) or r.url != url or 300 <= r.status_code < 400:
                raise SudrfError("Перенаправление документа Мосгорсуда запрещено.")
            ctype = r.headers.get("Content-Type", "")
            if r.status_code != 200:
                why = f"сайт суда ответил ошибкой {r.status_code}"
            elif "text/html" in ctype:
                why = "вместо файла сайт суда вернул страницу"
            if r.status_code == 200 and "text/html" not in ctype:
                ext = _ext(r.headers.get("Content-Disposition", ""), ctype)
                dest = (destination(folder, stamp, ext or ".pdf", url) if immutable
                        else folder / (safe_name(stamp) + (ext or ".pdf")))
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    raise _LocalWrite(e)
                _size, path = (_save_stream(r, dest, immutable=True) if immutable
                               else _save_stream(r, dest))
    except SudrfError:
        raise
    except _LocalWrite as e:
        raise e.err                     # диск: как прежде, OSError вызывающему коду
    except _Incomplete as e:
        path, why = None, str(e)
    except Exception:  # noqa
        path = None
    if path is not None:
        from .monitor import mark_downloaded
        mark_downloaded(path, url)
        return path
    checkpoint()
    data = None
    if port:
        from .cdp import Chrome
        from .gas import profile_dir
        ch = Chrome(profile_dir(), port)
        if ch.running():
            js = ("(async () => { const r = await fetch(%s, {credentials: 'same-origin', redirect: 'error'}); if (!r.ok || r.redirected || r.url !== %s) return {error: r.status};"
                  " const b = new Uint8Array(await r.arrayBuffer()); let s = '';"
                  " for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768));"
                  " return {data: btoa(s), cd: r.headers.get('content-disposition') || '', type: r.headers.get('content-type') || '', url: r.url, redirected: r.redirected}; })()"
                  ) % (json.dumps(url), json.dumps(url))
            checkpoint()
            with ch.background_tab(BASE + "/") as tab:
                if not tab.wait("document.readyState === 'complete' && location.origin === " + json.dumps(BASE), 20):
                    raise SudrfError("Не открылась страница Мосгорсуда для скачивания документа.")
                checkpoint()
                res = tab.eval(js, timeout=120) or {}
            if res.get("error"):
                why = f"сайт суда ответил ошибкой {res['error']}"
            if res.get("data") and res.get("url") == url and res.get("redirected") is False and "text/html" not in res.get("type", ""):
                data = base64.b64decode(res["data"])
                ext = _ext(res.get("cd", ""), res.get("type", ""))
    checkpoint()
    if not data:
        raise SudrfError(f"не удалось скачать документ «{name}»" + (f" ({why})" if why else ""))
    folder.mkdir(parents=True, exist_ok=True)
    if immutable:
        path = write_document(destination(folder, stamp, ext or ".pdf", url), data)
    else:
        path = folder / (safe_name(stamp) + (ext or ".pdf"))
        path = write_atomic(path, data)     # путь через браузер: данные уже в памяти (base64 из вкладки)
    del data
    from .monitor import mark_downloaded
    mark_downloaded(path, url)
    return path


def _ext(cd, ctype):
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd or "", re.I)
    if m and "." in m.group(1):
        from .monitor import safe_ext
        return safe_ext("." + m.group(1).rsplit(".", 1)[1].lower()[:5])
    for key, e in (("pdf", ".pdf"), ("msword", ".doc"), ("wordprocessing", ".docx"), ("rtf", ".rtf"), ("zip", ".zip")):
        if key in (ctype or ""):
            return e
    return ".pdf"


# ---------- поиск ----------
def search_url(number="", participant="", uid="", court="", page=1, limit=500):
    """Поиск по судебным делам портала (форма «Поиск по судебным делам»; капча не требуется).
    court — адрес раздела суда на портале или его обозначение (butyrskij)."""
    alias = court_path(court).rsplit("/", 1)[-1] if court and "/" in court else (court or "")
    q = [f"courtAlias={quote(alias)}", f"participant={quote(participant or '')}", f"caseNumber={quote(number or '')}",
         f"uid={quote(uid or '')}"]
    if page > 1:
        q.append(f"page={page}")
    q.append(f"limit={limit}")
    return SEARCH + "?" + "&".join(q)


def parse_search(html, url=BASE):
    """Результаты поиска (таблица search-form__table): [{number, alt, url, parties, state, category, judge, court,
    section, first, appeal}]. Если таблица не найдена, берутся любые ссылки на карточки дел."""
    soup = BeautifulSoup(html or "", "lxml")
    table = soup.select_one("table.search-form__table")
    out, seen = [], set()
    if table is not None:
        heads = [_t(th).lower() for th in table.select("thead th")]
        for tr in table.select("tbody tr"):
            tds = tr.find_all("td", recursive=False)
            a = tds[0].find("a", href=True) if tds else None
            if a is None:
                continue
            href = canonical_card_url(urljoin(url, a["href"]))
            if href in seen or not is_card_url(href):
                continue
            seen.add(href)
            row = {"number": _t(a), "url": href, "alt": "", "parties": [], "state": "", "category": "", "judge": "",
                   "court": "", "section": "", "first": "", "appeal": ""}
            m = re.search(r"\(\s*([^()]+?)\s*\)\s*$", _t(tds[0]))
            if m and m.group(1) != row["number"]:
                row["alt"] = m.group(1)
            for i, h in enumerate(heads):
                if i >= len(tds) or i == 0:
                    continue
                td = tds[i]
                if "стороны" in h:
                    right = td.select_one(".right")
                    row["parties"] = _parties(right) if right is not None else [("УЧАСТНИК", _t(td))]
                elif "состояние" in h:
                    row["state"] = _t(td)
                elif "категория" in h:
                    full = td.select_one("[data-full-text]")
                    row["category"] = full["data-full-text"] if full is not None else _t(td)
                elif "судья" in h:
                    row["judge"] = _t(td)
                elif "список дел" in h:
                    row["section"] = _t(td)
                    m2 = re.search(r"\(([^()]+)\)\s*$", row["section"])
                    row["court"] = m2.group(1).strip() if m2 else ""
                elif "первой" in h:
                    row["first"] = _t(td)
                elif "апелляц" in h:
                    row["appeal"] = _t(td)
            out.append(row)
        return out
    for a in soup.find_all("a", href=True):
        href = canonical_card_url(urljoin(url, a["href"]))
        if not is_card_url(href) or href in seen:
            continue
        seen.add(href)
        tr = a.find_parent("tr") or a.parent
        out.append({"number": _t(a), "url": href, "alt": "", "parties": [], "state": _t(tr), "category": "", "judge": "",
                    "court": "", "section": "", "first": "", "appeal": ""})
    return out


UID_RE = re.compile(r"^\d{2}[A-ZА-Я]{2}\d{4}-\d{2}-\d{4}-\d{6}-\d{2}$", re.I)


def query_of(url):
    """Запрос из ссылки на поиск портала: …/search?query=…, ?uid=…, ?caseNumber=…, ?participant=…"""
    from urllib.parse import parse_qs
    if not is_mos(url) or "/search" not in (url or ""):
        return ""
    q = parse_qs(urlparse(url).query)
    for k in ("query", "uid", "caseNumber", "participant"):
        v = (q.get(k) or [""])[0].strip()
        if v:
            return v
    return ""


def _bare(n):
    return re.sub(r"\s+", "", (n or "").lower())


def resolve_query(session, query, port=None):
    """Дела по запросу быстрого поиска: УИД — все производства с этим УИД; номер дела — совпадающие номера
    (полный номер или его начало без года: «10-10615» → 10-10615/2025 и т. п.). Возвращает строки результатов поиска."""
    query = (query or "").strip()
    if not query:
        return []
    if UID_RE.match(query):
        return search(session, port, uid=query.upper())
    rows = search(session, port, number=query)
    q = _bare(query)
    exact = [r for r in rows if q in (_bare(r["number"]), _bare(r["alt"]))]
    if exact:
        return exact
    prefix = [r for r in rows if any(_bare(x).startswith(q + "/") or _bare(x).startswith(q)
                                     for x in (r["number"], r["alt"]) if x)]
    return prefix or rows


def search(session, port=None, **criteria):
    """Поиск на портале: все страницы результатов (по 500 записей)."""
    out, page = [], 1
    while page <= 20:
        url = search_url(page=page, **criteria)
        html = fetch(session, url, port)
        rows = parse_search(html, url)
        out += [r for r in rows if r["url"] not in {x["url"] for x in out}]
        pages = [int(x) for x in re.findall(r"[?&]page=(\d+)", html)]
        if len(rows) < 500 or not pages or page >= max(pages):
            break
        page += 1
    return out


# ---------- личный кабинет ----------
LOGGED_JS = "!!document.querySelector('a[href*=\"/lk/logout\"]')"


def lk_logged_in(html):
    return "/lk/logout" in (html or "")


def parse_lk_docs(html, url=LK_DOCS):
    """«Мои документы»: [{id, number, filed, court, party, case_number, status, status_case, status_url, comment, url}]."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    table = soup.select_one("table.docs-table")
    if table is None:
        return out
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 6:
            continue
        link = tds[1].find("a", href=True)
        st_a = tds[5].find("a", href=True)
        status = _t(tds[5])
        m = re.match(r"(.*?)\s*№\s*(\S+)?\s*(?:\((\d{2}\.\d{2}\.\d{4})\))?\s*$", status)
        out.append({"id": (tr.get("data-href") or (link["href"] if link else "")).rsplit("/", 1)[-1],
                    "number": _t(tds[1]), "filed": _t(tds[0]), "court": _t(tds[2]), "party": _t(tds[3]),
                    "case_number": _t(tds[4]), "status": status,
                    "status_url": urljoin(url, st_a["href"]) if st_a else "",
                    "status_case": (_t(st_a) if st_a else (m.group(2) if m and m.group(2) else "")),
                    "comment": _t(tds[6]) if len(tds) > 6 else "",
                    "url": urljoin(url, link["href"]) if link else ""})
    return out


def parse_lk_access(html, url=LK_ACCESS):
    """«Мои ходатайства» (доступ к материалам дела): [{id, number, filed, case_number, status, comment, url, details}]."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    table = soup.select_one("table.petition-table")
    if table is None:
        return out
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 4:
            continue
        link = tds[1].find("a", href=True)
        out.append({"id": (tr.get("data-href") or (link["href"] if link else "")).rsplit("/", 1)[-1],
                    "number": _t(tds[1]), "filed": _t(tds[0]), "case_number": _t(tds[2]), "status": _t(tds[3]),
                    "comment": _t(tds[4]) if len(tds) > 4 else "",
                    "url": urljoin(url, link["href"]) if link else ""})
    return out


def lk_pages(html):
    """Число страниц списка личного кабинета (по ссылкам ?page=N)."""
    pages = [int(x) for x in re.findall(r"[?&]page=(\d+)", html or "")]
    return max(pages) if pages else 1


def lk_page_url(html, page, url=BASE):
    """Ссылка на страницу page списка личного кабинета из ссылок постраничного вывода."""
    soup = BeautifulSoup(html or "", "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if re.search(rf"[?&]page={page}(?:&|$)", href) and "/lk/" in urljoin(url, href) and _t(a) == str(page):
            return urljoin(url, href)
    for a in soup.find_all("a", href=True):
        if re.search(rf"[?&]page={page}(?:&|$)", a["href"]) and "/lk/" in urljoin(url, a["href"]) and "sort=" in a["href"]:
            return urljoin(url, a["href"])
    return ""


def lk_total(html):
    """Число записей списка личного кабинета («По вашему запросу найдено записей: N»)."""
    m = re.findall(r"найдено записей:\s*(\d+)", html or "", re.I)
    return int(m[-1]) if m else 0
