from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import sqlite3
from threading import Barrier

import pytest

from admincenter import site_content as site
import site_draft_registry as reg

READ = reg.WebsiteGrant("a"*64, "website", "read", True, 970, 1100)
WRITE = replace(READ, scope="write")
REQUEST = replace(READ, scope="request")
IMAGE = site.ApprovedAsset("screen", "image", "1"*64, 4321)
EXE = site.ApprovedAsset("installer", "windows-installer", "2"*64, 1234)
CAT = reg.Catalog((IMAGE, EXE), "3"*64)
LIVE = "4"*64
KEY = "5"*32


class Adapter:
    catalog_value = CAT
    snapshot = reg.LiveSnapshot(LIVE, ())

    def catalog(self):
        return self.catalog_value

    def live_snapshot(self):
        return self.snapshot


def open_store(path):
    db = sqlite3.connect(path, isolation_level=None)
    reg.initialize(db)
    return reg.Registry(db, clock=lambda: 1000, adapter=Adapter())


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "fixture.sqlite")
    with closing(s.db):
        yield s


def data(title="И\u0306од"):
    return dict(texts={"title": title}, screens={"registry": "screen"},
                news=[dict(id="update", date="2026-01-01", title="Тест", body="Пример")],
                windows_download="installer")


def inputs(draft=None, generation=0, key=KEY):
    draft = data() if draft is None else draft
    revision = site.preview(draft, CAT.approved, CAT.billing_revision)["revision"]
    return dict(request_id=key, expected_generation=generation,
                draft=draft, previewed_revision=revision)


def intent(receipt, **changes):
    return dict(dict(generation=receipt.generation, expected_live=LIVE,
                     previewed_revision=receipt.revision, action="publish"), **changes)


def test_reopen_canonical_retry_and_isolation(tmp_path):
    path = tmp_path / "physical.sqlite"
    s = open_store(path)
    original = inputs()
    with closing(s.db):
        assert s.head(READ) is None
        first = s.save(WRITE, **original)
        original["draft"]["texts"]["title"] = "Изменено"
        second = s.save(WRITE, **inputs(data("Далее"), 1, "6"*32))
    assert path.stat().st_size
    s = open_store(path)
    with closing(s.db):
        assert s.save(WRITE, **inputs()) == first
        assert s.head(READ).receipt == second
        assert s.history(READ, limit=1) == (second,)
        assert s.history(READ) == (second, first)
        raw = s.get_version(READ, 1).canonical
        obj = json.loads(raw)
        assert obj["texts"]["title"] == "Йод"
        assert obj["windows_download"]["sha256"] == EXE.digest
        assert raw == json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        assert sha256(raw).hexdigest() == first.revision
        for other in (inputs(data("Йод")), inputs(generation=1), inputs(data("Другое"))):
            with pytest.raises(ValueError, match="request conflict"):
                s.save(WRITE, **other)
        b = replace(READ, operator_binding="b"*64)
        assert s.head(b) is None and s.get_version(b, 1) is None
        with pytest.raises(ValueError):
            s.request_change(replace(b, scope="request"), **intent(first))
        assert s.save(replace(b, scope="write"), **inputs()).receipt_id != first.receipt_id
        assert s.head(READ).receipt == second


@pytest.mark.parametrize("same", [True, False])
def test_two_connections(tmp_path, same):
    path = tmp_path / "race.sqlite"
    barrier = Barrier(2)

    def submit(key):
        s = open_store(path)
        with closing(s.db):
            barrier.wait(timeout=5)
            try:
                return s.save(WRITE, **inputs(key=key))
            except ValueError as e:
                assert str(e) == "stale head"
                return None

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(submit, [KEY, KEY if same else "6"*32]))
    s = open_store(path)
    with closing(s.db):
        only, = s.history(READ)
        assert outcomes.count(only) == (2 if same else 1)
        assert outcomes.count(None) == (0 if same else 1)


@pytest.mark.parametrize("change", [
    dict(domain="product"), dict(domain="infrastructure"), dict(scope="request"),
    dict(scope="read"), dict(mfa_verified=1), dict(mfa_verified=False),
    dict(verified_at=1001), dict(verified_at=699), dict(expires_at=1000),
    dict(expires_at=1271), dict(verified_at=True), dict(operator_binding="user"),
])
def test_retry_requires_current_write(store, change):
    store.save(WRITE, **inputs())
    with pytest.raises(PermissionError):
        store.save(replace(WRITE, **change), **inputs())


def test_scopes_clock_rollback(store):
    for bad in (WRITE, REQUEST, None, {"domain": "website"}):
        with pytest.raises(PermissionError):
            store.head(bad)
    ticks = iter([1000, 1000, 1100])
    store.clock = lambda: next(ticks)
    with pytest.raises(PermissionError):
        store.save(WRITE, **inputs())
    store.clock = lambda: 1000
    assert store.head(READ) is None
    r = store.save(WRITE, **inputs())
    for bad in (WRITE, READ, replace(REQUEST, expires_at=1000)):
        with pytest.raises(PermissionError):
            store.request_change(bad, **intent(r))


@pytest.mark.parametrize("sql", [
    "UPDATE draft_versions SET content=x'7b7d' WHERE generation=1",
    "UPDATE draft_versions SET revision='bad'",
    "UPDATE draft_heads SET generation=1",
    "UPDATE draft_heads SET receipt='bad'",
    "UPDATE draft_heads SET revision='bad'",
    "DELETE FROM draft_heads",
    "UPDATE draft_receipts SET recorded=1001",
    "UPDATE draft_receipts SET inputs='bad'",
    "UPDATE draft_receipts SET request_id='bad' WHERE generation=1",
    "UPDATE draft_receipts SET receipt='bad'",
    "DELETE FROM draft_receipts WHERE generation=1",
    "DELETE FROM draft_versions WHERE generation=2",
])
def test_damage(store, sql):
    r = store.save(WRITE, **inputs())
    store.save(WRITE, **inputs(data("Ещё"), 1, "6"*32))
    store.db.execute(sql)
    for call in (lambda: store.head(READ), lambda: store.get_version(READ, 2),
                 lambda: store.save(WRITE, **inputs()),
                 lambda: store.request_change(REQUEST, **intent(r))):
        with pytest.raises(RuntimeError):
            call()
        assert not store.db.in_transaction


@pytest.mark.parametrize("sql", [
    "CREATE TRIGGER unwanted AFTER INSERT ON draft_heads BEGIN SELECT 1; END",
    "CREATE TEMP TRIGGER unwanted AFTER INSERT ON main.draft_versions BEGIN SELECT 1; END",
    "CREATE TEMP TABLE draft_versions (x)",
    "ALTER TABLE draft_heads ADD COLUMN extra TEXT",
    "CREATE INDEX unexpected ON draft_heads(revision)",
])
def test_strict_schema(store, sql):
    store.db.execute(sql)
    with pytest.raises(RuntimeError):
        reg.initialize(store.db)
    with pytest.raises(RuntimeError):
        store.save(WRITE, **inputs())
    assert store.db.execute("SELECT count(*) FROM main.draft_versions").fetchone() == (0,)


def test_borrowed_transaction(store):
    store.db.execute("BEGIN")
    with pytest.raises(RuntimeError):
        reg.initialize(store.db)
    with pytest.raises(RuntimeError):
        store.save(WRITE, **inputs())
    assert store.db.in_transaction
    store.db.rollback()


@pytest.mark.parametrize("catalog", [
    replace(CAT, billing_revision="9"*64),
    replace(CAT, approved=(EXE,)),
    replace(CAT, approved=(IMAGE, replace(EXE, digest="8"*64))),
    replace(CAT, approved=(replace(IMAGE, size=1), EXE)),
])
def test_revalidate(store, catalog):
    r = store.save(WRITE, **inputs())
    store.adapter.catalog_value = catalog
    with pytest.raises(ValueError):
        store.request_change(REQUEST, **intent(r))
    with pytest.raises(ValueError):
        store.save(WRITE, **inputs())
    assert store.head(READ).receipt == r


def test_intent_only(store):
    r = store.save(WRITE, **inputs())
    before = store.db.total_changes
    for changes in (dict(expected_live="0"*64), dict(action="rollback"),
                    dict(action="unknown"), dict(previewed_revision="0"*64)):
        with pytest.raises(ValueError):
            store.request_change(REQUEST, **intent(r, **changes))
    for history in ((r.revision, r.revision), ("bad",), (LIVE,)*101):
        store.adapter.snapshot = reg.LiveSnapshot(LIVE, history)
        for action in ("publish", "rollback"):
            with pytest.raises(ValueError):
                store.request_change(REQUEST, **intent(r, action=action))
    store.adapter.snapshot = reg.LiveSnapshot(LIVE, (r.revision,))
    for action in ("publish", "rollback"):
        result = store.request_change(REQUEST, **intent(r, action=action))
        assert result["target_revision"] == r.revision
        assert result["execution"] == "not-executed" and result["action"] == action
    assert store.db.total_changes == before
    assert store.adapter.snapshot.revision == LIVE


def test_bounded_history(store):
    for n in range(reg.MAX_HISTORY):
        last = inputs(generation=n, key=f"{n:032x}")
        r = store.save(WRITE, **last)
    assert store.save(WRITE, **last) == r
    with pytest.raises(ValueError, match="history full"):
        store.save(WRITE, **inputs(generation=reg.MAX_HISTORY))
    for limit in (0, True, 33):
        with pytest.raises(ValueError):
            store.history(READ, limit=limit)
    assert len(store.history(READ, limit=32)) == 32


def test_bounds_and_copy(store):
    draft = data()
    draft["texts"] = {k: "я"*3000 for k in site.SECTIONS}
    with pytest.raises(ValueError, match="too large"):
        store.save(WRITE, **inputs(draft))
    for text in ("../tmp", "A:\\tmp", "example.invalid", "<p>", "https://example.invalid",
                 "x"*3001):
        with pytest.raises(ValueError):
            store.save(WRITE, **inputs(data(text)))
    for change in (dict(expected_generation=False), dict(request_id="a"*33),
                   dict(previewed_revision="f"*64)):
        with pytest.raises(ValueError):
            store.save(WRITE, **{**inputs(), **change})
    assert store.head(READ) is None

def test_grant_expires_at_lock_acquisition(store):
    ticks = iter([1099, 1100])
    store.clock = lambda: next(ticks)
    with pytest.raises(PermissionError):
        store.save(WRITE, **inputs())
    assert not store.db.in_transaction
    store.clock = lambda: 1101
    assert store.head(replace(READ, verified_at=1100, expires_at=1150)) is None


def test_retry_requires_exact_catalog_even_when_render_unchanged(store):
    original = store.save(WRITE, **inputs())
    store.adapter.catalog_value = replace(CAT, approved=(EXE, IMAGE))
    with pytest.raises(ValueError, match="request conflict"):
        store.save(WRITE, **inputs())
    assert store.head(READ).receipt == original


def test_current_live_must_match_and_not_equal_target(store):
    r = store.save(WRITE, **inputs())
    store.adapter.snapshot = reg.LiveSnapshot(r.revision, ())
    for expected in (LIVE, r.revision):
        with pytest.raises(ValueError):
            store.request_change(REQUEST, **intent(r, expected_live=expected))


def test_untrusted_history_cannot_be_injected(store):
    r = store.save(WRITE, **inputs())
    with pytest.raises(TypeError):
        store.request_change(REQUEST, **intent(r, action="rollback"),
                             previously_published=(r.revision,))
    with pytest.raises(ValueError):
        store.save(WRITE, **{**inputs(), "draft": {**data(), "path": "/tmp"}})
