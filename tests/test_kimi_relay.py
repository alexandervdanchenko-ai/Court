"""Kimi relay: OAuth 2.1 (RFC 7591/8414/9728, PKCE S256) и доступ к ресурсам MCP без сети."""
import hashlib
import importlib.util
import json
import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "kimi_relay_server",
    Path(__file__).resolve().parent.parent / "tools" / "kimi-relay" / "server.py",
)
relay_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(relay_mod)

BASE = "https://relay.test"
PIN = "1234"
REDIRECT = "https://kimi.test/oauth/callback"


def b64u(data):
    return relay_mod.b64u(data)


def make_relay():
    relay = relay_mod.Relay({
        "base_url": BASE,
        "channel_token": "channel-secret",
        "owner_pin_sha256": hashlib.sha256(PIN.encode()).hexdigest(),
    })
    relay.sender = lambda server, body, timeout: (
        200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"server": server}}))
    return relay


@pytest.fixture()
def relay():
    return make_relay()


def get(r, target, headers=None):
    return r.handle("GET", target, headers or {}, b"")


def post_json(r, target, obj, headers=None):
    h = dict(headers or {}, **{"content-type": "application/json"})
    return r.handle("POST", target, h, json.dumps(obj).encode())


def post_form(r, target, fields, headers=None):
    h = dict(headers or {}, **{"content-type": "application/x-www-form-urlencoded"})
    return r.handle("POST", target, h, urlencode(fields).encode())


def register(r, redirect=REDIRECT):
    status, _, body = post_json(r, "/register", {"redirect_uris": [redirect], "client_name": "kimi"})
    assert status == 201
    return json.loads(body)["client_id"]


def pkce():
    verifier = b64u(secrets.token_bytes(32))
    challenge = b64u(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def authorize(r, client_id, challenge, pin=PIN, state="s1", resource=None):
    fields = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
              "state": state, "scope": "mcp", "code_challenge": challenge,
              "code_challenge_method": "S256", "decision": "approve", "pin": pin}
    if resource:
        fields["resource"] = resource
    return post_form(r, "/authorize", fields)


def code_of(resp):
    status, heads, _ = resp
    assert status == 302
    q = parse_qs(urlparse(heads["location"]).query)
    return q["code"][0], q.get("state", [""])[0]


def full_flow(r):
    client_id = register(r)
    verifier, challenge = pkce()
    code, state = code_of(authorize(r, client_id, challenge))
    status, _, body = post_form(r, "/token", {
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier})
    assert status == 200
    return client_id, json.loads(body)


# --------------------------------------------------------------------------- метаданные
def test_protected_resource_metadata(relay):
    res = BASE + "/mcp/ego-browser"
    status, _, body = get(relay, "/.well-known/oauth-protected-resource?resource=" + res)
    assert status == 200
    doc = json.loads(body)
    assert doc["resource"] == res
    assert doc["authorization_servers"] == [BASE]
    assert "mcp" in doc["scopes_supported"]


def test_protected_resource_rejects_unknown(relay):
    status, _, _ = get(relay, "/.well-known/oauth-protected-resource?resource=https://other.test/mcp/x")
    assert status == 400


def test_as_metadata(relay):
    status, _, body = get(relay, "/.well-known/oauth-authorization-server")
    assert status == 200
    doc = json.loads(body)
    assert doc["issuer"] == BASE
    assert doc["authorization_endpoint"] == BASE + "/authorize"
    assert doc["token_endpoint"] == BASE + "/token"
    assert doc["registration_endpoint"] == BASE + "/register"
    assert "S256" in doc["code_challenge_methods_supported"]
    assert "none" in doc["token_endpoint_auth_methods_supported"]


# --------------------------------------------------------------------------- регистрация клиентов
def test_register_ok(relay):
    client_id = register(relay)
    assert client_id


def test_register_rejects_http_redirect(relay):
    status, _, body = post_json(relay, "/register", {"redirect_uris": ["http://insecure.test/cb"]})
    assert status == 400
    assert json.loads(body)["error"] == "invalid_redirect_uri"


def test_register_requires_redirects(relay):
    status, _, _ = post_json(relay, "/register", {})
    assert status == 400


# --------------------------------------------------------------------------- авторизация
def test_authorize_page_lists_params(relay):
    client_id = register(relay)
    _, challenge = pkce()
    target = "/authorize?" + urlencode({"response_type": "code", "client_id": client_id,
                                        "redirect_uri": REDIRECT, "state": "s1", "scope": "mcp",
                                        "code_challenge": challenge, "code_challenge_method": "S256"})
    status, heads, body = get(relay, target)
    assert status == 200
    assert "text/html" in heads["content-type"]
    text = body.decode()
    for needle in ('name="client_id"', 'name="code_challenge"', 'name="pin"', "Разрешить"):
        assert needle in text


def test_authorize_rejects_unknown_client(relay):
    status, _, _ = get(relay, "/authorize?response_type=code&client_id=nobody&redirect_uri=" +
                       REDIRECT + "&code_challenge=x&code_challenge_method=S256")
    assert status == 400


def test_authorize_rejects_plain_pkce(relay):
    client_id = register(relay)
    status, _, _ = get(relay, "/authorize?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "code_challenge": "x", "code_challenge_method": "plain"}))
    assert status == 400


def test_authorize_wrong_pin_forbidden(relay):
    client_id = register(relay)
    _, challenge = pkce()
    status, _, _ = authorize(relay, client_id, challenge, pin="0000")
    assert status == 403


# --------------------------------------------------------------------------- токены
def test_token_full_flow(relay):
    _, doc = full_flow(relay)
    assert doc["token_type"] == "Bearer"
    assert doc["expires_in"] > 0
    assert doc["access_token"] and doc["refresh_token"]


def test_token_bad_verifier(relay):
    client_id = register(relay)
    _, challenge = pkce()
    code, _ = code_of(authorize(relay, client_id, challenge))
    status, _, body = post_form(relay, "/token", {
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": "wrong"})
    assert status == 400
    assert json.loads(body)["error"] == "invalid_grant"


def test_code_single_use(relay):
    client_id = register(relay)
    verifier, challenge = pkce()
    code, _ = code_of(authorize(relay, client_id, challenge))
    fields = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
              "client_id": client_id, "code_verifier": verifier}
    assert post_form(relay, "/token", fields)[0] == 200
    assert post_form(relay, "/token", fields)[0] == 400


def test_refresh_rotation(relay):
    client_id, doc = full_flow(relay)
    status, _, body = post_form(relay, "/token", {
        "grant_type": "refresh_token", "refresh_token": doc["refresh_token"], "client_id": client_id})
    assert status == 200
    fresh = json.loads(body)
    assert fresh["access_token"] != doc["access_token"]
    status, _, _ = post_form(relay, "/token", {          # старый refresh отозван
        "grant_type": "refresh_token", "refresh_token": doc["refresh_token"], "client_id": client_id})
    assert status == 400


def test_unsupported_grant(relay):
    status, _, body = post_form(relay, "/token", {"grant_type": "password"})
    assert status == 400
    assert json.loads(body)["error"] == "unsupported_grant_type"


# --------------------------------------------------------------------------- ресурсы MCP
def bearer(token):
    return {"authorization": "Bearer " + token}


def test_resource_challenge_without_token(relay):
    status, heads, _ = relay.handle("POST", "/mcp/court-monitor", {}, b"{}")
    assert status == 401
    wm = heads["www-authenticate"]
    assert "resource_metadata=" in wm
    assert "resource=" + BASE.replace("://", "%3A%2F%2F") + "%2Fmcp%2Fcourt-monitor" in wm


def test_resource_unknown_server(relay):
    status, _, _ = relay.handle("POST", "/mcp/unknown", {}, b"{}")
    assert status == 404


def test_resource_with_token(relay):
    _, doc = full_flow(relay)
    status, heads, body = relay.handle("POST", "/mcp/court-monitor", bearer(doc["access_token"]), b"{}")
    assert status == 200
    assert json.loads(body)["result"]["server"] == "court-monitor"
    assert "application/json" in heads["content-type"]


def test_resource_audience_binding(relay):
    client_id = register(relay)
    verifier, challenge = pkce()
    code, _ = code_of(authorize(relay, client_id, challenge,
                                resource=BASE + "/mcp/court-monitor"))
    status, _, body = post_form(relay, "/token", {
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier})
    token = json.loads(body)["access_token"]
    status, _, _ = relay.handle("POST", "/mcp/ego-browser", bearer(token), b"{}")
    assert status == 403


def test_resource_expired_token(relay):
    _, doc = full_flow(relay)
    relay._q("UPDATE tokens SET expires = 1")
    status, heads, _ = relay.handle("POST", "/mcp/court-monitor", bearer(doc["access_token"]), b"{}")
    assert status == 401
    assert "www-authenticate" in heads


def test_resource_tunnel_unavailable(relay):
    relay.sender = None                                  # как без подключённого клиента
    relay.sender = relay.channel.invoke
    _, doc = full_flow(relay)
    status, _, body = relay.handle("POST", "/mcp/court-monitor", bearer(doc["access_token"]), b"{}")
    assert status == 503
    assert json.loads(body)["error"] == "temporarily_unavailable"
