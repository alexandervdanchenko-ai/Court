"""Additive tariff snapshot schema; versioned order writer is synthetic-only.

No route, real tariff publication, provider or licensing authority. Legacy
orders are left untouched. A future canonical owner/consent boundary must
enable a separately reviewed writer; this module exposes only a fixture gate.
"""
from dataclasses import dataclass
from datetime import datetime
import os
import re
import sqlite3

LEGACY_AMOUNT = "2000.00"
LEGACY_MINOR = 200000
PERIOD_DAYS = 30
_MAX_MINOR = 10**12
_HASH = re.compile(r"[a-f0-9]{64}\Z",re.ASCII)
_POLICY = re.compile(r"synthetic-[A-Za-z0-9_-]{1,100}\Z",re.ASCII)

# The view rechecks the full order and version binding at read time. A
# missing or invalid bound row may never downgrade to legacy interpretation.
_VALID_MATCH = """
    s.firm_id=o.firm_id AND s.provider=o.provider AND s.shop_id=o.shop_id
    AND s.amount_minor=v.amount_minor AND s.currency=v.currency AND s.period_days=v.period_days
    AND s.policy_id=v.policy_id AND s.currency=o.currency AND s.period_days=o.period_days
    AND o.amount=printf('%d.%02d',s.amount_minor/100,s.amount_minor%100)
    AND o.mode='manual' AND o.save_method=0 AND o.method_fingerprint=''
    AND s.accepted_at=o.created_at AND v.published_at<=s.accepted_at
    AND v.effective_at<=s.accepted_at
    AND NOT EXISTS(SELECT 1 FROM tariff_price_versions next
                   WHERE next.version>v.version AND next.effective_at<=s.accepted_at)
"""
_SCHEMA = {
    "tariff_price_versions": """
CREATE TABLE IF NOT EXISTS tariff_price_versions (
  version INTEGER PRIMARY KEY CHECK(typeof(version)='integer' AND version>0),
  amount_minor INTEGER NOT NULL CHECK(typeof(amount_minor)='integer' AND amount_minor>0 AND amount_minor<=1000000000000),
  currency TEXT NOT NULL CHECK(currency='RUB'),
  period_days INTEGER NOT NULL CHECK(typeof(period_days)='integer' AND period_days=30),
  policy_id TEXT NOT NULL CHECK(length(policy_id) BETWEEN 1 AND 128),
  published_at TEXT NOT NULL CHECK(strftime('%Y-%m-%d %H:%M:%S',published_at) IS NOT NULL AND strftime('%Y-%m-%d %H:%M:%S',published_at)=published_at),
  effective_at TEXT NOT NULL UNIQUE CHECK(strftime('%Y-%m-%d %H:%M:%S',effective_at) IS NOT NULL AND strftime('%Y-%m-%d %H:%M:%S',effective_at)=effective_at),
  CHECK(published_at<=effective_at)
)""",
    "payment_order_tariff_snapshots": """
CREATE TABLE IF NOT EXISTS payment_order_tariff_snapshots (
  order_id TEXT PRIMARY KEY NOT NULL REFERENCES payment_orders(order_id),
  version INTEGER NOT NULL REFERENCES tariff_price_versions(version),
  firm_id INTEGER NOT NULL REFERENCES firms(id),
  provider TEXT NOT NULL, shop_id TEXT NOT NULL,
  amount_minor INTEGER NOT NULL CHECK(typeof(amount_minor)='integer' AND amount_minor>0 AND amount_minor<=1000000000000),
  currency TEXT NOT NULL CHECK(currency='RUB'),
  period_days INTEGER NOT NULL CHECK(typeof(period_days)='integer' AND period_days=30),
  policy_id TEXT NOT NULL CHECK(length(policy_id) BETWEEN 1 AND 128),
  accepted_at TEXT NOT NULL CHECK(strftime('%Y-%m-%d %H:%M:%S',accepted_at) IS NOT NULL AND strftime('%Y-%m-%d %H:%M:%S',accepted_at)=accepted_at),
  consent_digest TEXT NOT NULL UNIQUE CHECK(length(consent_digest)=64 AND consent_digest NOT GLOB '*[^0-9a-f]*')
)""",
    "valid_versioned_order_tariffs": """
CREATE VIEW IF NOT EXISTS valid_versioned_order_tariffs AS
SELECT s.* FROM payment_order_tariff_snapshots s
JOIN payment_orders o ON o.order_id=s.order_id
JOIN tariff_price_versions v ON v.version=s.version
WHERE """+_VALID_MATCH,
    # Reject OR REPLACE as well as UPDATE/DELETE. SQLite REPLACE's
    # implicit delete may otherwise bypass a delete trigger.
    "tariff_versions_append": """
CREATE TRIGGER IF NOT EXISTS tariff_versions_append BEFORE INSERT ON tariff_price_versions
WHEN NEW.version!=COALESCE((SELECT MAX(version)+1 FROM tariff_price_versions),1)
 OR EXISTS(SELECT 1 FROM tariff_price_versions
           WHERE effective_at>=NEW.effective_at OR published_at>NEW.published_at)
 OR EXISTS(SELECT 1 FROM payment_order_tariff_snapshots WHERE accepted_at>=NEW.effective_at)
BEGIN SELECT RAISE(ABORT,'tariff versions must append prospectively'); END""",
    "tariff_versions_no_update": """
CREATE TRIGGER IF NOT EXISTS tariff_versions_no_update BEFORE UPDATE ON tariff_price_versions
BEGIN SELECT RAISE(ABORT,'immutable tariff version'); END""",
    "tariff_versions_no_delete": """
CREATE TRIGGER IF NOT EXISTS tariff_versions_no_delete BEFORE DELETE ON tariff_price_versions
BEGIN SELECT RAISE(ABORT,'immutable tariff version'); END""",
    "tariff_snapshot_insert": """
CREATE TRIGGER IF NOT EXISTS tariff_snapshot_insert BEFORE INSERT ON payment_order_tariff_snapshots
WHEN EXISTS(SELECT 1 FROM payment_order_tariff_snapshots
            WHERE order_id=NEW.order_id OR consent_digest=NEW.consent_digest)
 OR NOT EXISTS(
   SELECT 1 FROM payment_orders o JOIN tariff_price_versions v ON v.version=NEW.version
   WHERE o.order_id=NEW.order_id AND """+_VALID_MATCH.replace("s.","NEW.")+"""
 )
BEGIN SELECT RAISE(ABORT,'invalid or duplicate tariff snapshot'); END""",
    "tariff_snapshot_no_update": """
CREATE TRIGGER IF NOT EXISTS tariff_snapshot_no_update BEFORE UPDATE ON payment_order_tariff_snapshots
BEGIN SELECT RAISE(ABORT,'immutable tariff snapshot'); END""",
    "tariff_snapshot_no_delete": """
CREATE TRIGGER IF NOT EXISTS tariff_snapshot_no_delete BEFORE DELETE ON payment_order_tariff_snapshots
BEGIN SELECT RAISE(ABORT,'immutable tariff snapshot'); END""",
    "tariff_bound_order_no_reprice": """
CREATE TRIGGER IF NOT EXISTS tariff_bound_order_no_reprice BEFORE UPDATE OF
order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,save_method,method_fingerprint,created_at
ON payment_orders
WHEN EXISTS(SELECT 1 FROM payment_order_tariff_snapshots WHERE order_id=OLD.order_id)
 AND (NEW.order_id IS NOT OLD.order_id OR NEW.firm_id IS NOT OLD.firm_id
      OR NEW.provider IS NOT OLD.provider OR NEW.shop_id IS NOT OLD.shop_id
      OR NEW.amount IS NOT OLD.amount OR NEW.currency IS NOT OLD.currency
      OR NEW.period_days IS NOT OLD.period_days OR NEW.mode IS NOT OLD.mode
      OR NEW.save_method IS NOT OLD.save_method OR NEW.method_fingerprint IS NOT OLD.method_fingerprint
      OR NEW.created_at IS NOT OLD.created_at)
BEGIN SELECT RAISE(ABORT,'immutable versioned order terms'); END""",
    # A legacy code path that uses INSERT OR REPLACE must not erase a bound
    # payment row. Existing Storage uses INSERT OR IGNORE for exact retries;
    # snapshot retries bypass a redundant INSERT in Storage below.
    "tariff_bound_order_no_replace": """
CREATE TRIGGER IF NOT EXISTS tariff_bound_order_no_replace BEFORE INSERT ON payment_orders
WHEN EXISTS(SELECT 1 FROM payment_order_tariff_snapshots WHERE order_id=NEW.order_id)
BEGIN SELECT RAISE(ABORT,'cannot replace versioned order'); END""",
    "tariff_bound_order_no_delete": """
CREATE TRIGGER IF NOT EXISTS tariff_bound_order_no_delete BEFORE DELETE ON payment_orders
WHEN EXISTS(SELECT 1 FROM payment_order_tariff_snapshots WHERE order_id=OLD.order_id)
BEGIN SELECT RAISE(ABORT,'cannot delete versioned order'); END""",
}


def synthetic_versioned_enabled():
    # Prefix is intentionally PAYMENT_: licensing-only VPS preflight refuses it.
    return (os.environ.get("COURTMON_LICENSE_MODE")=="development"
            and os.environ.get("PAYMENT_VERSIONED_TARIFF_SYNTHETIC")=="1")


def _require_synthetic():
    if not synthetic_versioned_enabled():
        raise ValueError("Versioned tariff writer is synthetic-only")


def _normalized_sql(value):
    return " ".join(value.replace("IF NOT EXISTS ","").split()).rstrip(";")


def install_schema(conn):
    """Additive DDL, inside existing Storage startup transaction, no data seed.

    Refuse malformed pre-existing names/schema instead of accepting a
    similarly named but unenforced table/view/trigger. No commit here.
    """
    if not conn.in_transaction:
        raise RuntimeError("Tariff schema requires existing startup transaction")
    for name,sql in _SCHEMA.items():
        conn.execute(sql)
        row=conn.execute("SELECT sql FROM sqlite_master WHERE name=?",(name,)).fetchone()
        if not row or _normalized_sql(row[0])!=_normalized_sql(sql):
            raise RuntimeError("Unexpected tariff schema")


def _minor(value):
    if type(value) is not int or not 1<=value<=_MAX_MINOR:
        raise ValueError("Invalid tariff amount")
    return value


def amount_text(minor):
    minor=_minor(minor)
    return f"{minor//100}.{minor%100:02d}"


def _time(value):
    if not isinstance(value,str):
        raise ValueError("Invalid tariff timestamp")
    parsed=datetime.strptime(value,"%Y-%m-%d %H:%M:%S")
    if parsed.strftime("%Y-%m-%d %H:%M:%S")!=value:
        raise ValueError("Invalid tariff timestamp")
    return value


@dataclass(frozen=True)
class SyntheticTariffSelection:
    version: int
    amount_minor: int
    policy_id: str
    consent_digest: str
    currency: str = "RUB"
    period_days: int = PERIOD_DAYS

    def __post_init__(self):
        _minor(self.amount_minor)
        if (type(self.version) is not int or self.version<=0 or self.currency!="RUB"
                or type(self.period_days) is not int or self.period_days!=PERIOD_DAYS
                or not isinstance(self.policy_id,str) or not _POLICY.fullmatch(self.policy_id)
                or not isinstance(self.consent_digest,str) or not _HASH.fullmatch(self.consent_digest)):
            raise ValueError("Invalid synthetic tariff selection")


def publish_synthetic_version(conn, *, version, amount_minor, policy_id, published_at, effective_at):
    """Explicit test fixture seed only: no owner command, consent or public API."""
    _require_synthetic()
    _minor(amount_minor);_time(published_at);_time(effective_at)
    if (type(version) is not int or version<=0 or not isinstance(policy_id,str)
            or not _POLICY.fullmatch(policy_id) or published_at>effective_at):
        raise ValueError("Invalid synthetic tariff version")
    if conn.in_transaction:
        raise RuntimeError("Tariff fixture publication requires own transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Exact duplicate fixture publication can be retried, never altered.
        existing=conn.execute("SELECT * FROM tariff_price_versions WHERE version=?",(version,)).fetchone()
        values=(version,amount_minor,"RUB",PERIOD_DAYS,policy_id,published_at,effective_at)
        if existing:
            if tuple(existing)!=values:
                raise ValueError("Tariff version already fixed")
        else:
            conn.execute("INSERT INTO tariff_price_versions VALUES(?,?,?,?,?,?,?)",values)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def current_effective_version(conn, now):
    """Server UTC quote catalog, not an entitlement or checkout authorization.

    A persisted effective catalog blocks legacy price creation even if the
    synthetic preview flag is subsequently disabled. No inference from a
    historical signup tariff or a future not-yet-effective version.
    """
    when=_time(now)
    row=conn.execute("SELECT * FROM tariff_price_versions WHERE effective_at<=? ORDER BY version DESC LIMIT 1",(when,)).fetchone()
    if row is None:
        return None
    if (type(row["version"]) is not int or row["version"]<=0
            or row["currency"]!="RUB" or row["period_days"]!=PERIOD_DAYS
            or not isinstance(row["policy_id"],str) or not _POLICY.fullmatch(row["policy_id"])
            or _time(row["published_at"])>_time(row["effective_at"]) or row["effective_at"]>when):
        raise ValueError("Malformed effective tariff")
    _minor(row["amount_minor"])
    return row


def cabinet_tariff_preview(conn, now):
    """Only explicit synthetic mode may project the test catalog's price."""
    row=current_effective_version(conn,now)
    if row is None:
        return None
    if not synthetic_versioned_enabled():
        return {"state":"unavailable","price_rub":None,"period_days":None}
    return {"state":"synthetic-preview","price_rub":amount_text(row["amount_minor"]),
            "period_days":row["period_days"],"version":row["version"],
            "effective_at":row["effective_at"].replace(" ","T")+"Z"}


def snapshot(conn, order_id):
    """Return exact immutable snapshot, None for genuinely unversioned legacy.

    Present-but-invalid never falls back to the legacy fixed amount, even
    if it happens to be 2000.00.
    """
    exists=conn.execute("SELECT 1 FROM payment_order_tariff_snapshots WHERE order_id=?",(order_id,)).fetchone()
    if not exists:return None
    row=conn.execute("SELECT * FROM valid_versioned_order_tariffs WHERE order_id=?",(order_id,)).fetchone()
    if not row:raise ValueError("Invalid versioned order snapshot")
    return row


def verify_existing_selection(conn,order_id,selection):
    """Default legacy callers never create/reuse a versioned order silently."""
    row=snapshot(conn,order_id)
    if row is None:
        if selection is not None:raise ValueError("Legacy order cannot gain a tariff version")
        return
    _require_synthetic()
    if type(selection) is not SyntheticTariffSelection or (
        row["version"],row["amount_minor"],row["policy_id"],row["consent_digest"],row["currency"],row["period_days"]
    )!=(selection.version,selection.amount_minor,selection.policy_id,selection.consent_digest,selection.currency,selection.period_days):
        raise ValueError("Versioned order terms already fixed")


def bind_new_selection(conn,order,selection):
    """Only called inside exact Storage order insertion transaction."""
    _require_synthetic()
    if (not conn.in_transaction or type(selection) is not SyntheticTariffSelection
            or order["amount"]!=amount_text(selection.amount_minor)
            or order["currency"]!=selection.currency or order["period_days"]!=selection.period_days
            or order["mode"]!="manual" or order["save_method"]!=0 or order["method_fingerprint"]!=""):
        raise ValueError("Invalid versioned order terms")
    accepted=_time(order["created_at"])
    current=conn.execute("SELECT * FROM tariff_price_versions WHERE effective_at<=? ORDER BY version DESC LIMIT 1",(accepted,)).fetchone()
    if not current or (current["version"],current["amount_minor"],current["policy_id"],current["currency"],current["period_days"])!=(
        selection.version,selection.amount_minor,selection.policy_id,selection.currency,selection.period_days):
        raise ValueError("Versioned price is no longer current")
    conn.execute("INSERT INTO payment_order_tariff_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (order["order_id"],selection.version,order["firm_id"],order["provider"],order["shop_id"],
                  selection.amount_minor,selection.currency,selection.period_days,selection.policy_id,accepted,selection.consent_digest))
    return snapshot(conn,order["order_id"])
