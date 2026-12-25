"""Differential checks against the c5a7960 history rules and URL admission."""
from itertools import product
import sqlite3

import pytest

from admincenter import shared_link_sync as service
from admincenter.mobile_authority import Unavailable
from shared_link_page_lab import PagedLinks
from test_shared_link_sync import A, B, PHONE, authority, call, lab

GUID = "11111111-2222-3333-aAAA-555555555555"
BASE = "https://www.mos-gorsud.ru"
MOS = BASE + "/mgs/services/cases/appeal-civil/details/" + GUID


def test_stored_route_equivalence():
    examples = [A, B, MOS, MOS + "/", MOS.upper(), MOS + "?private=1",
                MOS.replace(BASE, BASE + ".invalid"), MOS.replace(BASE, BASE + "@example.invalid"),
                MOS.replace("/mgs/", "/rs/" + "a"*81 + "/"), MOS.replace("/mgs/", "/ms/test/"),
                MOS.replace("/mgs/", "/rs/" + "x"*80 + "/")]
    for pos in range(len(MOS) + 1):
        for ch in ("\x00", "\x7f", "\n", "\u2002", "\\", "?", "#", "%", ":", "@", "Ж", "/"):
            examples.append(MOS[:pos] + ch + MOS[pos:])
    assert service._canonical_moscow(MOS)
    for url in examples:
        try:
            expected = service._link(42, url)
        except ValueError:
            with pytest.raises(ValueError):
                service._link(42, url, stored=True)
        else:
            assert service._link(42, url, stored=True) == expected


def test_history_equivalence_all_short_interleavings():
    # Deliberately omit the unique index here so even duplicate live rows
    # reach the scanner. All operations below use the same SQLite transaction.
    db = sqlite3.connect(":memory:")
    try:
        db.execute(service._SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        actions = [(service._link(1, url), removed, address)
                   for url in (A, MOS) for removed, address in ((0, None), (1, None), (0, url))]
        for length in range(6):
            for ops in product(actions, repeat=length):
                db.execute("DELETE FROM shared_link_changes")
                db.executemany("INSERT INTO shared_link_changes VALUES(1,?,?,?,?)",
                               ((i, *op) for i, op in enumerate(ops, 1)))
                invalid = db.execute("""
                    SELECT 1 FROM (
                        SELECT removed,url,lag(removed,1,1) OVER seq AS prev,
                               lead(revision) OVER seq AS following
                        FROM shared_link_changes WHERE owner=1
                        WINDOW seq AS (PARTITION BY link_id ORDER BY revision)
                    ) WHERE prev=removed OR (url IS NOT NULL)!=(removed=0 AND following IS NULL)
                    LIMIT 1
                """).fetchone()
                if invalid:
                    with pytest.raises(Unavailable):
                        service._history(db, 1, reading=False)
                else:
                    visited = []
                    head, urls = service._history(db, 1, reading=True,
                                                 visit=lambda *row: visited.append(row))
                    expected = [(i, k, u) for i, (k, _, u) in enumerate(ops, 1) if u]
                    assert (head, visited, urls) == (length, expected, sorted(r[2] for r in expected))
    finally:
        db.close()


def test_no_stale_success_after_external_damage(lab, monkeypatch):
    import shared_link_page_lab
    monkeypatch.setattr(shared_link_page_lab, "PAGE_ITEMS", 1)
    call(lab.pc, "add", 0, MOS)
    call(lab.pc, "add", 1, A)
    channel = PagedLinks(lab.mobile, enabled=True).channel(lab.raw, PHONE)
    first = call(channel, "page/1", None)
    assert first["links"] == [MOS]
    db = sqlite3.connect(lab.accounts.st.path)
    try:
        db.execute("UPDATE shared_link_changes SET link_id=zeroblob(32) WHERE revision=1")
        db.commit()
    finally:
        db.close()
    with pytest.raises(Unavailable):
        call(channel, "page/1", first["next"])
    with pytest.raises(Unavailable):
        call(lab.pc, "add", 2, B)


def test_scan_requires_snapshot(lab):
    with pytest.raises(Unavailable):
        service._history(lab.accounts.db, 1, reading=False)
