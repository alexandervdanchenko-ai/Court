"""Offline WSGI exercise. Use test_client only. Synthetic session only."""
from collections import OrderedDict
from dataclasses import dataclass
import json
from secrets import token_hex
from threading import Lock

import site_draft_registry as registry
from site_draft_review import export_review
from update_capacity import MBIT, estimate
from hashlib import sha256

from flask import Flask, abort, render_template, request, redirect, session

from admincenter import infra_health, site_content
from admincenter.admin_console_navigation import LABELS, Observation, ReadGrant, navigation
from admincenter.admin_observation_views import InfraReadPrincipal

NOW = 1000  # Fixed synthetic clock, never wall time.
BINDING = "example-only"
BILLING = sha256(b"fixture-billing").hexdigest()
FIELDS = {"title": "Заголовок", "workflow": "Как это работает"}
SAMPLE = {"title": "Судебные дела в одном окне",
          "workflow": "Выберите дело в реестре. Откройте календарь, чтобы увидеть ближайшие заседания."}
PRODUCT = (
    ("Релизы", "Windows · x64", "Сборка не выбрана", "Выпуск обновления"),
    ("Пользователи", "Регистрация", "Ожидает проверки", "Открыть регистрацию"),
    ("Лицензии", "Пробный доступ", "Не выдан", "Выдать лицензию"),
    ("Платежи", "Тестовый заказ", "Оплата отключена", "Создать счёт"),
)

def _health_rows(raw, now):
    """Only validate a precomputed synthetic snapshot. Never call a collector."""
    empty = ("Нет данных", None, ())
    try:
        s = infra_health.validate_snapshot(raw, now)
    except (ValueError, TypeError):
        return empty
    age = now - s.observed_at
    if s.freshness == "stale":
        return "Данные устарели", age, ()
    states = {"ok": "Работает", "degraded": "Требуется внимание",
              "unknown": None, "unavailable": "Недоступно"}
    names = {"web": "Сайт", "account": "Кабинет", "database": "База данных",
             "mail": "Почта", "updates": "Обновления"}
    rows = [(names[k], states[v]) for k, v in s.services]
    for label, pct in (("Память", s.memory_pct), ("Диск", s.disk_pct)):
        rows.append((label, None if pct is None else f"{pct} %"))
    rows.append(("Резервная копия", {"ok": "Создана", "failed": "Ошибка",
                                     "unknown": None}[s.backup_state]))
    rows.append(("Процессор", None))
    if not any(value for _, value in rows):
        return empty
    return "Наблюдение", age, rows


OPERATOR = sha256(BINDING.encode()).hexdigest()


@dataclass(frozen=True)
class SyntheticCatalog:
    approved: tuple = ()

    def catalog(self):
        return registry.Catalog(self.approved, BILLING)


@dataclass(frozen=True, repr=False)
class Form:
    session_id: str
    base: int
    selected: int
    reviewed: tuple = ()
    revision: str = ""
    request_id: str = ""


def create_fixture(*, grants=(), owner=False, infra=None, draft_db=None,
                   draft_grants=(), clock=lambda: NOW, health_snapshot=None, approved=()):
    """Inputs come exclusively from the test harness, never the request."""
    app = Flask(__name__, template_folder=".", static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 32768
    app.config.update(SECRET_KEY=token_hex(32), SESSION_COOKIE_NAME="fixture_sid",
                      SESSION_COOKIE_SAMESITE="Strict", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SECURE=True)
    forms = OrderedDict()
    lock = Lock()

    def issue(form):
        token = token_hex(32)
        with lock:
            forms[token] = form
            if len(forms) > 128:
                forms.popitem(last=False)
        return token

    rows = navigation(enabled=True, operator_binding=BINDING, grants=grants,
                      observations=(Observation("product", "attention", NOW),),
                      now=NOW)
    allowed = {domain: LABELS[state] for domain, _, state, _ in rows or ()
               if state != "locked"}
    if owner is not True:
        allowed.pop("product", None)
    if not (type(infra) is InfraReadPrincipal and infra.domain == "infrastructure"
            and infra.permission == "read" and infra.mfa_verified is True):
        allowed.pop("infrastructure", None)

    store, scopes = None, {}
    if draft_db is not None or draft_grants:
        if draft_db is None or type(draft_grants) is not tuple:
            raise ValueError("dedicated synthetic store required")
        for grant in draft_grants:
            if (type(grant) is not registry.WebsiteGrant or grant.operator_binding != OPERATOR
                    or grant.scope not in ("read", "write", "request") or grant.scope in scopes):
                raise ValueError("invalid synthetic grant binding")
            scopes[grant.scope] = grant
        if "read" not in scopes:
            allowed.pop("website", None)
        store = registry.Registry(draft_db, clock=clock, adapter=SyntheticCatalog(approved))

    @app.errorhandler(PermissionError)
    def forbidden(error):
        return "Нет доступа к черновикам.", 403

    @app.after_request
    def headers(response):
        response.headers.update({
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                       "script-src 'self'; form-action 'self'; "
                                       "frame-ancestors 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        })
        return response

    @app.get("/fixture/editor.js")
    def editor():
        if "website" not in allowed or request.query_string:
            abort(404)
        return app.response_class(render_template("editor.js"), mimetype="text/javascript")

    def infra_visible(now):
        if "infrastructure" not in allowed:
            return False
        expires = next(g.expires_at for g in grants if g.domain == "infrastructure")
        return type(now) is int and NOW <= now < expires

    @app.get("/fixture/capacity")
    def capacity():
        if not infra_visible(clock()):
            abort(404)
        choices = {"users": (5, 10, 100, 1000, 10000), "hours": (24, 168), "reserve": (20, 30, 40)}
        selected = dict(users=10000, hours=24, reserve=30)
        if request.query_string:
            if len(request.query_string) > 80 or request.query_string.count(b"&") != 2:
                abort(400)
            if request.args.keys() != choices.keys():
                abort(400)
            for name, options in choices.items():
                values = request.args.getlist(name)
                if len(values) != 1 or values[0] not in map(str, options):
                    abort(400)
                selected[name] = int(values[0])
        rows = []
        for package, size in (("ZIP", 71_201_571), ("EXE", 120_086_875)):
            model = estimate(package=package, size_bytes=size, users=selected["users"],
                             releases_per_month=1, nominal_mbps=100, reserve_pct=selected["reserve"])
            window = model.day if selected["hours"] == 24 else model.week
            rows.append((model, window))
        return render_template("capacity.html", choices=choices, selected=selected,
                               rows=rows, mbit=MBIT)

    @app.get("/fixture/review/<receipt_id>")
    def review(receipt_id):
        if ("website" not in allowed or not store or request.query_string
                or not registry._hex(receipt_id)):
            abort(404)
        expires = next(g.expires_at for g in grants if g.domain == "website")

        def check_website():
            now = clock()
            if type(now) is not int or not NOW <= now < expires:
                abort(403)

        check_website()
        try:
            heads = store.history(scopes["read"], limit=1)
            if not heads or heads[0].receipt_id != receipt_id:
                return "Выбрана устаревшая версия. Откройте текущий черновик.", 409
            document = json.loads(export_review(store, scopes["read"], heads[0]))
        except (ValueError, RuntimeError):
            return "Не удалось подтвердить версию или состав ресурсов. Обновите черновик.", 409
        check_website()
        return render_template("review.html", doc=document, fields=FIELDS)

    @app.get("/fixture/current")
    @app.get("/fixture/versions/<int:number>")
    @app.route("/fixture/", methods=["GET", "POST"])
    def console(number=None):
        if not allowed or request.query_string:
            abort(404)
        visible = allowed.copy()
        health = None
        if "infrastructure" in visible:
            now = clock()
            if infra_visible(now):
                health = _health_rows(health_snapshot, now)
            else:
                visible.pop("infrastructure")
        if not visible:
            abort(404)
        common = dict(allowed=visible, product=PRODUCT, health=health, fields=FIELDS)
        if "website" not in visible:
            if number is not None or request.method == "POST":
                abort(404)
            return render_template("console.html", **common)
        if number is not None and (not store or not 1 <= number <= registry.MAX_HISTORY):
            abort(404)
        if store:
            if not NOW <= clock() < next(g.expires_at for g in grants if g.domain == "website"):
                abort(403)
            history = store.history(scopes["read"], limit=registry.MAX_HISTORY)
        else:
            history = ()
        base = history[0].generation if history else 0
        selected = base if number is None else number
        can_write = False
        if store and "write" in scopes:
            try:
                registry._authorize(scopes["write"], "write", clock())
                can_write = True
            except PermissionError:
                pass
        values, errors, message = SAMPLE.copy(), {}, ""
        action = None
        raced = False
        if request.method == "POST":
            if request.mimetype != "application/x-www-form-urlencoded":
                abort(415)
            keys = set(FIELDS) | {"action", "csrf"}
            action = request.form.get("action")
            if (action not in ("preview", "save") or set(request.form) != keys
                    or any(len(request.form.getlist(k)) != 1 for k in keys)):
                abort(400)
            with lock:
                form = forms.get(request.form["csrf"])
            if (not form or session.get("sid") != form.session_id
                    or request.headers.get("Sec-Fetch-Site") == "cross-site"):
                abort(403)
            if action == "save" and not can_write:
                abort(403)
            selected = form.selected
            values = {k: request.form[k].replace("\r\n", "\n") for k in FIELDS}
            if action == "save":
                if not form.reviewed or tuple(values.items()) != form.reviewed:
                    message = "Текст не совпадает с предпросмотром. Проверьте его заново."
                else:
                    try:
                        store.save(scopes["write"], request_id=form.request_id,
                                   expected_generation=form.base,
                                   draft=dict(texts=dict(form.reviewed), news=[], screens={},
                                              windows_download=None),
                                   previewed_revision=form.revision)
                    except ValueError as exc:
                        if str(exc) not in ("stale head", "history full", "request conflict"):
                            raise
                        raced = True
                    else:
                        return redirect("/fixture/#website", code=303)
            if raced or form.base != base or message:
                if raced:
                    history = store.history(scopes["read"], limit=registry.MAX_HISTORY)
                    base = history[0].generation if history else 0
                if raced or form.base != base:
                    message = ("Черновик изменился в другой вкладке. "
                               "Ваш текст не сохранён. Скопируйте его и откройте текущую версию.")
                latest = store.get_version(scopes["read"], base) if store and base else None
                current = json.loads(latest.canonical)["texts"] if latest else None
                return render_template("console.html", **common, values=values, errors={}, current=current,
                                       history=history, base=base, selected=selected,
                                       conflict=message, stored=store is not None), 409
        elif selected:
            version = store.get_version(scopes["read"], selected)
            if version is None:
                abort(404)
            obj = json.loads(version.canonical)
            if (set(obj["texts"]) != set(FIELDS) or obj["screens"] or obj["news"]
                    or obj["windows_download"] is not None or obj["billing_revision"] != BILLING):
                return render_template("review.html", unsupported=True,
                                       receipt=version.receipt if selected == base else None), 409
            values = obj["texts"]

        def check(texts):
            draft = dict(texts=texts, news=[], screens={}, windows_download=None)
            registry._preview(draft, SyntheticCatalog().catalog())
            return site_content.preview(draft, (), BILLING)

        for key, value in values.items():
            try:
                check({key: value})
            except ValueError:
                errors[key] = ("Введите от 1 до 3000 знаков без разметки, ссылок, путей, "
                               "цен и пробелов по краям.")
        result = None if errors else check(values)
        if result:
            values = result["content"]["texts"]
        sid = session.setdefault("sid", token_hex(32))
        ready = (can_write and action == "preview" and not errors and base < registry.MAX_HISTORY
                 and (not history or result["revision"] != history[0].revision))
        form = Form(sid, base, selected, tuple(values.items()) if ready else (),
                    result["revision"] if ready else "", token_hex(16) if ready else "")
        return render_template("console.html", **common, values=values, result=result,
                               errors=errors, history=history, base=base, selected=selected,
                               stored=store is not None, can_write=can_write, ready=ready,
                               full=base >= registry.MAX_HISTORY, csrf=issue(form),
                               reviewed=action == "preview"), 422 if errors else 200

    return app


def demo(*, draft_db=None, draft_grants=(), clock=lambda: NOW):
    return create_fixture(owner=True, infra=InfraReadPrincipal("infrastructure", "read", True),
                          draft_db=draft_db, draft_grants=draft_grants, clock=clock,
                          grants=tuple(ReadGrant(d, BINDING, True, NOW + 300)
                                       for d in ("product", "infrastructure", "website")))
