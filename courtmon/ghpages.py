"""Постоянный адрес веб-версии без новой регистрации: страница на GitHub Pages в учётной записи GitHub пользователя.

Адрес туннеля trycloudflare.com меняется при каждом перезапуске туннеля. Чтобы ссылка на экране «Домой» iPhone
работала всегда, программа:
1) один раз создаёт в учётной записи GitHub открытый репозиторий WEB_REPO с одной страницей index.html и включает
   для него GitHub Pages — получается постоянный адрес https://<логин>.github.io/<WEB_REPO>/;
2) кладёт текущий адрес туннеля в секретный gist (файл web.json) и обновляет его при каждой смене туннеля.

Страница на GitHub Pages сама данных не содержит: при открытии она читает адрес из gist и переходит на него.
В открытом репозитории нет ни сведений о делах, ни пароля — только страница-переадресация. Вход в программу,
как и прежде, по паролю веб-версии.

Используется только отдельный токен GitHub Pages; токены обновлений, календаря и iPhone не подставляются.
Нужны права: создание репозитория и запись в него (Contents, Pages, Administration) и запись gist.
"""
import base64

from . import personal_test_scope as _test_scope
import json
from datetime import datetime

import requests

GH_API = "https://api.github.com"
WEB_REPO = "sudy"
GIST_FILE = "web.json"

PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Суды">
<meta name="theme-color" content="#1C3F66"><meta name="robots" content="noindex,nofollow">
<title>Мониторинг судебных дел</title>
<style>body{margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,Roboto,Arial,sans-serif;background:#F2F3F7;color:#14171C;
display:flex;min-height:100vh;align-items:center;justify-content:center;text-align:center;padding:24px;box-sizing:border-box}
@media (prefers-color-scheme:dark){body{background:#0E1116;color:#ECEFF4}}
.b{max-width:380px}h1{font-size:20px;margin:0 0 10px}p{color:#7B8494;margin:0 0 18px}
button{border:0;background:#1C5180;color:#fff;border-radius:10px;padding:11px 20px;font:inherit;font-weight:600}</style></head>
<body><div class="b"><h1 id="h">Открываю программу…</h1><p id="t">Получаю текущий адрес программы на компьютере.</p>
<button onclick="go()">Обновить</button></div>
<script>
var GIST="__GIST__", USER="__USER__", FILE="__FILE__";
function show(h,t){document.getElementById("h").textContent=h;document.getElementById("t").textContent=t;}
function jump(d){
  if(d&&d.url&&/^https:\\/\\/[a-z0-9.-]+$/i.test(d.url)){location.replace(d.url+location.hash);return true;}
  return false;
}
function fromApi(){
  return fetch("https://api.github.com/gists/"+GIST,{cache:"no-store"}).then(function(r){
    if(!r.ok)throw 0;return r.json();}).then(function(g){return JSON.parse(g.files[FILE].content);});
}
function fromRaw(){
  return fetch("https://gist.githubusercontent.com/"+USER+"/"+GIST+"/raw/"+FILE+"?t="+Date.now(),{cache:"no-store"})
    .then(function(r){if(!r.ok)throw 0;return r.json();});
}
function go(){
  show("Открываю программу…","Получаю текущий адрес программы на компьютере.");
  fromApi().catch(fromRaw).then(function(d){
    if(!jump(d))show("Программа на компьютере сейчас недоступна","Компьютер выключен или программа закрыта. Страница обновится сама.");
  }).catch(function(){show("Нет связи","Не удалось получить адрес программы. Страница обновится сама.");});
}
go();setTimeout(function(){location.reload();},30000);
</script></body></html>
"""


class PagesError(Exception):
    pass


PAGES_TOKEN_ERROR = (
    "Укажите отдельный токен GitHub Pages (Настройки → «Веб-версия для телефона»); "
    "токены обновлений, календаря и iPhone не используются."
)


def token(db):
    if _test_scope.enabled():
        return ""
    from .github_tokens import dedicated_token
    return dedicated_token(db, "web_pages_token")


def pages_url(db):
    if _test_scope.enabled():
        return ""
    return db.get_setting("web_pages_url", "") or ""


def _req(session, tok, method, path, **kw):
    _test_scope.deny_unverified_external_operation()
    if not tok:
        raise PagesError(PAGES_TOKEN_ERROR)
    try:
        return session.request(method, GH_API + path, timeout=60, headers={
            "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CourtMonitor"}, **kw)
    except Exception as ex:  # noqa
        raise PagesError(f"нет связи с GitHub: {ex}")


NO_RIGHTS = ("токен GitHub не даёт нужных прав. Нужен классический токен: github.com → Settings → Developer settings → "
             "Personal access tokens → Tokens (classic) → Generate new token (classic), отметить «repo» и «gist», "
             "выберите ограниченный срок действия; вставьте его в программе: «Настройки» → «Веб-версия для телефона» → «Токен GitHub Pages»")


def _check(r, what):
    if r.status_code in (401, 403):
        raise PagesError(f"{what}: {NO_RIGHTS}")
    if r.status_code >= 400:
        raise PagesError(f"{what}: GitHub ответил {r.status_code} {r.text[:200]}")
    return r


def update_target(db, url, session=None):
    """Записать текущий адрес туннеля в gist (создаётся при первом обращении). Без токена ничего не делает."""
    _test_scope.deny_unverified_external_operation()
    tok = token(db)
    if not tok:
        return False
    session = session or requests.Session()
    body = {"files": {GIST_FILE: {"content": json.dumps({"url": url, "at": datetime.now().strftime("%Y-%m-%d %H:%M")})}}}
    gid = db.get_setting("web_gist", "")
    r = None
    if gid:
        r = _req(session, tok, "PATCH", f"/gists/{gid}", json=body)
        if r.status_code == 404:
            gid, r = "", None
    if not gid:
        r = _req(session, tok, "POST", "/gists",
                 json=dict(body, description="CourtMonitor — адрес веб-версии", public=False))
    _check(r, "gist с адресом")
    d = r.json()
    db.set_setting("web_gist", d["id"])
    login = (d.get("owner") or {}).get("login", "")
    if login:
        db.set_setting("web_gist_owner", login)
    return True


def setup(db, session=None):
    """Создать (или проверить) страницу на GitHub Pages. Возвращает постоянный адрес."""
    _test_scope.deny_unverified_external_operation()
    tok = token(db)
    if not tok:
        raise PagesError(PAGES_TOKEN_ERROR)
    session = session or requests.Session()
    if not db.get_setting("web_gist", "") or not db.get_setting("web_gist_owner", ""):
        update_target(db, db.get_setting("web_url", ""), session)
    r = _check(_req(session, tok, "GET", "/user"), "учётная запись GitHub")
    login = r.json()["login"]
    repo = f"{login}/{WEB_REPO}"
    r = _req(session, tok, "GET", f"/repos/{repo}")
    if r.status_code == 404:
        _check(_req(session, tok, "POST", "/user/repos", json={
            "name": WEB_REPO, "private": False, "auto_init": True, "has_issues": False, "has_wiki": False,
            "description": "Страница-переадресация на веб-версию программы «Мониторинг судебных дел»"}),
            "создание репозитория")
    else:
        _check(r, "репозиторий страницы")
    page = (PAGE.replace("__GIST__", db.get_setting("web_gist", ""))
                .replace("__USER__", db.get_setting("web_gist_owner", "") or login).replace("__FILE__", GIST_FILE))
    content = base64.b64encode(page.encode("utf-8")).decode("ascii")
    r = _req(session, tok, "GET", f"/repos/{repo}/contents/index.html")
    sha = r.json().get("sha") if r.status_code == 200 else None
    old = ""
    if sha:
        try:
            old = base64.b64decode(r.json().get("content", "")).decode("utf-8")
        except Exception:  # noqa
            old = ""
    if old != page:
        body = {"message": "Страница-переадресация на веб-версию", "content": content}
        if sha:
            body["sha"] = sha
        _check(_req(session, tok, "PUT", f"/repos/{repo}/contents/index.html", json=body), "запись страницы")
    r = _req(session, tok, "GET", f"/repos/{repo}/pages")
    if r.status_code == 404:
        r = _req(session, tok, "POST", f"/repos/{repo}/pages", json={"source": {"branch": "main", "path": "/"}})
        if r.status_code not in (201, 409):
            _check(r, "включение GitHub Pages")
    url = f"https://{login.lower()}.github.io/{WEB_REPO}/"
    db.set_setting("web_pages_url", url)
    db.set_setting("web_pages_error", "")
    return url
