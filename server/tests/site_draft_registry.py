"""Synthetic, dedicated SQLite store. No routes, credentials or execution.

The harness owns the connection, clock, grants and adapter. None are wire inputs.
Hashes detect inconsistent records, not a coordinated rewrite of the database.
"""
from contextlib import contextmanager
from dataclasses import dataclass, astuple
from hashlib import sha256
import json
import re

from admincenter import site_content as site

MAX_HISTORY = 32
MAX_BYTES = 65536
MAX_TIME = 253402300799
MAX_AGE = 300

DDL = {
    "draft_versions": """CREATE TABLE draft_versions (
 operator TEXT NOT NULL, generation INTEGER NOT NULL, revision TEXT NOT NULL,
 content BLOB NOT NULL CHECK(length(content) BETWEEN 1 AND 65536),
 PRIMARY KEY(operator,generation)) STRICT, WITHOUT ROWID""",
    "draft_receipts": """CREATE TABLE draft_receipts (
 operator TEXT NOT NULL, request_id TEXT NOT NULL, generation INTEGER NOT NULL,
 inputs TEXT NOT NULL, recorded INTEGER NOT NULL, receipt TEXT NOT NULL,
 PRIMARY KEY(operator,request_id), UNIQUE(operator,generation)) STRICT, WITHOUT ROWID""",
    "draft_heads": """CREATE TABLE draft_heads (
 operator TEXT PRIMARY KEY, generation INTEGER NOT NULL, revision TEXT NOT NULL,
 receipt TEXT NOT NULL) STRICT, WITHOUT ROWID""",
}


@dataclass(frozen=True, repr=False)
class WebsiteGrant:
    operator_binding: str
    domain: str
    scope: str
    mfa_verified: bool
    verified_at: int
    expires_at: int


@dataclass(frozen=True, repr=False)
class Catalog:
    approved: tuple
    billing_revision: str


@dataclass(frozen=True, repr=False)
class LiveSnapshot:
    revision: str
    previously_published: tuple


@dataclass(frozen=True, repr=False)
class Receipt:
    generation: int
    revision: str
    receipt_id: str


@dataclass(frozen=True, repr=False)
class Version:
    receipt: Receipt
    canonical: bytes


def _hex(value, length=64):
    return type(value) is str and len(value) == length and re.fullmatch("[0-9a-f]+", value)


def _time(value):
    return type(value) is int and 0 <= value <= MAX_TIME


def _authorize(grant, scope, now):
    if not (type(grant) is WebsiteGrant and _hex(grant.operator_binding)
            and type(grant.domain) is str and grant.domain == "website"
            and type(grant.scope) is str and grant.scope == scope
            and grant.mfa_verified is True and _time(now)
            and _time(grant.verified_at) and _time(grant.expires_at)
            and grant.verified_at <= now < grant.expires_at <= grant.verified_at + MAX_AGE):
        raise PermissionError("website grant required")
    return grant.operator_binding


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode()


def _hash(value):
    return sha256(_encode(value)).hexdigest()


def _generation(n, minimum=1):
    if type(n) is not int or not minimum <= n <= MAX_HISTORY:
        raise ValueError("invalid generation")


def _preview(draft, catalog):
    if type(catalog) is not Catalog or type(catalog.approved) is not tuple:
        raise ValueError("trusted catalog required")
    if (type(draft) is not dict or len(draft) != 4
            or type(draft.get("texts")) is not dict or len(draft["texts"]) > len(site.SECTIONS)
            or type(draft.get("screens")) is not dict or len(draft["screens"]) > len(site.SCREEN_SLOTS)
            or type(draft.get("news")) is not list or len(draft["news"]) > 20
            or any(type(item) is not dict or len(item) != 4 for item in draft["news"])):
        raise ValueError("invalid draft shape")
    result = site.preview(draft, catalog.approved, catalog.billing_revision)
    if len(_encode(draft)) > MAX_BYTES:
        raise ValueError("draft too large")
    content = result["content"]
    texts = list(content["texts"].values())
    for item in content["news"]:
        texts.extend((item["title"], item["body"]))
    # Synthetic copy only. Never resolve paths, links, markup or raw assets.
    if any(re.search(r"[/\\]|(?:^|\s)[.~]?(?:[^\s.]+\.)+[^\s.]+|[a-zA-Z]+:", s)
           for s in texts):
        raise ValueError("plain copy required")
    raw = _encode(content)
    if len(raw) > MAX_BYTES:
        raise ValueError("preview too large")
    return raw, result["revision"]


def _restore(raw):
    """Rebuild historical descriptors for integrity checks only, never admission."""
    obj = json.loads(raw)
    assets = {}

    def ident(a):
        asset = site.ApprovedAsset(a["id"], a["kind"], a["sha256"], a["bytes"])
        if assets.setdefault(asset.asset_id, asset) != asset:
            raise ValueError("inconsistent asset")
        return asset.asset_id

    download = obj["windows_download"]
    draft = dict(texts=obj["texts"], news=obj["news"],
                 screens={k: ident(a) for k, a in obj["screens"].items()},
                 windows_download=None if download is None else ident(download))
    return draft, Catalog(tuple(assets.values()), obj["billing_revision"])


def _schema(db):
    # Exact inventory including SQLite's automatic unique index.
    expected = {("table", name, name, sql) for name, sql in DDL.items()}
    expected.add(("index", "sqlite_autoindex_draft_receipts_2", "draft_receipts", None))
    actual = {tuple(row) for row in db.execute(
        "SELECT type,name,tbl_name,sql FROM main.sqlite_schema")}
    if actual != expected or db.execute("SELECT 1 FROM temp.sqlite_schema LIMIT 1").fetchone():
        raise RuntimeError("unexpected draft schema")


@contextmanager
def _transaction(db, initialize=False):
    if db.in_transaction:
        raise RuntimeError("dedicated transaction required")
    db.execute("BEGIN IMMEDIATE")
    try:
        if initialize and not db.execute("SELECT 1 FROM main.sqlite_schema LIMIT 1").fetchone():
            for sql in DDL.values():
                db.execute(sql.replace("CREATE TABLE ", "CREATE TABLE main.", 1))
        _schema(db)
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def initialize(db):
    with _transaction(db, initialize=True):
        pass


def _history(db, operator, now):
    """Verify both directions of the bounded generation / receipt relation."""
    params = (operator, MAX_HISTORY + 1)
    versions = db.execute("""SELECT generation,revision,content FROM main.draft_versions
        WHERE operator=? ORDER BY generation LIMIT ?""", params).fetchall()
    receipts = db.execute("""SELECT generation,request_id,inputs,recorded,receipt
        FROM main.draft_receipts WHERE operator=? ORDER BY generation LIMIT ?""", params).fetchall()
    head = db.execute("""SELECT generation,revision,receipt FROM main.draft_heads
        WHERE operator=?""", (operator,)).fetchone()
    if len(versions) > MAX_HISTORY or len(versions) != len(receipts):
        raise RuntimeError("incomplete draft history")
    previous, last_time, history, retries = "", 0, [], {}
    for n, (v, r) in enumerate(zip(versions, receipts), 1):
        generation, revision, raw = v
        seq, key, inputs, recorded, rid = r
        if not (generation == seq == n and _hex(key, 32) and key not in retries
                and _hex(inputs) and _time(recorded) and last_time <= recorded <= now
                and type(raw) is bytes and 0 < len(raw) <= MAX_BYTES
                and sha256(raw).hexdigest() == revision
                and rid == _hash([operator, n, revision, key, inputs, recorded, previous])):
            raise RuntimeError("invalid draft receipt or version")
        try:
            if _preview(*_restore(raw)) != (raw, revision):
                raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise RuntimeError("invalid stored preview") from exc
        receipt = Receipt(n, revision, rid)
        history.append(Version(receipt, raw))
        retries[key] = (inputs, receipt)
        previous, last_time = rid, recorded
    expected = astuple(history[-1].receipt) if history else None
    if (tuple(head) if head is not None else None) != expected:
        raise RuntimeError("invalid draft head")
    return history, retries


class Registry:
    def __init__(self, db, *, clock, adapter):
        self.db, self.clock, self.adapter = db, clock, adapter

    @contextmanager
    def _access(self, grant, scope):
        operator = _authorize(grant, scope, self.clock())
        with _transaction(self.db):
            now = self.clock()
            _authorize(grant, scope, now)  # Lock acquisition can outlast the grant.
            history, retries = _history(self.db, operator, now)
            yield operator, now, history, retries
            end = self.clock()
            _authorize(grant, scope, end)
            if end < now:
                raise RuntimeError("clock moved backwards")

    def head(self, grant):
        with self._access(grant, "read") as (_, _, history, _):
            return history[-1] if history else None

    def get_version(self, grant, generation):
        with self._access(grant, "read") as (_, _, history, _):
            _generation(generation)
            return history[generation - 1] if generation <= len(history) else None

    def history(self, grant, *, limit=10):
        with self._access(grant, "read") as (_, _, history, _):
            _generation(limit)
            return tuple(v.receipt for v in reversed(history[-limit:]))

    def save(self, grant, *, request_id, expected_generation, draft, previewed_revision):
        with self._access(grant, "write") as (operator, now, history, retries):
            _generation(expected_generation, 0)
            if not _hex(request_id, 32) or not _hex(previewed_revision):
                raise ValueError("invalid request")
            catalog = self.adapter.catalog()
            raw, revision = _preview(draft, catalog)
            if revision != previewed_revision:
                raise ValueError("preview changed")
            # Include original strings before NFC, not only the normalized digest.
            inputs = _hash([expected_generation, draft, revision,
                            [astuple(a) for a in catalog.approved]])
            if request_id in retries:
                old, receipt = retries[request_id]
                if old != inputs or receipt.revision != revision:
                    raise ValueError("request conflict")
                return receipt
            if expected_generation != len(history):
                raise ValueError("stale head")
            if len(history) == MAX_HISTORY:
                raise ValueError("history full")
            n = len(history) + 1
            previous = history[-1].receipt.receipt_id if history else ""
            rid = _hash([operator, n, revision, request_id, inputs, now, previous])
            self.db.execute("INSERT INTO main.draft_versions VALUES (?,?,?,?)",
                            (operator, n, revision, raw))
            self.db.execute("INSERT INTO main.draft_receipts VALUES (?,?,?,?,?,?)",
                            (operator, request_id, n, inputs, now, rid))
            if history:
                updated = self.db.execute("""UPDATE main.draft_heads
                    SET generation=?, revision=?, receipt=?
                    WHERE operator=? AND generation=? AND receipt=?""",
                    (n, revision, rid, operator, expected_generation, previous))
                if updated.rowcount != 1:
                    raise RuntimeError("head conflict")
            else:
                self.db.execute("INSERT INTO main.draft_heads VALUES (?,?,?,?)",
                                (operator, n, revision, rid))
            return Receipt(n, revision, rid)

    def request_change(self, grant, *, generation, action, expected_live, previewed_revision):
        """Pure intent from an explicitly selected saved version, no live state writes."""
        with self._access(grant, "request") as (_, _, history, _):
            _generation(generation)
            if generation > len(history) or not _hex(previewed_revision):
                raise ValueError("missing preview")
            version = history[generation - 1]
            draft, _ = _restore(version.canonical)
            catalog = self.adapter.catalog()
            if (previewed_revision != version.receipt.revision
                    or _preview(draft, catalog) != (version.canonical, previewed_revision)):
                raise ValueError("stale preview")
            live = self.adapter.live_snapshot()
            if (type(live) is not LiveSnapshot or not _hex(live.revision)
                    or type(live.previously_published) is not tuple
                    or len(live.previously_published) > 100
                    or not all(_hex(x) for x in live.previously_published)
                    or len(set(live.previously_published)) != len(live.previously_published)):
                raise ValueError("invalid trusted history")
            return site.change_request(action, draft, catalog.approved, catalog.billing_revision,
                                       expected_live=expected_live, observed_live=live.revision,
                                       previewed_revision=previewed_revision,
                                       previously_published=live.previously_published)
