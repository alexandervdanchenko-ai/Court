"""Постоянный адрес веб-версии: посредник Cloudflare Workers (бесплатно, без своего домена).

Туннель Cloudflare без учётной записи (trycloudflare.com) получает новый адрес при каждом своём запуске — после
перезагрузки компьютера, сбоя связи, иногда после обновления программы. Значок на экране «Домой» iPhone при этом
перестаёт работать. Поэтому программа публикует в учётной записи Cloudflare пользователя маленький обработчик
(Worker) с постоянным адресом вида https://cm-xxxxxx.<имя>.workers.dev: он передаёт запросы телефона на текущий
адрес туннеля. Когда адрес туннеля меняется, программа сама обновляет обработчик (одним запросом к API Cloudflare);
адрес для телефона остаётся прежним, вход (cookie) сохраняется.

Нужен только токен API Cloudflare по шаблону «Edit Cloudflare Workers» (бесплатная учётная запись).
"""
import json
import secrets

from . import personal_test_scope as _test_scope

API = "https://api.cloudflare.com/client/v4"
COMPAT_DATE = "2024-09-23"

WORKER_JS = r"""
const OFFLINE = `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="theme-color" content="#1C3F66">
<title>Мониторинг судебных дел</title>
<style>body{margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,Roboto,Arial,sans-serif;background:#F2F3F7;color:#14171C;
display:flex;min-height:100vh;align-items:center;justify-content:center;text-align:center;padding:24px;box-sizing:border-box}
@media (prefers-color-scheme:dark){body{background:#0E1116;color:#ECEFF4}}
.b{max-width:380px}h1{font-size:20px;margin:0 0 10px}p{color:#7B8494;margin:0 0 18px}
button{border:0;background:#1C5180;color:#fff;border-radius:10px;padding:11px 20px;font:inherit;font-weight:600}</style></head>
<body><div class="b"><h1>Программа на компьютере сейчас недоступна</h1>
<p>Компьютер выключен, программа закрыта или перезапускается. Страница обновится сама, как только программа
снова будет на связи.</p><button onclick="location.reload()">Обновить</button></div>
<script>setTimeout(()=>location.reload(),15000)</script></body></html>`;

function offline(status) {
  return new Response(OFFLINE, {status: status || 503, headers: {"Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store", "Retry-After": "15"}});
}

export default {
  async fetch(request, env) {
    const target = (env.TARGET || "").replace(/\/+$/, "");
    if (!target) return offline();
    const u = new URL(request.url);
    const req = new Request(target + u.pathname + u.search, request);
    req.headers.delete("host");
    req.headers.set("X-Forwarded-Host", u.host);
    let r;
    try {
      r = await fetch(req, {redirect: "manual"});
    } catch (e) {
      return offline();
    }
    // туннель закрыт или компьютер недоступен: ответы Cloudflare 502/530 (ошибки 1016, 1033)
    if (r.status === 530 || r.status === 502 || r.status === 521 || r.status === 523) return offline();
    return r;
  }
};
"""


class CfError(Exception):
    pass


class Cloudflare:
    def __init__(self, token, session=None):
        _test_scope.deny_unverified_external_operation()
        self.token = (token or "").strip()
        if not self.token:
            raise CfError("не указан токен API Cloudflare")
        if session is None:
            import requests
            session = requests.Session()
        self.s = session

    def call(self, method, path, **kw):
        _test_scope.deny_unverified_external_operation()
        headers = dict(kw.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {self.token}"
        try:
            r = self.s.request(method, API + path, headers=headers, timeout=60, **kw)
        except Exception as ex:  # noqa
            raise CfError(f"нет связи с Cloudflare: {ex}")
        try:
            data = r.json()
        except ValueError:
            raise CfError(f"Cloudflare: ответ {r.status_code}")
        if not data.get("success", False):
            errs = data.get("errors") or []
            msg = "; ".join(f"{e.get('code')}: {e.get('message')}" for e in errs) or f"ответ {r.status_code}"
            raise CfError("Cloudflare: " + msg)
        return data.get("result")

    def account_id(self):
        _test_scope.deny_unverified_external_operation()
        res = self.call("GET", "/accounts", params={"per_page": 5}) or []
        if not res:
            raise CfError("токен не даёт доступа к учётной записи Cloudflare: создайте токен по шаблону "
                          "«Edit Cloudflare Workers» и выберите в нём свою учётную запись")
        return res[0]["id"]

    def subdomain(self, account, create_as=None):
        """Имя на workers.dev (https://<скрипт>.<имя>.workers.dev); если его ещё нет — создаётся."""
        _test_scope.deny_unverified_external_operation()
        try:
            res = self.call("GET", f"/accounts/{account}/workers/subdomain")
            if res and res.get("subdomain"):
                return res["subdomain"]
        except CfError:
            pass
        name = create_as or ("cm" + secrets.token_hex(4))
        res = self.call("PUT", f"/accounts/{account}/workers/subdomain", json={"subdomain": name})
        return (res or {}).get("subdomain") or name

    def deploy(self, account, script, target):
        _test_scope.deny_unverified_external_operation()
        meta = {"main_module": "worker.js", "compatibility_date": COMPAT_DATE,
                "bindings": [{"type": "plain_text", "name": "TARGET", "text": target or ""}]}
        files = {"metadata": (None, json.dumps(meta), "application/json"),
                 "worker.js": ("worker.js", WORKER_JS.encode("utf-8"), "application/javascript+module")}
        self.call("PUT", f"/accounts/{account}/workers/scripts/{script}", files=files)

    def enable_workers_dev(self, account, script):
        _test_scope.deny_unverified_external_operation()
        self.call("POST", f"/accounts/{account}/workers/scripts/{script}/subdomain", json={"enabled": True})


def stable_url(db):
    if _test_scope.enabled():
        return ""
    return db.get_setting("web_stable_url", "") or ""


def setup(db, token=None, session=None):
    """Создать (или пересоздать) постоянный адрес. Возвращает адрес https://….workers.dev."""
    _test_scope.deny_unverified_external_operation()
    token = token if token is not None else db.get_setting("cf_token", "")
    cf = Cloudflare(token, session)
    account = cf.account_id()
    sub = cf.subdomain(account)
    script = db.get_setting("cf_script", "") or ("cm-" + secrets.token_hex(3))
    cf.deploy(account, script, db.get_setting("web_url", ""))
    cf.enable_workers_dev(account, script)
    url = f"https://{script}.{sub}.workers.dev"
    db.set_setting("cf_token", token)
    db.set_setting("cf_account", account)
    db.set_setting("cf_script", script)
    db.set_setting("web_stable_url", url)
    return url


def update_target(db, target, session=None):
    """Новый адрес туннеля — в обработчик постоянного адреса. Без настройки ничего не делает (False)."""
    _test_scope.deny_unverified_external_operation()
    token, account, script = db.get_setting("cf_token", ""), db.get_setting("cf_account", ""), db.get_setting("cf_script", "")
    if not (token and account and script):
        return False
    Cloudflare(token, session).deploy(account, script, target)
    return True
