"""Постоянный адрес веб-версии на GitHub Pages: gist с адресом туннеля и страница-переадресация."""
import base64
import json

from courtmon import ghpages as G


class Resp:
    def __init__(self, code, data=None):
        self.status_code, self._d = code, data or {}
        self.text = json.dumps(self._d)

    def json(self):
        return self._d


class FakeGH:
    def __init__(self, can_create=True):
        self.calls, self.gist, self.repo, self.page, self.pages = [], None, False, None, False
        self.can_create = can_create

    def request(self, method, url, json=None, **kw):
        path = url.replace(G.GH_API, "")
        self.calls.append((method, path))
        if path == "/gists" and method == "POST":
            self.gist = json["files"][G.GIST_FILE]["content"]
            return Resp(201, {"id": "g123", "owner": {"login": "UserX"}})
        if path.startswith("/gists/") and method == "PATCH":
            self.gist = json["files"][G.GIST_FILE]["content"]
            return Resp(200, {"id": "g123", "owner": {"login": "UserX"}})
        if path == "/user":
            return Resp(200, {"login": "UserX"})
        if path == "/repos/UserX/sudy" and method == "GET":
            return Resp(200, {}) if self.repo else Resp(404)
        if path == "/user/repos":
            if not self.can_create:
                return Resp(403, {"message": "Resource not accessible by personal access token"})
            self.repo = True
            return Resp(201, {})
        if path.endswith("/contents/index.html"):
            if method == "GET":
                return Resp(404)
            self.page = base64.b64decode(json["content"]).decode("utf-8")
            return Resp(201, {})
        if path.endswith("/pages"):
            if method == "GET":
                return Resp(200, {}) if self.pages else Resp(404)
            self.pages = True
            return Resp(201, {})
        return Resp(404)


class DB(dict):
    def get_setting(self, k, d=""):
        return self.get(k, d)

    def set_setting(self, k, v):
        self[k] = v


def test_setup_creates_page_and_gist():
    db = DB(web_pages_token="t", web_url="https://a-b.trycloudflare.com")
    gh = FakeGH()
    url = G.setup(db, gh)
    assert url == "https://userx.github.io/sudy/"
    assert json.loads(gh.gist)["url"] == "https://a-b.trycloudflare.com"
    assert "g123" in gh.page and "__GIST__" not in gh.page and gh.pages
    assert db["web_pages_url"] == url


def test_update_target_patches_existing_gist():
    db = DB(web_pages_token="t", web_gist="g123")
    gh = FakeGH()
    assert G.update_target(db, "https://new-one.trycloudflare.com", gh)
    assert ("PATCH", "/gists/g123") in gh.calls
    assert json.loads(gh.gist)["url"] == "https://new-one.trycloudflare.com"


def test_no_rights_explains_token():
    db = DB(web_pages_token="t", web_url="https://a.trycloudflare.com")
    try:
        G.setup(db, FakeGH(can_create=False))
    except G.PagesError as ex:
        assert "Tokens (classic)" in str(ex)
    else:
        raise AssertionError("ожидалась ошибка прав")


def test_without_token_nothing_happens():
    assert G.update_target(DB(), "https://x.trycloudflare.com", FakeGH()) is False
