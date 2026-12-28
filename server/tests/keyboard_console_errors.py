"""Offline companion to keyboard_console_fixture.py. Same launch environment."""
import os
import sqlite3
from contextlib import closing

from playwright.sync_api import sync_playwright

from console_preview import BINDING, NOW, ReadGrant, create_fixture
from keyboard_console_fixture import open_page, press, seed, tab
from site_draft_registry import initialize
from test_console_health_projection import GRANT, PRODUCT, READ as INFRA, snapshot
from test_console_history import READ, WRITE


def replace_text(page, value):
    page.keyboard.press("Control+a")
    page.keyboard.insert_text(value)
    assert not page.locator("#snapshot, [value=save]").count()


def check(page, log, both):
    assert page.locator("#product p").inner_text() == "Действия в демонстрации недоступны."
    assert page.locator("#product p").evaluate("e => getComputedStyle(e).clipPath === 'none'")
    assert page.locator("#product button:disabled").count() == 4
    server = page.locator("#infrastructure")
    assert "Наблюдение" in server.inner_text()
    assert "Процессор не входит в снимок" in server.inner_text()
    assert server.locator("button:disabled").count() == 2
    assert page.locator("#website button:disabled").count() == 2
    tab(page, "#main", "#main", "#product", "#row1", "#row2", "#row3", "#row4",
        "#infrastructure", "#website")
    press(page, "Enter", "website")
    if both:
        tab(page, "#title")
        press(page, "Enter", "title")
    else:
        tab(page, "title")
    if both:
        replace_text(page, " Заголовок")
    tab(page, "workflow")
    replace_text(page, " Описание")
    tab(page, "preview")
    press(page, "Enter", "website")
    assert ("POST", "/fixture/", 422) in log
    assert not page.locator("#snapshot, [value=save]").count()
    links = page.locator("#error-summary a")
    names = ["title", "workflow"] if both else ["workflow"]
    assert links.count() == len(names)
    box = links.first.bounding_box()
    assert 0 <= box["y"] and box["y"] + box["height"] <= 360, box
    for name in names:
        assert page.locator("#" + name).get_attribute("aria-invalid") == "true"
        assert page.locator("#" + name).get_attribute("aria-describedby") == "error-" + name
        assert page.locator("#error-" + name + "[role=alert]").is_visible()
    tab(page, "#" + names[0])
    press(page, "Enter", names[0])
    if both:
        replace_text(page, "Заголовок")
        assert links.count() == 1 and links.first.get_attribute("href") == "#workflow"
        assert page.locator("#workflow").get_attribute("aria-invalid") == "true"
        tab(page, "workflow")
    replace_text(page, "Описание")
    assert not links.count() and not page.locator("[aria-invalid]").count()
    assert "Обновите предпросмотр" in page.locator("#error-summary").inner_text()
    for name in names:
        assert "Проверка устарела" in page.locator("#error-" + name + "[role=status]").inner_text()
    tab(page, "preview")
    press(page, "Enter", "website")
    assert not page.locator("#error-summary, [role=alert]").count()
    assert page.locator("#snapshot p").first.inner_text() == "Описание"
    assert page.locator("[value=save]").count() == 1
    if both:
        tab(page, "#title")
        press(page, "Enter", "title")
    else:
        tab(page, "title")
    replace_text(page, "Новая правка")
    assert [s for m, _, s in log if m == "POST"] == [422, 200]
    assert all(path in ("/fixture/", "/fixture/editor.js") for _, path, _ in log)
    return round(box["y"] + box["height"], 1)


def scenario(browser, db, scheme, scale, both):
    initialize(db)
    if both:
        seed(db, 3)
    app = create_fixture(owner=True, infra=INFRA, health_snapshot=dict(snapshot(), memory_pct=None),
                         grants=(GRANT, PRODUCT, ReadGrant("website", BINDING, True, NOW+300)),
                         draft_db=db, draft_grants=(READ, WRITE))
    ctx = browser.new_context(offline=True, service_workers="block", color_scheme=scheme,
                              viewport={"width": 320, "height": 360})
    ctx.set_default_timeout(3000)
    if scale == 2:
        ctx.add_init_script("""document.addEventListener("DOMContentLoaded", () => {
            const sizes = Array.from(document.querySelectorAll("body, body *"),
                e => [e, parseFloat(getComputedStyle(e).fontSize)]);
            for (const [e, n] of sizes) e.style.fontSize = (2 * n) + "px";
        });""")
    log = []
    page = open_page(ctx, app.test_client(use_cookies=False), log)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    changes = db.total_changes
    bottom = check(page, log, both)
    assert db.total_changes == changes and not errors, errors
    assert page.locator("#title").evaluate("e => parseFloat(getComputedStyle(e).fontSize)") == 16*scale
    print("PASS", scheme, scale, "both" if both else "workflow", "link bottom", bottom, flush=True)
    ctx.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM", "/tmp/chromium"))
        print("Chromium", browser.version)
        for theme in ("light", "dark"):
            for factor in (1, 2):
                for multiple in (False, True):
                    with closing(sqlite3.connect(":memory:")) as db:
                        scenario(browser, db, theme, factor, multiple)
        browser.close()
