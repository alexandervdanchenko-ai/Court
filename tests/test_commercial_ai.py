"""Synthetic verification of the commercial AI egress boundary; no real service."""
import sqlite3
from contextlib import contextmanager

import pytest

from courtmon import ai, ai_policy as P, assistant as A, license as LIC, arb_extract


class Db:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE sample(id INTEGER)")
        self.conn.commit()
        self.token = "session-synthetic"
        self.paid = True
        self.cfg = {"provider": "custom", "base": "https://example.invalid/v1", "model": "synthetic",
                    "key": "synthetic-key", "proxy": "", "web": False}
        self.ops = 0


@pytest.fixture
def db(monkeypatch):
    d = Db()
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "_secure_account_token", lambda x: x.token)
    monkeypatch.setattr(LIC, "background_allowed", lambda x: x.paid)
    monkeypatch.setattr(ai, "settings", lambda x: dict(x.cfg))
    @contextmanager
    def op(x):
        x.ops += 1
        try:
            yield
        finally:
            x.ops -= 1
    monkeypatch.setattr(LIC, "paid_operation", op)
    return d


class Reply:
    status_code = 200
    def json(self):
        return {"choices": [{"message": {"content": "ok"}}]}


def fake_session(monkeypatch, db, response=None):
    calls = []
    class Session:
        trust_env = True
        proxies = {}
        def __enter__(self):
            assert not self.trust_env
            return self
        def __exit__(self, *_):
            pass
        def post(self, url, **kw):
            assert db.ops == 1
            assert kw["allow_redirects"] is False
            calls.append((url, kw))
            return response() if response else Reply()
    monkeypatch.setattr(ai.requests, "Session", Session)
    return calls


def test_default_deny_all_entrypoints(db, monkeypatch):
    calls = fake_session(monkeypatch, db)
    with pytest.raises(P.Denied):
        ai.chat(db.cfg, ai.TEST_MESSAGES)
    with pytest.raises(P.Denied):
        ai.Conversation(db.cfg, "secret", []).step()
    assert arb_extract.analyze_act("текст акта", db.cfg).source != "ИИ"
    assert not calls


def test_approval_session_provider_and_lease(db, monkeypatch):
    calls = fake_session(monkeypatch, db)
    cfg = dict(db.cfg)
    g = P.approve(db, cfg, "case")
    assert "synthetic-key" not in repr(g) and db.token not in repr(g)
    with P.operation(db, cfg, g):
        assert ai.chat(cfg, [{"role":"user","content":"synthetic"}])[0] == "ok"
        db.cfg["model"] = "other"
        with pytest.raises(P.Denied):
            ai.chat(cfg, ai.TEST_MESSAGES)
        db.cfg["model"] = cfg["model"]
        db.token = "replaced"
        with pytest.raises(P.Denied):
            ai.chat(cfg, ai.TEST_MESSAGES)
    assert db.ops == 0 and len(calls) == 1
    db.token = "session-synthetic"; db.paid = False
    with pytest.raises(P.Denied):
        with P.operation(db, cfg, g): pass


@pytest.mark.parametrize("base", ["http://example.invalid", "https://a.example@b.example/v1",
                                 "https://example.invalid/v1?token=x", "https://example.invalid/%2f",
                                 "https://example.invalid/a/../b", "https://example.invalid/v1#x",
                                 "https://example.invalid\\@evil.invalid"])
def test_bad_destination(db, base):
    db.cfg["base"] = base
    with pytest.raises(P.Denied):
        P.approve(db, db.cfg, "case")


def test_loopback_exact_and_proxy(db):
    db.cfg["base"] = "http://localhost:11434/v1"
    assert P.destination(db.cfg) == ("http://127.0.0.1:11434/v1", True)
    db.cfg["proxy"] = "http://proxy.example:1234"
    with pytest.raises(P.Denied):
        P.destination(db.cfg)
    db.cfg["base"] = "https://localhost.evil.invalid/v1"
    assert P.destination(db.cfg)[1] is False
    db.cfg["proxy"] = "http://secret:pass@proxy.example:1234"
    with pytest.raises(P.Denied):
        P.destination(db.cfg)
    db.cfg["proxy"] = ""
    db.cfg["web"] = True
    with pytest.raises(P.Denied):
        P.destination(db.cfg)


def test_redirect_and_synthetic_test_scope(db, monkeypatch):
    class Redirect(Reply):
        status_code = 302
        def json(self): raise AssertionError("redirect body must not be read")
    calls = fake_session(monkeypatch, db, Redirect)
    with P.operation(db, db.cfg, P.approve(db, db.cfg, "test")):
        with pytest.raises(ai.AIError):
            ai.chat(db.cfg, [{"role":"user","content":"case data"}])
        assert not calls
        with pytest.raises(ai.AIError, match="302"):
            ai.test(db.cfg)
    assert len(calls) == 1


def test_revoked_during_response_is_discarded(db, monkeypatch):
    def respond():
        db.paid = False
        return Reply()
    fake_session(monkeypatch, db, respond)
    with P.operation(db, db.cfg, P.approve(db, db.cfg, "text")):
        with pytest.raises(P.Denied):
            ai.chat(db.cfg, ai.TEST_MESSAGES)


def test_embedded_agent_scope_catalog_and_dispatch(db, monkeypatch):
    class Conv:
        cfg = db.cfg
        n = 0
        def say(self, text): pass
        def step(self):
            self.n += 1
            if self.n == 1:
                return "", [("1", "delete_case", {"confirm": True}), ("2", "list_cases", {"limit": 999999})]
            return "final", []
        def results(self, results):
            self.received = results
    def forbidden(*args):
        raise AssertionError("unapproved handler")
    def read_only(cur, args):
        assert args == {"limit": 200}
        assert cur.conn.execute("PRAGMA query_only").fetchone()[0] == 1
        return {"cases": ["synthetic"]}
    monkeypatch.setattr(A.M, "t_list_cases", read_only)
    tools = [{"name":"delete_case","fn": forbidden}, {"name":"list_cases","fn": forbidden}]
    c = Conv()
    with P.operation(db, db.cfg, P.approve(db, db.cfg, "metadata")):
        assert A.run_turn(c, tools, db, "test") == "final"
    assert c.received[0][2] and not c.received[1][2]
    assert db.conn.execute("PRAGMA query_only").fetchone()[0] == 0
    c = Conv()
    with P.operation(db, db.cfg, P.approve(db, db.cfg, "text")):
        assert A.run_turn(c, tools, db, "test") == "final"
        with pytest.raises(ai.AIError):
            ai.Conversation(db.cfg, "test", [{"name":"delete_case"}]).step()
    assert all(r[2] for r in c.received)


def test_personal_unchanged(monkeypatch):
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", False)
    class Session:
        trust_env = True
        def post(self, *args, **kw):
            assert "allow_redirects" not in kw
            assert self.trust_env
            return Reply()
    monkeypatch.setattr(ai.requests, "Session", Session)
    cfg = {"provider":"custom","base":"http://custom.example","model":"test","key":"","proxy":"","web":False}
    assert ai.chat(cfg, ai.TEST_MESSAGES)[0] == "ok"
