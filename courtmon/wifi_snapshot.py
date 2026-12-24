"""Постоянный локальный снимок v2 для прямого Wi-Fi-канала.

Wi-Fi отдаёт ровно те байты ``mobile.pack``, которые были сохранены на ПК. Во
время GET никакой внешний канал не вызывается. Номер ``snapshot_seq`` общий с
relay для одного ``node``: переключение канала не может вернуть телефон к более
старому снимку. Таблицы создаются только после явного включения Wi-Fi.
"""
import hashlib
from dataclasses import dataclass

CHANNEL = "wifi-journal-v2"
COMMANDS_CHANNEL = "wifi-commands-v2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS wifi_snapshots (
    node TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    payload BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    digest TEXT NOT NULL,
    generated TEXT NOT NULL,
    generated_utc INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class LocalSnapshot:
    node: str
    sequence: int
    payload: bytes
    sha256: str
    digest: str
    generated: str
    generated_utc: int


def enabled(db):
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        return False
    return ((db.get_setting("sync_channel", "") or "").strip().lower() in ("auto", "wifi")
            and (db.get_setting("wifi_enabled", "0") or "0") == "1")


def install(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def _row(row):
    if row is None:
        return None
    return LocalSnapshot(row["node"], int(row["seq"]), bytes(row["payload"]), row["sha256"],
                         row["digest"], row["generated"], int(row["generated_utc"]))


def latest(db, after=0):
    """Последний сохранённый объект без его перестройки и без сетевых side effects."""
    if isinstance(after, bool) or not isinstance(after, int) or after < 0:
        raise ValueError("after должен быть неотрицательным целым")
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        return None
    exists = db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wifi_snapshots'").fetchone()
    if exists is None:
        return None
    row = db.conn.execute("SELECT * FROM wifi_snapshots WHERE node=(SELECT value FROM settings WHERE key='sync_node')").fetchone()
    result = _row(row)
    if result is None or result.sequence <= after:
        return None
    return result


def publish(db, key=None, force=False):
    """Построить и атомарно сохранить новый локальный снимок, если digest изменился."""
    if not enabled(db):
        return None
    import time
    from . import mobile, relay_channel, sync
    key = key or sync.key_of(db)
    node = sync.node_id(db)
    install(db.conn)
    snap = mobile.build(db)
    snap["relay_peers"] = mobile._relay_peers(db)
    digest = mobile._snapshot_digest(snap)
    previous = db.conn.execute("SELECT * FROM wifi_snapshots WHERE node=?", (node,)).fetchone()
    if not force and previous is not None and previous["digest"] == digest:
        return None
    snap["v"] = 2
    snap["snapshot_seq"] = relay_channel.next_snapshot_seq(db, node)
    snap["generated_utc"] = int(time.time() * 1000)
    payload = mobile.pack(key, snap)
    sha256 = hashlib.sha256(payload).hexdigest()
    conn = db.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO wifi_snapshots(node,seq,payload,sha256,digest,generated,generated_utc) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(node) DO UPDATE SET seq=excluded.seq,"
            "payload=excluded.payload,sha256=excluded.sha256,digest=excluded.digest,"
            "generated=excluded.generated,generated_utc=excluded.generated_utc",
            (node, snap["snapshot_seq"], payload, sha256, digest, snap["generated"], snap["generated_utc"]))
        conn.execute(
            "INSERT INTO settings(key,value) VALUES ('mobile_wifi_last',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (snap["generated"],))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return LocalSnapshot(node, snap["snapshot_seq"], payload, sha256, digest,
                         snap["generated"], snap["generated_utc"])
