"""Актуализация адресов сайтов судов выбранного субъекта РФ.

Перечень судов субъекта берётся обычным HTTP-запросом с проверкой ответа, а если ответ не прошёл проверку - в окне
браузера программы (том же, что и для ГАС «Правосудие»):
1) со страницы поиска судов портала ГАС «Правосудие» sudrf.ru (полные наименования, коды судов, адреса сайтов);
2) если портал недоступен — со страницы «Суды субъекта РФ» (modules.php?name=sud) сайта любого суда этого субъекта,
   который уже есть в справочнике программы.
Затем для судов справочника программы уточняются адреса сайтов и коды судов, недостающие суды добавляются
(без галочки поиска по умолчанию), о судах, не найденных в перечне, сообщается. Ссылки на карточки дел в судах,
сменивших адрес сайта, переводятся на новый адрес.
"""
import re
from urllib.parse import urljoin, urlparse

from .courts_seed import CODE_LEVEL, REGION_CODES, court_level
from .phonebook import EMAIL_RE, phones_in


def BeautifulSoup(*args, **kwargs):
    """bs4 и lxml загружаются при первом разборе страницы, а не при импорте модуля (W6-A, backlog №8; как sudrf)."""
    from bs4 import BeautifulSoup as _BS
    return _BS(*args, **kwargs)


SEARCH_URL = "https://sudrf.ru/index.php?id=300&act=go_search&searchtype=fs&court_subj={code}"
CODE_RE = re.compile(r"\b\d{2}(?:RS|OS|GV|MS|KJ|AJ|OV|AV|KV)\d{4}\b")
ADDR_RE = re.compile(r"\b\d{6},[^\n]{5,200}")


def region_code(region):
    for code, name in REGION_CODES.items():
        if name == region:
            return code
    return ""


def norm_host(url):
    return (urlparse(url or "").netloc or "").lower().replace("--", ".").removeprefix("www.")


def name_key(name):
    """«Балашихинский городской суд Московской области» -> «балашихинский городской суд»."""
    n = re.sub(r"\s+", " ", (name or "").lower().replace("ё", "е")).strip()
    m = re.search(r"^(.*?\bсуд\b)", n)
    return m.group(1) if m else n


def _site_links(el, own_host=""):
    hosts = {}
    for a in el.find_all("a", href=True):
        h = norm_host(a["href"])
        if h.endswith("sudrf.ru") and not h.endswith("msudrf.ru") and h not in ("sudrf.ru", "ej.sudrf.ru") and h != own_host:
            hosts.setdefault(h, a)
    return hosts


def parse_court_list(html, base_url=""):
    """Суды на странице перечня: [{'name', 'code', 'site', 'address', 'phone', 'email'}]."""
    soup = BeautifulSoup(html or "", "lxml")
    for x in soup(["script", "style", "noscript", "nav", "header", "footer"]):
        x.decompose()
    own = norm_host(base_url) if "name=sud" in (base_url or "") else ""
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        host = norm_host(urljoin(base_url, a["href"]))
        if not host.endswith("sudrf.ru") or host.endswith("msudrf.ru") or host in ("sudrf.ru", "ej.sudrf.ru") \
                or host == own or host in seen:
            continue
        block = a
        while block.parent is not None and block.parent.name not in ("body", "html", "[document]"):
            if len(_site_links(block.parent, own)) > 1:
                break
            block = block.parent
        text = block.get_text("\n", strip=True)
        name = ""
        for el in block.find_all(["b", "strong", "a", "h3", "h4", "span"]):
            t = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
            if re.search(r"\bсуд\b", t, re.I) and "sudrf.ru" not in t and len(t) < 200:
                name = t
                break
        if not name:
            name = next((re.sub(r"\s+", " ", ln) for ln in text.split("\n") if re.search(r"\bсуд\b", ln, re.I)
                         and "sudrf.ru" not in ln and len(ln) < 200), "")
        if not name:
            continue
        seen.add(host)
        code = CODE_RE.search(text)
        addr = ADDR_RE.search(text)
        email = EMAIL_RE.search(text)
        ph = phones_in(ADDR_RE.sub(" ", text))
        out.append({"name": name.strip(" .,:;|"), "code": code.group(0) if code else "", "site": f"https://{host}",
                    "address": addr.group(0).strip() if addr else "", "phone": ", ".join(ph[:3]),
                    "email": email.group(0) if email else ""})
    return out


def fetch_list(fetch, region, db):
    """Перечень судов субъекта: сначала портал sudrf.ru, затем страница «Суды субъекта РФ» сайта суда этого субъекта.
    Возвращает (перечень, источник)."""
    code = region_code(region)
    errors = []
    if code:
        url = SEARCH_URL.format(code=code)
        try:
            html, final = fetch(url)
            items = [x for x in parse_court_list(html, final or url) if not x["code"][2:4] == "MS"]
            if items:
                return items, url
            errors.append("портал sudrf.ru не вернул перечень судов")
        except Exception as ex:  # noqa
            errors.append(f"портал sudrf.ru: {ex}")
    for c in db.conn.execute("SELECT url FROM courts WHERE region = ? AND platform = 'sudrf' AND COALESCE(url, '') != ''",
                             (region,)).fetchall():
        url = f"https://{norm_host(c['url'])}/modules.php?name=sud"
        try:
            html, final = fetch(url)
        except Exception as ex:  # noqa
            errors.append(f"{url}: {ex}")
            continue
        items = parse_court_list(html, final or url)
        if items:
            return items, url
    raise RuntimeError("не удалось получить перечень судов субъекта" + (": " + "; ".join(errors) if errors else ""))


def apply(db, region, items, add_missing=True):
    """Сверка справочника программы с перечнем судов. Возвращает отчёт: {'updated', 'added', 'missing', 'same'}."""
    from urllib.parse import urlunparse
    rep = {"updated": [], "added": [], "missing": [], "same": 0, "cases": 0}
    courts = db.conn.execute("SELECT * FROM courts WHERE region = ?", (region,)).fetchall()
    by_code = {c["vnkod"]: c for c in courts if c["vnkod"]}
    by_host = {norm_host(c["url"]): c for c in courts if c["url"]}
    by_name = {name_key(c["name"]): c for c in courts}
    matched = set()
    for it in items:
        c = (by_code.get(it["code"]) if it["code"] else None) or by_host.get(norm_host(it["site"])) \
            or by_name.get(name_key(it["name"]))
        if c is not None and c["id"] in matched:
            continue
        if c is None:
            if add_missing and it["code"] and len(it["name"].split()) >= 3 and it["name"].lower() != name_key(it["name"]):
                level = CODE_LEVEL.get(it["code"][2:4]) or court_level(it["name"])
                cur = db.conn.execute(
                    "INSERT OR IGNORE INTO courts(name, region, platform, url, enabled, level, vnkod) VALUES (?,?,?,?,0,?,?)",
                    (it["name"], region, "sudrf", it["site"], level, it["code"]))
                if cur.rowcount:
                    rep["added"].append(f"{it['name']} — {it['site']}")
            continue
        matched.add(c["id"])
        if c["platform"] == "mos-gorsud" and (c["url"] or "").strip():
            rep["same"] += 1          # суды Москвы: сведения о делах — на портале mos-gorsud.ru, адрес не меняется
            continue
        old_host, new_host = norm_host(c["url"]), norm_host(it["site"])
        fields = {}
        if old_host != new_host or not (c["url"] or "").strip():
            fields["url"] = it["site"]
        if c["platform"] != "sudrf" and not (c["platform"] == "mos-gorsud" and region == "г. Москва"):
            fields["platform"] = "sudrf"
        if it["code"] and not c["vnkod"]:
            fields["vnkod"] = it["code"]
        if not fields:
            rep["same"] += 1
            continue
        db.conn.execute(f"UPDATE courts SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", (*fields.values(), c["id"]))
        if "url" in fields:
            rep["updated"].append(f"{c['name']}: {c['url'] or '—'} → {it['site']}")
            if old_host and old_host != new_host:        # ссылки на карточки дел — на новый адрес сайта
                for r in db.conn.execute("SELECT id, url FROM cases WHERE court_id = ? AND COALESCE(url, '') != ''",
                                         (c["id"],)).fetchall():
                    p = urlparse(r["url"])
                    if norm_host(r["url"]) == old_host:
                        db.conn.execute("UPDATE cases SET url = ? WHERE id = ?",
                                        (urlunparse(p._replace(netloc=new_host)), r["id"]))
                        rep["cases"] += 1
        elif "vnkod" in fields:
            rep["same"] += 1
    for c in courts:
        if c["id"] not in matched and c["platform"] == "sudrf" and (c["level"] or "") in ("district", "regional", ""):
            rep["missing"].append(c["name"])
    db.conn.commit()
    return rep


def actualize(db, port, region, say=None, launch=False, http=True, fetcher=None):
    """Полный цикл. Сначала перечень судов читается обычным HTTP-запросом (план оптимизации, раздел 7.5): ответ
    принимается, только если ни одна страница не получила отказа (капча, 401/403/429, проверка браузера, пустая
    или неполная страница, неверная кодировка) и перечень не пуст; иначе - прежний путь в окне браузера
    программы. Сведения справочника меняются только по проверенному перечню. Возвращает (отчёт, источник)."""
    from .cdp import Chrome
    from .gas import profile_dir
    from .phonebook import HttpFetcher, browser_fetcher
    say = say or (lambda _m: None)
    if http:
        f = fetcher or HttpFetcher()
        say(f"Получаю перечень судов (обычный запрос): {region}…")
        try:
            items, source = fetch_list(f, region, db)
        except Exception as ex:  # noqa - отказ или ошибка: прежний путь через браузер
            items, source = None, str(ex)
        # перечень с портала sudrf.ru (основной источник); если портал по HTTP перечня не дал, порядок источников
        # проверяется в браузере, как прежде (портал мог сформировать страницу только в браузере)
        portal = source == SEARCH_URL.format(code=region_code(region)) or not region_code(region)
        if items and not f.rejected and portal:
            say(f"Сверяю адреса: найдено судов — {len(items)}…")
            return apply(db, region, items), source
        why = str(f.rejected[0][1]) if f.rejected else ("портал sudrf.ru не дал перечня" if items else source)
        say(f"Обычный запрос не дал перечня ({why[:120]}) - читаю в окне браузера…")
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        if not launch:
            raise RuntimeError("окно браузера программы не открыто")
        ch.launch("about:blank")
    with ch.background_tab() as tab:
        say(f"Получаю перечень судов: {region}…")
        items, source = fetch_list(browser_fetcher(tab), region, db)
    say(f"Сверяю адреса: найдено судов — {len(items)}…")
    return apply(db, region, items), source


def report_text(region, rep, source):
    lines = [f"{region}: адреса сайтов судов актуализированы (источник: {source}).",
             f"Без изменений: {rep['same']}."]
    if rep["updated"]:
        lines += ["", f"Изменён адрес сайта ({len(rep['updated'])}):"] + [f"• {x}" for x in rep["updated"]]
    if rep["cases"]:
        lines.append(f"Ссылки на карточки дел переведены на новые адреса: {rep['cases']}.")
    if rep["added"]:
        lines += ["", f"Добавлены суды ({len(rep['added'])}; галочка поиска по умолчанию не установлена):"] + \
                 [f"• {x}" for x in rep["added"]]
    if rep["missing"]:
        lines += ["", f"Нет в перечне судов субъекта ({len(rep['missing'])}) — возможно, суд упразднён или переименован; "
                      "проверьте вручную:"] + [f"• {x}" for x in rep["missing"]]
    return "\n".join(lines)
