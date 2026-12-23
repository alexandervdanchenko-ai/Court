"""One Flask app, multiple independent request threads and DB connections."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock

from admincenter import create_app
from test_personal_accounts import _register, _login, _auth, EMAIL, PASSWORD


def test_concurrent_personal_account_sessions_and_transactions(tmp_path):
    sent, sent_lock = [], Lock()
    def mailer(*args):
        with sent_lock:
            sent.append(args)
    app = create_app(tmp_path/"test.db",account_mailer=mailer)
    svc = app.config["ACCOUNTS"]
    _register((app.test_client(),svc,sent,None))
    barrier = Barrier(4)
    def request_worker(i):
        client = app.test_client()
        barrier.wait(timeout=10)
        response = _login(client)
        assert response.status_code == 200
        token = response.get_json()["token"]
        profile = client.get("/api/account/me",headers=_auth(token))
        assert profile.status_code == 200 and profile.get_json()["email"] == EMAIL
        return token
    with ThreadPoolExecutor(max_workers=4) as pool:
        tokens = list(pool.map(request_worker,range(4)))
    assert len(set(tokens)) == 4
    assert svc.db.execute("SELECT COUNT(*) FROM account_sessions WHERE kind='web'").fetchone()[0] == 4


def test_request_teardown_rolls_back_abandoned_transaction(tmp_path):
    app = create_app(tmp_path/"test.db")
    st = app.config["STORE"]
    @app.get("/synthetic-abandoned")
    def abandoned():
        st.conn.execute("BEGIN IMMEDIATE")
        st.conn.execute("INSERT INTO firms(name,created_at) VALUES('uncommitted','2026-01-01')")
        return "ok"
    client = app.test_client()
    assert client.get("/synthetic-abandoned").status_code == 200
    assert not st.firms()
    assert st.create_firm("committed")
    assert st.firms()[0]["name"] == "committed"
