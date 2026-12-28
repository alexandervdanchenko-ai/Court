"""Manual offline browser regression. Run from server with tests on sys.path."""
import base64
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from console_preview import demo
from site_draft_registry import initialize
from test_console_history import READ, WRITE

ORIGIN = "https://fixture.invalid"
URL = ORIGIN + "/fixture/"


def open_page(context, client, log):
    page = context.new_page()
    session = context.new_cdp_session(page)

    def respond(event):
        q = event["request"]
        assert q["url"].startswith(ORIGIN + "/")
        headers = {k:v for k,v in q["headers"].items()
                   if k.lower() in ("cookie", "content-type", "sec-fetch-site", "origin")}
        path = urlsplit(q["url"]).path
        response = client.open(path, base_url=ORIGIN, method=q["method"],
                               data=q.get("postData"), headers=headers)
        log.append((q["method"], path, response.status_code))
        session.send("Fetch.fulfillRequest", {
            "requestId": event["requestId"], "responseCode": response.status_code,
            "responseHeaders": [{"name": k, "value": v} for k,v in response.headers],
            "body": base64.b64encode(response.data).decode()})

    session.on("Fetch.requestPaused", respond)
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
    page.goto(URL)
    return page


def focus(page):
    return page.evaluate("""() => {
      const e=document.activeElement, r=e.getBoundingClientRect(), s=getComputedStyle(e);
      return [e.id || e.getAttribute('href') || e.value || e.tagName,
              e.matches(':focus-visible'), s.outlineStyle, s.outlineWidth,
              Math.round(r.top), Math.round(r.bottom), innerHeight, innerWidth,
              document.documentElement.scrollWidth];
    }""")
def seed(db, count):
    from console_preview import SAMPLE, SyntheticCatalog, BILLING
    from admincenter.site_content import preview
    from site_draft_registry import Registry
    store = Registry(db, clock=lambda: 1000, adapter=SyntheticCatalog())
    for index in range(count):
        draft = dict(texts=dict(SAMPLE, title=f"Заголовок {index+1}"),
                     screens={}, news=[], windows_download=None)
        store.save(WRITE, request_id=f"{index:032x}", expected_generation=index,
                   draft=draft, previewed_revision=preview(draft, (), BILLING)["revision"])


def large_text(p):
    return p.evaluate("""() => {
        const nodes=Array.from(document.querySelectorAll("body,body *"))
            .map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
        for(const [e,size] of nodes) e.style.fontSize=(size*2)+'px';
        return [innerWidth,document.documentElement.scrollWidth,
        nodes.filter(([e])=>e.clientWidth && e.scrollWidth>e.clientWidth+1)
        .map(([e])=>e.tagName+'.'+e.className)];
    }""")

def press(p, key, expected):
    p.keyboard.press(key)
    if key in ("Enter", "Space"):
        p.wait_for_function("id => document.activeElement.id === id", arg=expected)
    state = focus(p)
    name, visible, style, thickness, top, bottom, height, width, scroll = state
    assert name == expected and visible and style == "solid" and thickness == "3px", (key, expected, state)
    assert width >= scroll, state
    if expected in ("main", "website"):
        assert 0 <= top < height, state
    else:
        assert top >= 5 and bottom <= height-5, state
    assert p.evaluate("""() => {
      const e=document.activeElement,r=e.getBoundingClientRect();
      return e.contains(document.elementFromPoint((r.left+r.right)/2, Math.max(1,r.top+8)));
    }"""), state


def tab(p, *names):
    for name in names:
        press(p, "Tab", name)


def edit(p, title):
    p.keyboard.press("Control+a")
    p.keyboard.insert_text(title)
    assert not p.locator("#snapshot,[value=save]").count()
    tab(p, "workflow")
    press(p, "Shift+Tab", "title")
    tab(p, "workflow", "preview")
    press(p, "Space", "website")
    assert p.locator("h4").inner_text() == title


CAPACITY = "/fixture/capacity"


# Only the two canonical GET targets exercised here may reach the test client.
RECALC = CAPACITY + "?users=1000&hours=168&reserve=40"


def capacity_request(route, client, log):
    request = route.request
    if (request.method != "GET" or not request.is_navigation_request()
            or request.url not in (ORIGIN + CAPACITY, ORIGIN + RECALC)):
        route.abort()
        raise AssertionError("Unexpected request during calculator test")
    target = request.url[len(ORIGIN):]
    response = client.get(target, base_url=ORIGIN)
    log.append((request.method, target, response.status_code))
    route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.data)


def recalculate(calc):
    def selected():
        return {key: calc.locator(f"select[name={key}]").input_value()
                for key in ("users", "hours", "reserve")}

    assert selected() == {"users": "10000", "hours": "24", "reserve": "30"}
    calc.locator("select[name=users]").focus()
    for key in ("ArrowUp", "Tab", "End", "Tab", "End", "Tab"):
        calc.keyboard.press(key)
    assert calc.locator("button[type=submit]:focus").inner_text() == "Пересчитать"
    calc.keyboard.press("Enter")
    calc.wait_for_url(ORIGIN + RECALC + "#result")
    assert selected() == {"users": "1000", "hours": "168", "reserve": "40"}
    assert calc.locator("#result h2").inner_text() == "Бюджет раздачи 60 Мбит/с"
    cards = calc.locator("#result article")
    assert cards.count() == 2
    # For 1000 downloads, ceil(bits / 604800) bps and ceil(bits / 60000000) s.
    for package, volume, rate, seconds in (
        ("ZIP", "71 201 571 000", "0,9418", 9494),
        ("EXE", "120 086 875 000", "1,5885", 16012),
    ):
        card = cards.filter(has_text=package)
        assert card.get_by_text(f"Всего {volume} Б", exact=True).count() == 1
        assert card.locator("strong").inner_text() == f"≈ {rate} Мбит/с"
        assert card.locator("b").inner_text() == "В пределах бюджета"
        assert card.locator("p").last.inner_text().endswith(f" минимум {seconds} с.")


def check_calculator(p, client, db, log):
    def draft():
        return (p.url, p.locator("textarea").evaluate_all("els => els.map(e => e.value)"),
                p.locator("#snapshot code").inner_text(),
                p.locator("input[name=csrf]").input_value(), db.total_changes)

    def respond(route):
        capacity_request(route, client, log)

    before, offset = draft(), len(log)
    assert before[1][0] == "Календарь заседаний" and len(before[2]) == 64 and before[3]
    press(p, "Shift+Tab", CAPACITY)
    ctx = p.context
    # Intercept the first navigation before the popup has a per-page CDP session.
    ctx.route("**/*", respond)
    calc = None
    try:
        with ctx.expect_page() as opened:
            p.keyboard.press("Enter")
        calc = opened.value
        calc.wait_for_url(ORIGIN + CAPACITY)
        assert calc.locator("h1").inner_text() == "Нагрузка при обновлении Windows"
        assert calc.evaluate("window.opener === null")
        assert draft() == before
        recalculate(calc)
        assert draft() == before
    finally:
        ctx.unroute("**/*", respond)
        if calc is not None:
            calc.close()
    p.bring_to_front()
    assert focus(p)[0] == CAPACITY
    press(p, "Shift+Tab", "#website")
    press(p, "Enter", "website")
    assert draft() == before
    assert log[offset:] == [("GET", CAPACITY, 200), ("GET", RECALC, 200)], log[offset:]


def commit(p, n, log):
    if n > 1:
        tab(p, "#title")
        press(p, "Enter", "title")
    else:
        tab(p, "title")
    tab(p, "workflow", "preview", "save")
    press(p, "Shift+Tab", "preview")
    tab(p, "save")
    offset = len(log)
    press(p, "Enter", "website")
    assert log[offset:offset+2] == [("POST","/fixture/",303),("GET","/fixture/",200)], log
    assert p.locator(".choices a").count() == n
    assert p.locator("[aria-current]").inner_text() == f"№ {n}"


def scenario(browser, db, width, height, scale, scheme, out):
    ctx = browser.new_context(offline=True, service_workers="block", color_scheme=scheme,
                              viewport={"width":width,"height":height}, device_scale_factor=scale)
    ctx.set_default_timeout(3000)
    log = []
    client = demo(draft_db=db, draft_grants=(READ,WRITE)).test_client(use_cookies=False)
    p = open_page(ctx,client,log)
    assert p.evaluate("devicePixelRatio") == scale
    tab(p, "#main")
    assert p.locator(".skip:focus").count() == 1
    tab(p, "#main", "#product", "#row1", "#row2", "#row3", "#row4", "#infrastructure", "#website")
    if width == 1440 and scheme == "light":
        p.screenshot(path=out/"after-nav.png",scale="css")
    tab(p, CAPACITY)
    press(p, "Shift+Tab", "#website")
    press(p, "Shift+Tab", "#infrastructure")
    tab(p, "#website")
    press(p, "Enter", "website")
    tab(p, "title")
    edit(p, "Календарь заседаний")
    check_calculator(p, client, db, log)
    commit(p, 1, log)
    other = open_page(ctx,client,log)
    tab(other, "#main")
    press(other, "Enter", "main")
    tab(other, "#title")
    press(other, "Enter", "title")
    edit(other, "Текст из второй вкладки")
    tab(p, "#title")
    press(p, "Enter", "title")
    edit(p, "Новая версия")
    commit(p, 2, log)
    tab(other, "#title")
    press(other, "Enter", "title")
    tab(other, "workflow", "preview", "save")
    press(other, "Space", "website")
    assert ("POST", "/fixture/", 409) in log
    assert "другой вкладке" in other.get_by_role("alert").inner_text()
    tab(other, "#conflict")
    press(other, "Enter", "conflict")
    tab(other, "/fixture/current#website")
    if width == 320:
        other.screenshot(path=out/f"conflict-{scheme}.png",scale="css")
    press(other, "Enter", "website")
    assert other.locator("#title").input_value() == "Новая версия"
    tab(p, "#title", "/fixture/versions/2#website", "/fixture/versions/1#website")
    press(p, "Enter", "website")
    assert p.locator("[aria-current]").inner_text() == "№ 1"
    tab(p, "#title")
    press(p, "Enter", "title")
    assert p.locator("#title").input_value() == "Календарь заседаний"
    tab(p, "workflow", "preview")
    press(p, "Enter", "website")
    if width == 720:
        p.screenshot(path=out/f"review-{scheme}.png",scale="css")
    commit(p, 3, log)
    p.reload()
    assert p.locator("#title").input_value() == "Календарь заседаний"
    assert db.execute("SELECT generation FROM main.draft_heads").fetchone() == (3,)
    assert all(status in (200,303,409) for _,_,status in log)
    print(width,height,scale,scheme,"PASS",sum(row[-1]==303 for row in log),"native 303",flush=True)
    ctx.close()


def dense(browser, db, scheme, out):
    seed(db,31)
    ctx=browser.new_context(offline=True, viewport={"width":320,"height":460},color_scheme=scheme)
    ctx.set_default_timeout(3000)
    p=open_page(ctx,demo(draft_db=db,draft_grants=(READ,WRITE)).test_client(use_cookies=False),[])
    tab(p,"#main")
    press(p,"Enter","main")
    tab(p,"#title")
    press(p,"Enter","title")
    press(p,"Shift+Tab","/fixture/versions/1#website")
    for n in range(2,32):
        press(p,"Shift+Tab",f"/fixture/versions/{n}#website")
    press(p,"Shift+Tab","#title")
    print("31 versions forward jump and reverse traversal",scheme,"PASS")
    for width in (320,390,720,820,1440):
        p.set_viewport_size({"width":width,"height":720})
        p.reload()
        w, scroll, overflow = large_text(p)
        assert w == scroll and set(overflow) <= {"THEAD.","TR."}, (width,scroll,overflow)
        if width == 320:
            p.screenshot(path=out/f"text-{scheme}.png",scale="css")
        print("text x2",width,scheme,"PASS")
    ctx.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM","/tmp/chromium"))
        print("Chromium",browser.version)
        for scheme in ("light","dark"):
            for params in ((1440,320,1),(390,700,1),(720,450,2),(320,360,2)):
                with TemporaryDirectory() as root, closing(sqlite3.connect(Path(root)/"synthetic.db")) as db:
                    initialize(db)
                    scenario(browser,db,*params,scheme,Path.cwd())
            with closing(sqlite3.connect(":memory:")) as db:
                initialize(db)
                dense(browser,db,scheme,Path.cwd())
        browser.close()
