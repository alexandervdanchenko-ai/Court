"""Synthetic WSGI review, real in-memory draft registry, no publication."""
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

import pytest

import site_draft_registry as reg
from admincenter import site_content as site
from console_preview import BILLING, BINDING, NOW, SAMPLE, ReadGrant, create_fixture
from test_console_history import READ, WRITE, REQUEST, save

WEB = ReadGrant("website", BINDING, True, NOW + 100)
PRODUCT = replace(WEB, domain="product")
EXE = site.ApprovedAsset("setup-one", "windows-installer", "1"*64, 12345)
IMAGE = site.ApprovedAsset("screen-one", "image", "2"*64, 678)
OTHER = replace(EXE, asset_id="private-unused", digest="3"*64, size=987654)
ASSETS = (EXE, IMAGE, OTHER)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as connection:
        reg.initialize(connection)
        yield connection


def client(db, assets=ASSETS, grants=(WEB,), scopes=(READ,), clock=lambda: NOW):
    return create_fixture(grants=grants, owner=True, clock=clock, draft_db=db,
                          draft_grants=scopes, approved=assets).test_client()


def seed(db, n=1, installer=EXE):
    data = dict(texts=dict(SAMPLE, title="Текст & обзор"), screens={"registry": IMAGE.asset_id},
                windows_download=installer.asset_id if installer else None,
                news=[dict(id="story", title="Обзор", date="2026-01-01", body="А & Б")])
    assets = (IMAGE, OTHER) + ((installer,) if installer else ())
    store = reg.Registry(db, clock=lambda: NOW, adapter=Catalog(assets))
    return store.save(WRITE, request_id=f"{n:032x}", expected_generation=n-1,
                      draft=data, previewed_revision=site.preview(data, assets, BILLING)["revision"])


class Catalog:
    def __init__(self, assets):
        self.assets = assets

    def catalog(self):
        return reg.Catalog(self.assets, BILLING)


def url(receipt):
    return "/fixture/review/" + receipt.receipt_id


def test_exact_content_read_only(db):
    head = seed(db)
    c = client(db)
    assert url(head) in c.get("/fixture/").text
    writes = db.total_changes
    with patch.object(site, "change_request", side_effect=AssertionError):
        r = c.get(url(head))
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
        assert "Set-Cookie" not in r.headers
        assert r.data == c.get(url(head)).data
    assert db.total_changes == writes and not db.in_transaction
    for value in (head.revision, EXE.asset_id, EXE.digest, str(EXE.size), IMAGE.asset_id,
                  IMAGE.digest, str(IMAGE.size), "Текст &amp; обзор", "А &amp; Б", BILLING,
                  "Предыдущего черновика нет", "Доступность для скачивания неизвестна"):
        assert value in r.text
    for value in (OTHER.asset_id, OTHER.digest, str(OTHER.size), "<a ", "<form", "<button",
                  "<script", "href=", "src=", "csrf", "Платежи"):
        assert value not in r.text


def test_removed_or_changed_descriptor(db):
    path = url(seed(db))
    for assets in ((IMAGE,), (IMAGE, replace(EXE, digest="a"*64)), (IMAGE, replace(EXE, size=1))):
        denied = client(db, assets).get(path)
        assert denied.status_code == 409
        assert EXE.asset_id not in denied.text and "Текст" not in denied.text


def test_historical_installer_only_as_text(db):
    old = seed(db)
    head = seed(db, 2, None)
    c = client(db, (IMAGE, OTHER))
    stale = c.get(url(old))
    assert stale.status_code == 409 and old.revision not in stale.text
    page = c.get(url(head))
    assert page.status_code == 200
    for value in ("Предыдущий сохранённый черновик № 1", old.revision, head.revision,
                  "Сохранённый черновик № 2", EXE.asset_id, EXE.digest, str(EXE.size)):
        assert value in page.text
    assert page.text.count(EXE.asset_id) == 1
    assert not re.search(r"<(?:a|button|form|script|img)\b", page.text)
    assert OTHER.asset_id not in page.text


def test_no_inherited_or_expired_access(db):
    path = url(seed(db))
    for grants, scopes in (((PRODUCT,), (READ,)), ((WEB,), (WRITE, REQUEST)),
                           ((replace(WEB, operator_binding="other"),), (READ,)),
                           ((WEB,), (replace(READ, mfa_verified=False),)),
                           ((WEB,), (replace(READ, expires_at=NOW),))):
        denied = client(db, grants=grants, scopes=scopes).get(path)
        assert denied.status_code in (403, 404) and EXE.asset_id not in denied.text
    now = NOW
    c = client(db, grants=(PRODUCT, WEB), clock=lambda: now)
    assert c.get(path).status_code == 200
    now = WEB.expires_at
    assert c.get(path).status_code == 403


def test_methods_and_exact_receipt(db):
    head = seed(db)
    c = client(db)
    assert c.post(url(head)).status_code == 405
    assert c.get(url(head)+"?scope=read").status_code == 404
    assert c.get(url(head).replace(head.receipt_id, head.revision)).status_code == 409
    assert c.get("/fixture/review/1").status_code == 404


def test_editor_links_only_to_saved_head(db):
    c = client(db, scopes=(READ, WRITE))
    first = c.get("/fixture/")
    assert "/fixture/review/" not in first.text
    page = save(c, first, "Первая")
    path = re.search(r'href="(/fixture/review/[a-f0-9]{64})"', page.text)[1]
    assert "Первая" in c.get(path).text
    second = save(c, page, "Вторая")
    assert path not in second.text and "/fixture/review/" in second.text
    assert "/fixture/review/" not in c.get("/fixture/versions/1").text
    assert c.get(path).status_code == 409
