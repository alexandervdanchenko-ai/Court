import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

import pytest

from console_preview import OPERATOR, SAMPLE, demo
from site_draft_registry import WebsiteGrant, initialize

READ = WebsiteGrant(OPERATOR, "website", "read", True, 1000, 1200)
WRITE = replace(READ, scope="write")
REQUEST = replace(READ, scope="request")
PATH = "/fixture/"


def token(response):
    return re.search('name="csrf" value="([a-f0-9]{64})"', response.text)[1]


def form(page, title, action="preview"):
    return dict(SAMPLE, title=title, csrf=token(page), action=action)


def save(c, page, title):
    preview = c.post(PATH, data=form(page, title))
    assert preview.status_code == 200 and 'value="save"' in preview.text
    post = form(preview, title, "save")
    response = c.post(PATH, data=post)
    assert response.status_code == 303 and response.location == "/fixture/#website"
    assert c.post(PATH, data=post).status_code == 303
    return c.get(PATH)


@pytest.fixture
def db(tmp_path):
    with closing(sqlite3.connect(tmp_path/"drafts.db")) as connection:
        initialize(connection)
        yield connection


def client(db, grants=(READ, WRITE), **kwargs):
    return demo(draft_db=db, draft_grants=grants, **kwargs).test_client()


def test_history_restore_requires_review(db):
    c = client(db, (READ, WRITE, REQUEST))
    with patch("admincenter.site_content.change_request") as live:
        first = save(c, c.get(PATH), "Текст & пример")
        assert "Текущая версия № 1" in first.text and "Текст &amp; пример" in first.text
        second = save(c, first, "Другая")
        assert "Текущая версия № 2" in second.text
        old = c.get(PATH+"versions/1")
        assert "Выбрана версия № 1" in old.text and "Текст &amp; пример" in old.text
        assert 'value="save"' not in old.text
        assert c.post(PATH, data=form(old, "Текст & пример", "save")).status_code == 409
        restored = save(c, old, "Текст & пример")
        assert "Текущая версия № 3" in restored.text
        assert "Другая" in c.get(PATH+"versions/2").text
        assert "Текст &amp; пример" in client(db).get(PATH).text
        assert c.get(PATH+"versions/4").status_code == 404
        assert db.execute("SELECT count(*) FROM main.draft_versions").fetchone()[0] == 3
        live.assert_not_called()


def test_stale_before_review_and_commit(db):
    c = client(db)
    page = c.get(PATH)
    stale = c.post(PATH, data=form(page, "Старый"))
    save(c, page, "Новый")
    for payload in (form(page, "Старый"), form(stale, "Старый", "save")):
        conflict = c.post(PATH, data=payload)
        assert conflict.status_code == 409 and "в другой вкладке" in conflict.text
        assert "Старый" in conflict.text and "readonly" in conflict.text
        assert 'value="save"' not in conflict.text
    assert "Новый" in c.get(PATH).text
    assert db.execute("SELECT generation FROM main.draft_heads").fetchone() == (1,)


@pytest.mark.parametrize("grants", [(), (WRITE,), (REQUEST,), (WRITE, REQUEST)])
def test_no_read_no_site(db, grants):
    c = client(db, grants)
    assert SAMPLE["title"] not in c.get(PATH).text
    assert c.get(PATH+"versions/1").status_code == 404
    assert c.post(PATH, data={}).status_code == 404


@pytest.mark.parametrize("extra", [(), (REQUEST,), (replace(WRITE, expires_at=1000),),
                                   (replace(WRITE, domain="product"),)])
def test_no_write(db, extra):
    c = client(db, (READ, *extra))
    preview = c.post(PATH, data=form(c.get(PATH), "Проба"))
    assert 'value="save"' not in preview.text
    assert c.post(PATH, data=form(preview, "Проба", "save")).status_code == 403
    assert db.total_changes == 0


def test_expiry_and_binding(db):
    now = [1000]
    c = client(db, clock=lambda: now[0])
    p = c.post(PATH, data=form(c.get(PATH), "Текст"))
    now[0] = 1200
    assert c.post(PATH, data=form(p, "Текст", "save")).status_code == 403
    assert c.get(PATH).status_code == 403
    with pytest.raises(ValueError):
        client(db, (READ, replace(WRITE, operator_binding="b"*64)))
    assert db.total_changes == 0


def test_csrf_methods_fields_and_review_binding(db):
    app = demo(draft_db=db, draft_grants=(READ, WRITE))
    c, other = app.test_client(), app.test_client()
    page = c.get(PATH)
    p = c.post(PATH, data=form(page, "Текст"))
    post = form(p, "Текст", "save")
    other.get(PATH)
    assert other.post(PATH, data=post).status_code == 403
    assert c.post(PATH, data=post, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    assert c.post(PATH, data=dict(post, csrf="wrong")).status_code == 403
    assert c.post(PATH, data=dict(post, title="Правка")).status_code == 409
    for key in ("operator", "scope", "generation", "request_id", "revision", "selected",
                "billing_revision", "history", "approved", "expected_live"):
        assert c.post(PATH, data={**post, key:"1"}).status_code == 400
    for extra in (dict(csrf=[token(p)]*2), dict(action=["save"]*2), dict(action="publish"),
                  dict(action="rollback"), dict(action="request")):
        assert c.post(PATH, data={**post, **extra}).status_code == 400
    assert c.post(PATH, data=SAMPLE).status_code == 400
    assert c.post(PATH, json=post).status_code == 415
    assert c.put(PATH, data=post).status_code == 405
    assert c.post(PATH+"versions/1", data=post).status_code == 405
    assert c.get(PATH+"?action=save").status_code == 404
    bad = c.post(PATH, data=form(page, "</textarea><b>"))
    assert bad.status_code == 422 and "&lt;/textarea&gt;" in bad.text
    assert 'value="save"' not in bad.text
    assert db.total_changes == 0
