"""Offline Linux benchmark. Run with repository root and server on PYTHONPATH."""
from contextlib import contextmanager
import cProfile
import json
from pathlib import Path
import pstats
import resource
import sqlite3
from statistics import median
import sys
import tempfile
from time import perf_counter

from admincenter import shared_link_sync as service
from admincenter.accounts import Accounts
from admincenter.mobile_authority import MobileAuthority
from admincenter.storage import Storage
from shared_link_http_lab import LinkHTTP
import shared_link_page_lab as pages
from test_shared_link_http import Peer
from test_shared_link_sync import NOW, PHONE, register, pair


def rss():
    return int(Path("/proc/self/status").read_text().split("VmRSS:")[1].split()[0])


def run(store):
    auth = MobileAuthority(Accounts(store, clock=lambda: NOW), enabled=True)
    raw, _ = pair(auth, register(auth.accounts), PHONE)
    owner = auth.authorize(raw, PHONE).account_id
    lab = LinkHTTP(pages.PagedLinks(auth, enabled=True), auth.accounts.now, enabled=True)
    phone = Peer(lab, raw, PHONE)
    db = auth.db
    n = 16579

    def row(i):
        url = ("https://www.mos-gorsud.ru/rs/" + "a"*80 + "/services/cases/" + "b"*80
               + f"/details/11111111-2222-3333-4444-{i:012x}")
        return owner, i, service._link(owner, url), 0, url

    db.executemany("INSERT INTO shared_link_changes VALUES(?,?,?,?,?)", map(row, range(1, n+1)))
    db.commit()
    print("SQLite", sqlite3.sqlite_version, "pages", db.execute("PRAGMA page_count").fetchone()[0])
    for sql in service._history.__code__.co_consts:
        if isinstance(sql, str) and "SELECT " in sql:
            print([r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, (owner,))])
    original, history = auth._transaction, pages._history
    waits, locks, scans, latencies = [], [], [], []
    began = None

    def trace(statement):
        nonlocal began
        if statement == "BEGIN IMMEDIATE":
            began = perf_counter()

    @contextmanager
    def timed_transaction():
        with original() as conn:
            acquired = perf_counter()
            waits.append(acquired - began)
            yield conn
        locks.append(perf_counter() - acquired)

    def timed_history(*args, **kwargs):
        start = perf_counter()
        result = history(*args, **kwargs)
        scans.append(perf_counter() - start)
        return result

    db.set_trace_callback(trace)
    auth._transaction = timed_transaction
    pages._history = timed_history
    try:
        samples = [rss()]
        cursor = None
        count = 0
        while True:
            start = perf_counter()
            page = phone.call("page/1", cursor)
            latencies.append(perf_counter() - start)
            count += len(page["links"])
            samples.append(rss())
            cursor = page["next"]
            if not cursor:
                break
        assert count == n and len(scans) == 9
        assert len(locks) == len(waits) == 2 * len(scans)
        print("delivery_check_ms", median(locks[1::2])*1000)
        locks = [a + b for a, b in zip(locks[::2], locks[1::2])]
        print(json.dumps(dict(total=sum(latencies), scan=median(scans), scan_sum=sum(scans),
                              lock=median(locks), lock_sum=sum(locks), begin_us=median(waits)*1e6,
                              rss_kib=samples, peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                              pages=latencies)), flush=True)
    finally:
        db.set_trace_callback(None)
        auth._transaction, pages._history = original, history

    if "--contend" in sys.argv:
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        ready, acquired = Event(), Event()

        def contender():
            db2 = sqlite3.connect(store.path, timeout=10)
            try:
                ready.set()
                assert acquired.wait(10)
                start = perf_counter()
                db2.execute("BEGIN IMMEDIATE")
                return perf_counter() - start
            finally:
                db2.close()

        def notify(*args, **kwargs):
            acquired.set()
            return history(*args, **kwargs)

        with ThreadPoolExecutor(1) as pool:
            writer = pool.submit(contender)
            assert ready.wait(10)
            pages._history = notify
            try:
                phone.call("page/1", None)
                print("second_writer_seconds", writer.result())
            finally:
                pages._history = history

    if "--profile" not in sys.argv:
        return
    with cProfile.Profile() as profile:
        phone.call("page/1", None)
    pstats.Stats(profile).strip_dirs().sort_stats("tottime").print_stats(12)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        storage = Storage(Path(root) / "links.sqlite")
        try:
            run(storage)
        finally:
            storage.close_current()
