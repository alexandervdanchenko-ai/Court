"""W2-E: порционное применение журналов синхронизации, атомарность порции, отложенные записи без удаления по сроку,
совместимость с прежней версией (старые и новые компьютеры читают журналы друг друга)."""
import gc
import json
import time
import tracemalloc
import uuid

import pytest

from courtmon import sync as SY
from courtmon.db import Database

KEY = bytes(range(32))

# Прежняя версия чтения и применения журналов (courtmon/sync.py до W2-E, коммит 9ee2e21) - эталон для сравнения
# итогового состояния и пиковой памяти, а также для проверки отката на прежнюю версию.
OLD_IMPORT_SRC = r'''
def _read_new(path, offset):
    with path.open("rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    return data[:end].decode("ascii", "ignore").splitlines(), offset + end + 1


def import_peers(db, key, rootp=None):
    conn = db.conn
    rootp = rootp or root(db)
    me = node_id(db)
    jdir = rootp / "journal"
    if not jdir.exists():
        return {"applied": 0, "tables": {}}
    batch, offsets = [], {}
    for f in sorted(jdir.glob("*.jsonl")):
        peer = f.stem
        if peer == me:
            continue
        row = conn.execute("SELECT offset FROM sync_peers WHERE node = ?", (peer,)).fetchone()
        off = row[0] if row else 0
        try:
            if f.stat().st_size < off:
                off = 0
            lines, new_off = _read_new(f, off)
        except OSError:
            continue
        good = 0
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                batch.append(unseal(key, line.strip()))
            except Exception:
                break
            good = i + 1
        if good == len(lines):
            offsets[peer] = new_off
        else:
            offsets[peer] = off + sum(len(x) + 1 for x in lines[:good])
    batch.sort(key=lambda e: (int(e.get("ts", 0)), e.get("n", "")))
    stats = {}
    applied = 0
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        _set_flag(conn, "applying", 1)
        pend = [json.loads(r[0]) for r in conn.execute("SELECT entry FROM sync_pending WHERE added >= ? ORDER BY id",
                                                         (time.time() - PENDING_DAYS * 86400,))]
        conn.execute("DELETE FROM sync_pending")
        for t in TABLES:
            if _cols(conn, t):
                for (rid,) in conn.execute(f"SELECT rowid FROM {t} WHERE gid IS NULL"
                                           + (f" AND key IN ({', '.join('?' * len(SHARED_SETTINGS))})" if t == "settings" else ""),
                                           SHARED_SETTINGS if t == "settings" else ()).fetchall():
                    ensure_gid(conn, t, rid)
        for rnd in range(3):
            todo, pend_next = (batch + pend) if rnd == 0 else pend, []
            for e in todo:
                try:
                    if apply_entry(conn, e):
                        applied += 1
                        stats[e["t"]] = stats.get(e["t"], 0) + 1
                except Unresolved:
                    pend_next.append(e)
            pend = pend_next
            if not pend:
                break
        conn.executemany("INSERT INTO sync_pending(entry, added) VALUES (?, ?)",
                         [(json.dumps(e, ensure_ascii=False), time.time()) for e in pend])
        for peer, off in offsets.items():
            conn.execute("INSERT INTO sync_peers(node, offset, seen) VALUES (?, ?, datetime('now','localtime')) "
                         "ON CONFLICT(node) DO UPDATE SET offset = excluded.offset, seen = excluded.seen", (peer, off))
        _set_flag(conn, "applying", None)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"applied": applied, "tables": stats, "pending": len(pend)}
'''


def old_import_peers(db, key, rootp):
    ns = dict(vars(SY))
    ns.update(json=json, time=time, PENDING_DAYS=7)
    exec(OLD_IMPORT_SRC, ns)
    return ns["import_peers"](db, key, rootp)


# ---------------------------------------------------------------- вспомогательное
def _db(tmp_path, name):
    d = Database(tmp_path / f"{name}.db")
    d.set_setting("sync_node", name)
    return d


def _write(shared, node, entries, key=KEY):
    j = shared / "journal"
    j.mkdir(parents=True, exist_ok=True)
    with (j / f"{node}.jsonl").open("a", encoding="ascii", newline="\n") as f:
        for e in entries:
            f.write(SY.seal(key, e) + "\n")


def _g(*parts):
    return str(uuid.uuid5(SY.NS, "|".join(map(str, parts))))


def _scenario(n=300):
    """Журналы двух компьютеров со связанными записями: обращения ГАС (a), журнал обращений (b) - часть записей
    журнала старше своего обращения (откладываются до его прихода), правки, удаления, группы дел."""
    a, b = [], []
    base = 1_700_000_000_000
    for i in range(n):
        a.append({"t": "gas_appeals", "g": _g("ga", i), "ts": base + i * 10, "n": "a",
                  "v": {"number": f"N-{i}", "status": "подано", "court": f"Суд {i % 7}"}})
    for i in range(0, n, 3):
        a.append({"t": "gas_appeals", "g": _g("ga", i), "ts": base + n * 10 + i, "n": "a", "v": {"status": "рассмотрено"}})
    for i in range(0, n, 11):
        a.append({"t": "gas_appeals", "g": _g("ga", i), "ts": base + n * 20 + i, "n": "a", "d": 1})
    for i in range(n):
        if i % 11 == 0:
            continue                              # у удаляемых обращений нет журнала (иначе итог зависит от того,
            # успел ли компьютер применить запись журнала до удаления обращения - и в прежней версии тоже)
        # запись журнала обращения i: время раньше самого обращения - сначала откладывается
        b.append({"t": "gas_log", "g": _g("gl", i), "ts": base + i * 10 - 5 - (n * 10 if i % 4 == 0 else 0), "n": "b",
                  "v": {"appeal_id": _g("ga", i), "detected_at": f"2026-12-0{1 + i % 5}", "text": f"Событие {i}"}})
    for i in range(n // 3):
        b.append({"t": "case_groups", "g": _g("cg", i), "ts": base + i * 7 + 3, "n": "b", "v": {"name": f"Группа {i}"}})
        b.append({"t": "gas_appeals", "g": _g("ga", i), "ts": base + i * 10 + 1, "n": "b", "v": {"court": f"Иной суд {i}"}})
    b.sort(key=lambda e: e["ts"])                 # журнал компьютера упорядочен его часами
    return a, b


def _dump(db):
    c = db.conn
    gas = {r["gid"]: (r["number"], r["status"], r["court"]) for r in c.execute("SELECT * FROM gas_appeals WHERE gid IS NOT NULL")}
    log = sorted((r["gid"], r["detected_at"], r["text"], r["ag"]) for r in c.execute(
        "SELECT l.gid, l.detected_at, l.text, a.gid AS ag FROM gas_log l LEFT JOIN gas_appeals a ON a.id = l.appeal_id"))
    groups = sorted((r["gid"], r["name"]) for r in c.execute("SELECT gid, name FROM case_groups WHERE gid IS NOT NULL"))
    meta = sorted(tuple(r) for r in c.execute("SELECT tbl, gid, col, ts, node FROM sync_meta"))
    pend = sorted(r[0] for r in c.execute("SELECT entry FROM sync_pending"))
    peers = sorted((r[0], r[1]) for r in c.execute("SELECT node, offset FROM sync_peers"))
    conflicts = sorted(tuple(r) for r in c.execute("SELECT tbl, gid, col, lost, won, node FROM sync_conflicts"))
    return {"gas": gas, "log": log, "groups": groups, "meta": meta, "pending": pend, "peers": peers,
            "conflicts": conflicts}


def _sizes(shared):
    return sorted((f.stem, f.stat().st_size) for f in (shared / "journal").glob("*.jsonl"))


@pytest.fixture
def small_chunks(monkeypatch):
    monkeypatch.setattr(SY, "CHUNK_LINES", 37)


# ---------------------------------------------------------------- итог как у прежней версии
def test_same_result_as_old_version(tmp_path, small_chunks):
    shared = tmp_path / "shared"
    a, b = _scenario()
    _write(shared, "a", a)
    _write(shared, "b", b)
    new, old = _db(tmp_path, "new"), _db(tmp_path, "old")
    r = SY.import_peers(new, KEY, shared)
    old_import_peers(old, KEY, shared)
    dn, do = _dump(new), _dump(old)
    assert dn == do
    assert dn["pending"] == [] and r["pending"] == 0 and r["pending_old"] == 0
    assert dn["peers"] == _sizes(shared)
    assert len(dn["log"]) == 300 - 28 and all(x[3] for x in dn["log"])
    # повторный запуск ничего не меняет
    r2 = SY.import_peers(new, KEY, shared)
    assert r2["applied"] == 0 and _dump(new) == dn


# ---------------------------------------------------------------- сбой между порциями
@pytest.mark.parametrize("fail_at", [1, 36, 37, 38, 200, 650, 900])
def test_crash_mid_import_then_rerun(tmp_path, monkeypatch, small_chunks, fail_at):
    shared = tmp_path / "shared"
    a, b = _scenario()
    _write(shared, "a", a)
    _write(shared, "b", b)
    ref = _db(tmp_path, "ref")
    SY.import_peers(ref, KEY, shared)
    expected = _dump(ref)

    db = _db(tmp_path, "crash")
    real = SY.apply_entry
    calls = [0]

    def flaky(conn, e):
        calls[0] += 1
        if calls[0] == fail_at:
            raise RuntimeError("сбой посередине")
        return real(conn, e)

    monkeypatch.setattr(SY, "apply_entry", flaky)
    with pytest.raises(RuntimeError):
        SY.import_peers(db, KEY, shared)
    assert SY._flag(db.conn, "applying") is None          # флаг применения откатился вместе с порцией
    # зафиксированные смещения не дальше файла и не посередине строки
    for node, off in db.conn.execute("SELECT node, offset FROM sync_peers"):
        data = (shared / "journal" / f"{node}.jsonl").read_bytes()
        assert off <= len(data) and (off == 0 or data[off - 1:off] == b"\n")
    monkeypatch.setattr(SY, "apply_entry", real)
    SY.import_peers(db, KEY, shared)
    assert _dump(db) == expected


def test_crash_on_offsets_write_keeps_portion_uncommitted(tmp_path, monkeypatch, small_chunks):
    """Сбой после применения записей порции, но до записи смещения: ни записи, ни смещение не сохраняются."""
    shared = tmp_path / "shared"
    a, _ = _scenario(60)
    _write(shared, "a", a)
    db = _db(tmp_path, "x")
    real = SY._set_flag
    n = [0]

    def flaky(conn, k, v):
        if k == "applying" and v is None:
            n[0] += 1
            if n[0] == 3:                                   # подготовка, 1-я порция, на 2-й порции - сбой
                raise OSError("диск")
        return real(conn, k, v)

    monkeypatch.setattr(SY, "_set_flag", flaky)
    with pytest.raises(OSError):
        SY.import_peers(db, KEY, shared)
    assert db.conn.execute("SELECT COUNT(*) FROM gas_appeals WHERE gid IS NOT NULL").fetchone()[0] == 37
    off = db.conn.execute("SELECT offset FROM sync_peers WHERE node = 'a'").fetchone()[0]
    data = (shared / "journal" / "a.jsonl").read_bytes()
    assert data[:off].count(b"\n") == 37
    monkeypatch.setattr(SY, "_set_flag", real)
    SY.import_peers(db, KEY, shared)
    ref = _db(tmp_path, "ref")
    SY.import_peers(ref, KEY, shared)
    assert _dump(db) == _dump(ref)


# ---------------------------------------------------------------- дописываемая неполная строка
def test_partial_last_line_not_consumed(tmp_path, small_chunks):
    shared = tmp_path / "shared"
    a, _ = _scenario(50)
    lines = [SY.seal(KEY, e) + "\n" for e in a]
    j = shared / "journal"
    j.mkdir(parents=True)
    f = j / "a.jsonl"
    head = "".join(lines[:40])
    half = lines[40][: len(lines[40]) // 2]
    f.write_text(head + half, encoding="ascii", newline="\n")
    db = _db(tmp_path, "x")
    SY.import_peers(db, KEY, shared)
    off = db.conn.execute("SELECT offset FROM sync_peers WHERE node = 'a'").fetchone()[0]
    assert off == len(head.encode())
    assert db.conn.execute("SELECT COUNT(*) FROM gas_appeals").fetchone()[0] == 40
    # строка без перевода строки, но целиком (дописано без \n) - тоже не считается прочитанной
    f.write_text(head + lines[40][:-1], encoding="ascii", newline="\n")
    SY.import_peers(db, KEY, shared)
    assert db.conn.execute("SELECT offset FROM sync_peers WHERE node = 'a'").fetchone()[0] == len(head.encode())
    f.write_text("".join(lines), encoding="ascii", newline="\n")
    SY.import_peers(db, KEY, shared)
    ref = _db(tmp_path, "ref")
    SY.import_peers(ref, KEY, shared)
    assert _dump(db) == _dump(ref)
    assert db.conn.execute("SELECT offset FROM sync_peers WHERE node = 'a'").fetchone()[0] == f.stat().st_size


def test_undecryptable_line_stops_reading(tmp_path, small_chunks):
    shared = tmp_path / "shared"
    a, _ = _scenario(50)
    good = [SY.seal(KEY, e) + "\n" for e in a]
    j = shared / "journal"
    j.mkdir(parents=True)
    f = j / "a.jsonl"
    f.write_text("".join(good[:45]) + "\0" * 40 + "\n" + "".join(good[45:]), encoding="ascii", newline="\n")
    db = _db(tmp_path, "x")
    SY.import_peers(db, KEY, shared)
    assert db.conn.execute("SELECT offset FROM sync_peers WHERE node = 'a'").fetchone()[0] == len("".join(good[:45]))
    assert db.conn.execute("SELECT COUNT(*) FROM gas_appeals").fetchone()[0] == 45


def test_long_line_across_read_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(SY, "READ_BLOCK", 64)
    shared = tmp_path / "shared"
    big = [{"t": "gas_appeals", "g": _g("big", i), "ts": 10 + i, "n": "a",
            "v": {"number": f"B-{i}", "history": "Ж" * (500 * (i + 1))}} for i in range(5)]
    _write(shared, "a", big)
    db = _db(tmp_path, "x")
    SY.import_peers(db, KEY, shared)
    rows = db.conn.execute("SELECT number, length(history) FROM gas_appeals ORDER BY number").fetchall()
    assert [tuple(r) for r in rows] == [(f"B-{i}", 500 * (i + 1)) for i in range(5)]


# ---------------------------------------------------------------- отложенные записи не удаляются по сроку
def _orphan(i, ts=1):
    return {"t": "gas_log", "g": _g("orph", i), "ts": ts, "n": "a",
            "v": {"appeal_id": _g("missing", i), "detected_at": "2026-01-01", "text": f"Сирота {i}"}}


def test_old_pending_not_deleted_and_warned(tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    (shared / "journal").mkdir(parents=True)
    db = _db(tmp_path, "x")
    month = time.time() - 30 * 86400
    db.conn.executemany("INSERT INTO sync_pending(entry, added, first) VALUES (?, ?, ?)",
                        [(json.dumps(_orphan(i), ensure_ascii=False), month, month) for i in range(3)])
    db.conn.commit()
    logged = []
    from courtmon import bot
    monkeypatch.setattr(bot, "log", lambda text: logged.append(text))
    r = SY.import_peers(db, KEY, shared)
    assert r["pending"] == 3 and r["pending_old"] == 3
    assert db.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0] == 3
    assert len(logged) == 1 and "3 записей" in logged[0] and "дольше 7 дней" in logged[0]
    assert SY.status(db)["pending_old"] == 3
    SY.import_peers(db, KEY, shared)                    # предупреждение - не чаще раза в сутки
    assert len(logged) == 1
    # время первого откладывания сохраняется, время попытки обновляется (как в прежних версиях)
    first, added = db.conn.execute("SELECT MIN(first), MIN(added) FROM sync_pending").fetchone()
    assert abs(first - month) < 1 and added > time.time() - 60
    # пришли связанные записи - отложенные применяются и удаляются
    _write(shared, "a", [{"t": "gas_appeals", "g": _g("missing", i), "ts": 5, "n": "a", "v": {"number": f"M-{i}"}}
                         for i in range(3)])
    r = SY.import_peers(db, KEY, shared)
    assert r["pending"] == 0 and r["pending_old"] == 0
    assert db.conn.execute("SELECT COUNT(*) FROM gas_log WHERE appeal_id IS NOT NULL").fetchone()[0] == 3


def test_old_schema_pending_migrated_and_kept(tmp_path, monkeypatch):
    """База прежней версии: sync_pending без столбца first, запись отложена месяц назад (компьютер был выключен)."""
    shared = tmp_path / "shared"
    (shared / "journal").mkdir(parents=True)
    db = _db(tmp_path, "x")
    db.conn.executescript("DROP TABLE sync_pending; CREATE TABLE sync_pending (id INTEGER PRIMARY KEY, entry TEXT, added REAL);")
    month = time.time() - 30 * 86400
    db.conn.execute("INSERT INTO sync_pending(entry, added) VALUES (?, ?)", (json.dumps(_orphan(0)), month))
    db.conn.commit()
    from courtmon import bot
    monkeypatch.setattr(bot, "log", lambda text: None)
    r = SY.import_peers(db, KEY, shared)
    assert r["pending"] == 1 and r["pending_old"] == 1
    assert abs(db.conn.execute("SELECT first FROM sync_pending").fetchone()[0] - month) < 1
    # откат на прежнюю версию: её код удаляет записи с added старше 7 дней; added обновлён - запись сохраняется
    old_import_peers(db, KEY, shared)
    assert db.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0] == 1
    # запись, добавленная прежней версией (first пуст), считается по added
    r = SY.import_peers(db, KEY, shared)
    assert r["pending"] == 1


# ---------------------------------------------------------------- совместимость форматов старой и новой версий
def test_old_and_new_nodes_read_each_other(tmp_path, monkeypatch):
    """Журналы пишет export (формат не менялся); их читают прежняя и новая версии; переход компьютера с прежней
    версии на новую посередине журнала - без повторов и пропусков."""
    shared = tmp_path / "OneDrive" / "Общая"
    cases = tmp_path / "Дела"
    cases.mkdir()
    monkeypatch.setattr(SY, "_cases_root", lambda: cases)
    monkeypatch.setattr(SY, "CHUNK_LINES", 50)
    w = _db(tmp_path, "writer")
    SY.enable(w, shared, "общая фраза 123")
    key = SY.key_of(w)
    for i in range(40):
        w.conn.execute("INSERT INTO gas_appeals(number, status) VALUES (?, 'подано')", (f"W-{i}",))
    w.conn.commit()
    SY.export(w, key, SY.root(w))
    rootp = SY.root(w)

    old, new, mixed = (_db(tmp_path, n) for n in ("old", "new", "mixed"))
    for d in (old, new, mixed):
        d.set_setting("sync_dir", str(shared))
    old_import_peers(old, key, rootp)
    SY.import_peers(new, key, rootp)
    old_import_peers(mixed, key, rootp)               # компьютер ещё на прежней версии
    for i in range(40):
        w.conn.execute("UPDATE gas_appeals SET status = 'рассмотрено' WHERE number = ?", (f"W-{i}",))
        w.conn.execute("INSERT INTO gas_log(appeal_id, detected_at, text) SELECT id, '2026-12-05', ? FROM gas_appeals "
                       "WHERE number = ?", (f"Л-{i}", f"W-{i}"))
    w.conn.commit()
    SY.export(w, key, rootp)
    old_import_peers(old, key, rootp)
    SY.import_peers(new, key, rootp)
    SY.import_peers(mixed, key, rootp)                # обновлён до новой версии
    do, dn, dm = _dump(old), _dump(new), _dump(mixed)
    assert do == dn == dm
    assert len(dn["log"]) == 40 and {v[1] for v in dn["gas"].values()} == {"рассмотрено"}
    # новая версия пишет журнал - прежняя его читает (и наоборот): изменения нового компьютера доходят до писателя
    new.conn.execute("INSERT INTO sync_flags(k, v) VALUES ('on', 1)")
    new.conn.execute("UPDATE gas_appeals SET court = 'Мосгорсуд' WHERE number = 'W-1'")
    new.conn.commit()
    SY.export(new, key, rootp)
    old_import_peers(w, key, rootp)
    assert w.conn.execute("SELECT court FROM gas_appeals WHERE number = 'W-1'").fetchone()[0] == "Мосгорсуд"


# ---------------------------------------------------------------- память: журнал на 100 000 записей
def _peak(fn):
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _big_entry(i, base=1_700_000_000_000):
    """Каждая пятая запись - обращение ГАС (применяется), остальные - записи таблицы более новой версии программы
    (читаются и расшифровываются, но пропускаются - как и прежней версией); размер строк одинаков. Так проверка
    памяти на 100 000 записях укладывается в разумное время под tracemalloc."""
    v = {"number": f"Б-{i}", "status": "подано", "court": "Суд " + "х" * 120, "history": "событие " * 20}
    return {"t": "gas_appeals" if i % 5 == 0 else "future_table", "g": _g("big", i), "ts": base + i, "n": "a", "v": v}


def test_big_journal_peak_memory(tmp_path):
    n = 100_000
    shared = tmp_path / "shared"
    _write(shared, "a", (_big_entry(i) for i in range(n)))
    old, new = _db(tmp_path, "old"), _db(tmp_path, "new")
    p_old = _peak(lambda: old_import_peers(old, KEY, shared))
    p_new = _peak(lambda: SY.import_peers(new, KEY, shared))
    print(f"\nпик памяти Python (tracemalloc), журнал {n} записей: прежняя версия {p_old / 2**20:.1f} МБ, "
          f"новая {p_new / 2**20:.1f} МБ")
    assert new.conn.execute("SELECT COUNT(*) FROM gas_appeals").fetchone()[0] == n // 5
    assert _dump(new) == _dump(old)
    assert p_new < 32 * 2**20
    assert p_new * 5 < p_old


# ---------------------------------------------------------------- рецензия волн 1-2: F1, F2, F3
def test_chunk_size_per_review():
    """F1: порция 10000 строк / 16 МБ (замер рецензии: время на уровне прежнего кода)."""
    assert SY.CHUNK_LINES == 10000 and SY.CHUNK_BYTES == 16 << 20


def test_unordered_journal_portion_sorted_like_old(tmp_path):
    """F3: журнал не упорядочен по времени (телефон после перевода часов, восстановление из копии) - в пределах
    порции порядок применения прежний (сортировка по времени и узлу), итог и конфликты как у прежней версии."""
    shared = tmp_path / "shared"
    a, b = _scenario(120)
    b = list(reversed(b))                            # часы «назад»: журнал b идёт от поздних записей к ранним
    a = a[::2] + a[1::2]
    _write(shared, "a", a)
    _write(shared, "b", b)
    new, old = _db(tmp_path, "new"), _db(tmp_path, "old")
    SY.import_peers(new, KEY, shared)
    old_import_peers(old, KEY, shared)
    assert _dump(new) == _dump(old)


def test_pending_notice_for_summary(tmp_path, monkeypatch):
    """F2: текст предупреждения отдаётся сводке и окну через status() и результат import_peers/run_once."""
    shared = tmp_path / "shared"
    (shared / "journal").mkdir(parents=True)
    db = _db(tmp_path, "x")
    assert SY.pending_notice(db.conn) == "" and SY.status(db)["pending_notice"] == ""
    month = time.time() - 30 * 86400
    db.conn.executemany("INSERT INTO sync_pending(entry, added, first) VALUES (?, ?, ?)",
                        [(json.dumps(_orphan(i), ensure_ascii=False), month, month) for i in range(2)])
    db.conn.execute("INSERT INTO sync_pending(entry, added, first) VALUES (?, ?, ?)",
                    (json.dumps(_orphan(9), ensure_ascii=False), time.time(), time.time()))   # свежая - не в счёт
    db.conn.commit()
    from courtmon import bot
    monkeypatch.setattr(bot, "log", lambda text: None)
    r = SY.import_peers(db, KEY, shared)
    text = r["pending_notice"]
    assert "2 записей" in text and "дольше 7 дней" in text and "30 дн." in text
    assert SY.status(db)["pending_notice"] == text
    r2 = SY.import_peers(db, KEY, shared)            # журнал - раз в сутки, сводке - всегда, пока записи ждут
    assert r2["pending_notice"] == text
