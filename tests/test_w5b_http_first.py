"""W5-B: «Сначала HTTP» для справочника судов и актуализации адресов (план оптимизации, раздел 7.5).

Только синтетические и сохранённые страницы, без обращения к сайтам судов."""
from pathlib import Path

import pytest

from courtmon import court_sites as CS
from courtmon import phonebook as PB

SAMPLE = (Path(__file__).parent / "data" / "phonebook_sample.html").read_text(encoding="utf-8")
BASE = "https://mitishy.mo.sudrf.ru/"
FILLER = "<p>" + "Сведения о работе суда, порядок приёма граждан и обращения. " * 6 + "</p>"


class Resp:
    def __init__(self, status=200, body=b"", headers=None, url=""):
        self.status_code = status
        self.content = body
        self.headers = headers or {}
        self.url = url


class FakeSession:
    """Сайт из словаря: адрес -> Resp. Записывает обращения."""

    def __init__(self, site, default=None):
        self.site = site
        self.default = default
        self.asked = []

    def get(self, url, timeout=None):
        self.asked.append(url)
        r = self.site.get(url) or self.default or Resp(404, b"<html><body>404</body></html>")
        if not r.url:
            r.url = url
        return r


def cp(html):
    return html.encode("cp1251")


def page(html, charset="windows-1251"):
    return Resp(200, html.encode(charset if charset != "windows-1251" else "cp1251"),
                {"Content-Type": f"text/html; charset={charset}"})


def fetcher(site, **kw):
    clock = [1000.0]
    waits = []

    def sleep(s):
        waits.append(s)
        clock[0] += s

    f = PB.HttpFetcher(session=FakeSession(site, **kw), sleep=sleep, clock=lambda: clock[0])
    f.waits = waits
    return f


# ------------------------------------------------------------------ классы отказов
@pytest.mark.parametrize("status,kind", [(401, "http_401"), (403, "http_403"), (429, "http_429"), (503, "http_5xx"),
                                         (500, "http_5xx")])
def test_status_rejected(status, kind):
    with pytest.raises(PB.HttpRejected) as e:
        PB.check_response(status, {}, cp(SAMPLE), BASE)
    assert e.value.kind == kind


def test_404_is_a_legal_answer():
    assert PB.check_response(404, {}, b"<html>not found</html>", BASE) == ""


def test_good_cp1251_page_without_declared_charset():
    text = PB.check_response(200, {}, cp(SAMPLE), BASE)
    assert "Телефонный справочник" in text


def test_cp1251_by_meta():
    html = SAMPLE.replace("<head>", '<head><meta http-equiv="Content-Type" content="text/html; charset=windows-1251">')
    assert "Колонцова" in PB.check_response(200, {"Content-Type": "text/html"}, cp(html), BASE)


def test_utf8_page():
    assert "Колонцова" in PB.check_response(200, {"Content-Type": "text/html; charset=utf-8"}, SAMPLE.encode(), BASE)


def test_wrong_encoding_rejected():
    # сайт объявил windows-1251, а отдал UTF-8: «РџСЂРёС‘Рј…» - неверная кодировка, а не сведения суда
    html = "<html><body>" + "<p>Приём граждан: телефон суда 8 (495) 123-45-67.</p>" * 10 + "</body></html>"
    assert b"\x98" not in html.encode("utf-8")           # в windows-1251 читается без ошибок, но неверно
    with pytest.raises(PB.HttpRejected) as e:
        PB.check_response(200, {"Content-Type": "text/html; charset=windows-1251"}, html.encode("utf-8"), BASE)
    assert e.value.kind == "encoding"
    # объявлена windows-1251, но байты в ней недопустимы, а в UTF-8 корректны - читается как UTF-8, без искажений
    text = PB.check_response(200, {"Content-Type": "text/html; charset=windows-1251"}, SAMPLE.encode("utf-8"), BASE)
    assert "Колонцова" in text and not PB.MOJIBAKE_RE.search(text)


@pytest.mark.parametrize("html,kind", [
    ("<html><body><h1>Проверка браузера</h1><p>DDoS-Guard</p></body></html>", "browser_check"),
    ("<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>", "browser_check"),
    ("<html><body><form><img src='/captcha.php'><p>Введите код с картинки</p>" + FILLER + "</form></body></html>",
     "captcha"),
    ("<html><body></body></html>", "empty"),
    ("<html><body><p>Суд</p></body></html>", "empty"),
    ("<html><body>" + FILLER * 3 + "<table><tr><td>Помощник судьи", "incomplete"),
])
def test_protection_and_broken_pages_rejected(html, kind):
    with pytest.raises(PB.HttpRejected) as e:
        PB.check_response(200, {}, cp(html), BASE)
    assert e.value.kind == kind


def test_empty_body_and_short_body_rejected():
    with pytest.raises(PB.HttpRejected) as e:
        PB.check_response(200, {}, b"", BASE)
    assert e.value.kind == "empty"
    body = cp(SAMPLE)
    with pytest.raises(PB.HttpRejected) as e:
        PB.check_response(200, {"Content-Length": str(len(body) + 500)}, body, BASE)
    assert e.value.kind == "incomplete"


@pytest.mark.parametrize("final", ["https://stub.example.com/", "https://balashihinsky.mo.sudrf.ru/",
                                   "https://sudrf.ru/", "https://evilsudrf.ru/", "https://mitishy.mo.sudrf.ru.evil.ru/"])
def test_foreign_redirect_rejected(final):
    """Перенаправление на другой сайт, в том числе на сайт другого суда или главную портала, - не тот суд."""
    with pytest.raises(PB.HttpRejected) as e:
        PB.check_response(200, {}, cp(SAMPLE), BASE, final)
    assert e.value.kind == "redirect"


@pytest.mark.parametrize("final", ["https://mitishy.mo.sudrf.ru/index.php", "http://mitishy.mo.sudrf.ru/",
                                   "https://www.mitishy.mo.sudrf.ru/", "https://mitishy--mo.sudrf.ru/"])
def test_same_court_redirect_allowed(final):
    assert "Колонцова" in PB.check_response(200, {}, cp(SAMPLE), BASE, final)


def test_redirect_to_other_court_never_saved(tmp_path, monkeypatch):
    """Сайт суда перенаправил на сайт другого суда: в справочник этого суда ничего не записывается."""
    db, cid = _db(tmp_path)
    other = SAMPLE.replace("Мытищинского", "Балашихинского").replace("mitishy", "balashiha")
    site = {BASE: Resp(200, cp(other), {}, "https://balashihinsky.mo.sudrf.ru/")}

    class Closed:
        def __init__(self, *a, **k):
            pass

        def running(self):
            return False
    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", Closed)
    with pytest.raises(RuntimeError, match="не открыто"):
        PB.refresh(db, 9, [(cid, "Мытищинский", BASE)], fetcher=fetcher(site))
    assert PB.load(db, cid) is None


def test_stub_page_of_other_body_rejected(tmp_path):
    """Заглушка «сайт на реконструкции» с телефоном другого органа на том же адресе: не тот суд."""
    db, cid = _db(tmp_path)
    stub = ("<html><body><h1>Сайт находится на реконструкции</h1><p>Справки по телефону приёмной Управления: "
            "8 (495) 111-22-33</p>" + FILLER + "</body></html>")
    data, why = PB.http_collect(db, cid, BASE, fetcher=fetcher({BASE: page(stub)}))
    assert data is None and ("не относится" in why or "телефон" in why)


def test_small_saved_record_absolute_protection(tmp_path):
    """Сохранено меньше 4 записей: ответ без единого совпадения ключевых реквизитов не принимается."""
    db, cid = _db(tmp_path)
    PB.save(db, cid, {"site": BASE, "header": {"phones": ["8 (499) 777-77-77"], "email": "old@sudrf.ru",
                                               "address": "999999, где-то"}, "pages": [], "files": []})
    data, why = PB.http_collect(db, cid, BASE, fetcher=fetcher(_site_ok()))
    assert data is None and "ключевой" in why
    # совпал хотя бы один реквизит (почта) - ответ принимается
    PB.save(db, cid, {"site": BASE, "header": {"phones": ["8 (499) 777-77-77"], "email": "mitishy.mo@sudrf.ru"},
                      "pages": [], "files": []})
    data, why = PB.http_collect(db, cid, BASE, fetcher=fetcher(_site_ok()))
    assert data is not None, why


def test_same_court_by_name_or_code():
    assert PB.same_court(SAMPLE, "Мытищинский городской суд Московской области")
    assert not PB.same_court(SAMPLE, "Балашихинский городской суд Московской области")
    assert PB.same_court("<p>50RS0028 суд</p>", "Иной", "50RS0028")
    assert not PB.same_court(SAMPLE, "")


# ------------------------------------------------------------------ fetcher: паузы и отказ без повторов
def test_fetcher_keeps_pause_between_requests_to_one_site():
    f = fetcher({BASE: page(SAMPLE), BASE + "a": page(SAMPLE), "https://other.sudrf.ru/": page(SAMPLE)})
    f(BASE)
    f(BASE + "a")
    f("https://other.sudrf.ru/")         # другой сайт - без паузы
    assert f.waits == [pytest.approx(PB.HttpFetcher(session=FakeSession({})).pause)]


def test_fetcher_stops_after_first_rejection():
    f = fetcher({BASE: Resp(403, b"forbidden")})
    with pytest.raises(PB.HttpRejected):
        f(BASE)
    with pytest.raises(PB.HttpRejected) as e:
        f(BASE + "modules.php?name=information")
    assert e.value.kind == "skipped" and f.s.asked == [BASE]     # второго обращения к сайту не было


# ------------------------------------------------------------------ справочник
def _site_ok():
    return {
        BASE: page(SAMPLE),
        BASE + "modules.php?name=information": page('<html><body><a href="/modules.php?name=information&rid=2">'
                                                    'Телефонный справочник</a>' + FILLER + '</body></html>'),
        BASE + "modules.php?name=information&rid=2": page(SAMPLE),
    }


def _db(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    cid = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Мытищинский%'").fetchone()["id"]
    return db, cid


class NoBrowser:
    def __init__(self, *a, **k):
        raise AssertionError("окно браузера не должно открываться")


def test_all_courts_by_http_no_browser(tmp_path, monkeypatch):
    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", NoBrowser)
    db, cid = _db(tmp_path)
    f = fetcher(_site_ok())
    ok, errors, changed = PB.refresh(db, 9, [(cid, "Мытищинский городской суд", BASE)], launch=True, fetcher=f)
    assert (ok, errors) == (1, 0)
    r = PB.load(db, cid)
    assert r["data"]["header"]["email"] == "mitishy.mo@sudrf.ru" and not r["error"]
    assert any(e["name"] == "Петров Пётр Сергеевич" for e in PB.all_entries(r["data"]))


def test_rejected_court_goes_to_browser_and_old_data_kept(tmp_path, monkeypatch):
    db, cid = _db(tmp_path)
    PB.save(db, cid, {"site": BASE, "header": {"phones": ["1"]}, "pages": [], "files": []})
    before = PB.load(db, cid)
    site = _site_ok()
    site[BASE + "modules.php?name=information&rid=2"] = Resp(200, cp("<html><body>Проверка браузера, DDoS-Guard</body>"
                                                                     "</html>"))
    sent = []

    class Win:
        def __init__(self, *a, **k):
            pass

        def running(self):
            return True

    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", Win)
    monkeypatch.setattr(PB, "_browser_refresh", lambda db_, ch, courts, say: (sent.extend(courts), (0, 0, 0))[1])
    PB.refresh(db, 9, [(cid, "Мытищинский", BASE)], fetcher=fetcher(site))
    assert sent == [(cid, "Мытищинский", BASE)]          # суд прочитан прежним путём
    assert PB.load(db, cid)["data"] == before["data"]     # непроверенный ответ ничего не перезаписал


def test_rejected_court_without_browser_keeps_data_and_queue(tmp_path, monkeypatch):
    db, cid = _db(tmp_path)
    other = db.conn.execute("SELECT id FROM courts WHERE platform = 'sudrf' AND id != ? LIMIT 1", (cid,)).fetchone()["id"]
    PB.save(db, other, {"site": "x", "header": {"phones": ["1"]}, "pages": [], "files": []})
    before = PB.load(db, other)

    class Closed:
        def __init__(self, *a, **k):
            pass

        def running(self):
            return False

    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", Closed)
    site = _site_ok()
    site["https://bad.sudrf.ru/"] = Resp(429, b"")
    f = fetcher(site)
    ok, errors, _ = PB.refresh(db, 9, [(cid, "А", BASE), (other, "Б", "https://bad.sudrf.ru/")], fetcher=f)
    assert (ok, errors) == (1, 1)
    after = PB.load(db, other)
    assert after["data"] == before["data"] and after["checked_at"] == before["checked_at"]   # остаётся в очереди
    # ни одного суда по HTTP - как прежде, ошибка «окно не открыто»
    with pytest.raises(RuntimeError, match="не открыто"):
        PB.refresh(db, 9, [(other, "Б", "https://bad.sudrf.ru/")], fetcher=fetcher(site))


def test_much_smaller_http_result_is_not_trusted(tmp_path):
    db, cid = _db(tmp_path)
    big = {"site": BASE, "header": {"phones": ["1"]}, "files": [],
           "pages": [{"title": "т", "url": BASE, "files": [],
                      "entries": [PB._entry("С", f"Сотрудник {i}", "секретарь", f"8(495)000-00-{i:02d}")
                                  for i in range(40)]}]}
    PB.save(db, cid, big)
    data, why = PB.http_collect(db, cid, BASE, fetcher=fetcher(_site_ok()))
    assert data is None and "вместо" in why


def test_moscow_courts_not_read_by_http(tmp_path, monkeypatch):
    db, cid = _db(tmp_path)
    sent = []

    class Win:
        def __init__(self, *a, **k):
            pass

        def running(self):
            return True

    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", Win)
    monkeypatch.setattr(PB, "_browser_refresh", lambda db_, ch, courts, say: (sent.extend(courts), (0, 0, 0))[1])
    f = fetcher({})
    PB.refresh(db, 9, [(cid, "Бутырский", "https://mos-gorsud.ru/rs/butyrskij")], fetcher=f)
    assert f.s.asked == [] and len(sent) == 1


# ------------------------------------------------------------------ актуализация адресов
from tests.test_court_sites import PORTAL  # noqa: E402


def test_actualize_by_http_no_browser(tmp_path, monkeypatch):
    from courtmon.db import Database
    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", NoBrowser)
    db = Database(tmp_path / "t.db")
    url = CS.SEARCH_URL.format(code="50")
    f = fetcher({url: Resp(200, cp(PORTAL), {})})
    rep, source = CS.actualize(db, 9, "Московская область", fetcher=f)
    assert source == url and rep["added"] and f.s.asked == [url]


def test_actualize_rejected_uses_browser(tmp_path, monkeypatch):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    url = CS.SEARCH_URL.format(code="50")
    used = []

    class Tab:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    class Win:
        def __init__(self, *a, **k):
            pass

        def running(self):
            return True

        def background_tab(self, *a):
            used.append("tab")
            return Tab()

    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", Win)
    monkeypatch.setattr(PB, "browser_fetcher", lambda tab: (lambda u: (PORTAL, u)))
    courts_before = db.conn.execute("SELECT COUNT(*) FROM courts").fetchone()[0]
    f = fetcher({url: Resp(403, b"")})
    rep, source = CS.actualize(db, 9, "Московская область", fetcher=f)
    assert used == ["tab"] and source == url and rep["added"]
    assert db.conn.execute("SELECT COUNT(*) FROM courts").fetchone()[0] > courts_before


def test_actualize_captcha_never_applies(tmp_path, monkeypatch):
    """Капча по HTTP и закрытое окно: справочник не меняется."""
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    url = CS.SEARCH_URL.format(code="50")
    snap = db.conn.execute("SELECT id, url, vnkod FROM courts ORDER BY id").fetchall()

    class Closed:
        def __init__(self, *a, **k):
            pass

        def running(self):
            return False

    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", Closed)
    cap = "<html><body><p>Подтвердите, что вы не робот</p><img src='/captcha'></body></html>"
    with pytest.raises(RuntimeError, match="не открыто"):
        CS.actualize(db, 9, "Московская область", fetcher=fetcher({url: Resp(200, cp(cap))}))
    assert [tuple(r) for r in db.conn.execute("SELECT id, url, vnkod FROM courts ORDER BY id")] == [tuple(r) for r in snap]


@pytest.mark.parametrize("html,name,vnkod,ok", [
    ("<p>Арбитражный суд Московской области</p>", "Арбитражный суд города Москвы", "", False),
    ("<p>Арбитражного суда города Москвы</p>", "Арбитражный суд города Москвы", "", True),
    ("<p>Верховный суд Республики Коми</p>", "Верховный суд Республики Татарстан", "", False),
    ("<h1>Верховный суд Республики Татарстан</h1>", "Верховный суд Республики Татарстан", "", True),
    ("<p>Нижегородский гарнизонный военный суд</p>", "Курский гарнизонный военный суд", "", False),
    ("<p>Курского гарнизонного военного суда</p>", "Курский гарнизонный военный суд", "", True),
    ("<p>35 гарнизонный военный суд</p>", "235 гарнизонный военный суд", "", False),
    ("<p>235-й гарнизонный военный суд</p>", "235 гарнизонный военный суд", "", True),
    ("<p>Первый кассационный суд общей юрисдикции</p>", "Второй кассационный суд общей юрисдикции", "", False),
    ("<p>Московский областной суд</p>", "Московский городской суд", "", False),
    ("<p>Арбитражный суд, код 50RS0028</p>", "Иной суд", "50RS0028", True),
    ("<p>Мытищинский городской суд</p>", "Мытищинский городской суд Московской области", "", True),
])
def test_same_court_generic_names_need_full_name_or_code(html, name, vnkod, ok):
    """Общие первые слова («Арбитражный», «Верховный», «Военный», «Второй кассационный») суд не определяют."""
    assert PB.same_court(html, name, vnkod) is ok
