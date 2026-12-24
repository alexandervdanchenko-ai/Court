"""Read-only synthetic projection; no production DB, transport or private fields."""
from types import SimpleNamespace
import sqlite3

import pytest

from courtmon.shared_link_projection import project_selected_links, ProjectionUnavailable
from test_shared_link_view import MOS, KAD, VS, SUDRF, CLASSIC, MODERN


@pytest.fixture
def local():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    # Deliberately include protected columns; the projection must never read
    # or return them. Narrow schema matches the existing cases/courts fields.
    conn.executescript("""
        CREATE TABLE courts(id INTEGER PRIMARY KEY,platform TEXT,url TEXT,name TEXT);
        CREATE TABLE cases(id INTEGER PRIMARY KEY,court_id INTEGER,url TEXT,monitored INTEGER,
                           number TEXT,client TEXT,parties TEXT,notes TEXT);
    """)
    conn.executemany("INSERT INTO courts VALUES (?,?,?,?)", [
        (1,"mos-gorsud","https://www.mos-gorsud.ru/mgs","PRIVATE_COURT_NAME"),
        (2,"kad","","PRIVATE_KAD_NAME"),
        (3,"sudrf","https://www.fixture.mo.sudrf.ru","PRIVATE_SUDRF_NAME"),
        (4,"vsrf","https://www.vsrf.ru","PRIVATE_VS_NAME"),
        (5,"mos-gorsud","https://www.mos-gorsud.ru/rs/other","PRIVATE_OTHER_NAME"),
    ])
    values = [
        (1,1,MOS+"?participant=PRIVATE_QUERY",1),
        (2,2,KAD,1),
        (3,3,SUDRF+CLASSIC,1),
        (4,4,VS,1),
        (5,1,MOS,0),
        (6,1,"https://unknown.invalid/private",1),
        (7,5,MOS,1),
        (8,3,SUDRF.replace("fixture--mo","other--mo")+CLASSIC,1),
        (9,2,VS,1),
        (10,None,KAD,1),
        (11,1,MOS,1),
        (12,3,SUDRF+MODERN,1),
    ]
    conn.executemany("INSERT INTO cases VALUES (?,?,?,?,?,?,?,?)", [
        (*v,"PRIVATE_NUMBER","PRIVATE_CLIENT","PRIVATE_PARTIES","PRIVATE_NOTES") for v in values
    ])
    conn.commit()
    conn.execute("PRAGMA query_only=ON")
    traces = []
    conn.set_trace_callback(traces.append)
    try:
        yield SimpleNamespace(conn=conn), traces
    finally:
        conn.close()


def test_explicit_selected_projection_reads_only_link_and_source(local):
    db, trace = local
    before = db.conn.total_changes
    links = project_selected_links(db,[1,2,3,4,11,12],consent=True)
    assert len(links) == 5 and MOS in links and KAD in links and VS in links
    assert all(type(link) is str and "PRIVATE" not in link for link in links)
    assert sum(link.startswith("https://fixture--mo.sudrf.ru") for link in links) == 2
    assert len(trace) == 1
    query = trace[0].lower()
    assert query.lstrip().startswith("select c.id,c.url,c.monitored,t.platform,t.url")
    assert "json_each" in query
    assert all(secret not in query for secret in ("parties", "notes", "client", "number", "name"))
    assert db.conn.total_changes == before and not db.conn.in_transaction


def test_wrong_missing_uncontrolled_or_ambiguous_never_partial(local):
    db, trace = local
    before = db.conn.total_changes
    for bad in (5,6,7,8,9,10,999):
        with pytest.raises(ProjectionUnavailable, match="^Selected controlled links"):
            project_selected_links(db,[1,bad],consent=True)
    assert db.conn.total_changes == before and not db.conn.in_transaction
    # Unknown, mismatched and uncontrolled records still exist locally.
    assert db.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 12


def test_no_query_until_literal_consent_and_explicit_valid_selection(local):
    db, trace = local
    for ids, consent in (([1],False),([1],1),([],True),([1,1],True),
                         ([True],True),([0],True),(["1"],True),([2**63],True)):
        with pytest.raises(ProjectionUnavailable):
            project_selected_links(db,ids,consent=consent)
    assert trace == []
    db.conn.execute("BEGIN")
    trace.clear()
    with pytest.raises(ProjectionUnavailable):
        project_selected_links(db,[1],consent=True)
    assert trace == [] and db.conn.in_transaction
    db.conn.rollback()


def test_large_selection_single_query_no_case_count_cap(local):
    db, trace = local
    db.conn.execute("PRAGMA query_only=OFF")
    db.conn.executemany("INSERT INTO cases VALUES (?,?,?,?,?,?,?,?)", [
        (100+i,4,f"https://www.vsrf.ru/lk/practice/claims/{1000+i}",1,
         "PRIVATE_NUMBER","PRIVATE_CLIENT","PRIVATE_PARTIES","PRIVATE_NOTES")
        for i in range(1201)
    ])
    db.conn.commit()
    db.conn.execute("PRAGMA query_only=ON")
    trace.clear()
    result = project_selected_links(db,list(range(100,1301)),consent=True)
    assert len(result) == 1201 and len(trace) == 1
    assert all(link.startswith("https://www.vsrf.ru/lk/practice/claims/") for link in result)
