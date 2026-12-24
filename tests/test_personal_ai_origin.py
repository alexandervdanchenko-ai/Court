import pytest
from courtmon import ai, ai_policy as P, webchat
from types import SimpleNamespace


def cfg(provider="anthropic", base="https://api.anthropic.com"):
    return dict(provider=provider, base=base, model="synthetic", key="synthetic-test-only", proxy="", web=False)


def test_no_consent_no_network(monkeypatch):
    monkeypatch.setattr(ai, "_session", lambda c: pytest.fail("unexpected network"))
    with pytest.raises(P.Denied):
        ai.chat(cfg(), [{"role": "user", "content": "synthetic"}])


@pytest.mark.parametrize("provider,base", [("anthropic","https://api.anthropic.com"),("deepseek","https://api.deepseek.com")])
def test_redirect_refused(monkeypatch, provider, base):
    c=cfg(provider,base)
    seen=[]
    def post(url, **kw):
        seen.append((url,kw))
        return SimpleNamespace(status_code=307)
    monkeypatch.setattr(ai,"_session",lambda c: SimpleNamespace(post=post))
    with P.operation(None,c,P.approve(None,c,"text")):
        with pytest.raises(ai.AIError,match="307"):
            ai.chat(c,[{"role":"user","content":"synthetic"}])
    assert len(seen)==1 and seen[0][1]["allow_redirects"] is False
    assert seen[0][0].startswith(base+"/")


def test_local_pinned_no_proxy():
    c=cfg("ollama","http://localhost:11434/v1")
    assert P.destination(c)==("http://127.0.0.1:11434/v1",True)
    with ai._session(c) as s:
        assert not s.trust_env


@pytest.mark.parametrize("base",["http://example.test","https://user:pw@example.test","https://example.test/a/../b","https://example.test?x=y","https://localhost.example.test"])
def test_origin_rules(base):
    if base=="https://localhost.example.test":
        assert P.destination(cfg(base=base))[1] is False
    else:
        with pytest.raises(P.Denied):
            P.destination(cfg(base=base))


def test_changed_origin_denied(monkeypatch):
    c=cfg()
    changed=dict(c,base="https://other.example.test")
    monkeypatch.setattr(ai,"_session",lambda c: pytest.fail("unexpected network"))
    with P.operation(None,c,P.approve(None,c,"text")):
        with pytest.raises(P.Denied):
            ai.chat(changed,[{"role":"user","content":"synthetic"}])


def test_provider_errors_do_not_expose_raw(monkeypatch):
    c=cfg()
    monkeypatch.setattr(ai,"_session",lambda c: SimpleNamespace(post=lambda *a,**k: SimpleNamespace(status_code=401)))
    with P.operation(None,c,P.approve(None,c,"text")):
        with pytest.raises(ai.AIError) as error:
            ai.chat(c,[{"role":"user","content":"synthetic"}])
    assert c["key"] not in str(error.value)


def test_web_origin_guard():
    assert not webchat._trusted_chat_url("https://chat.deepseek.com.example.test/")
    assert not webchat._trusted_chat_url("https://chat.deepseek.com@other.example.test/")
    with pytest.raises(webchat.WebChatError):
        webchat.ask(1,"synthetic",chat_url="https://other.example.test/")
    with pytest.raises(webchat.WebChatError):
        webchat._guarded_eval(SimpleNamespace(eval=lambda *a,**k: {"denied":True}),"1")
