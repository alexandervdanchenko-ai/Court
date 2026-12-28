"""Offline WSGI exercise. Use test_client only. No sessions or production adapters."""
from hashlib import sha256

from flask import Flask, abort, render_template, request

from admincenter import site_content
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
RESOURCES = ("Процессор", "Память", "Диск", "Резервная копия")


def create_fixture(*, grants=(), owner=False, infra=None):
    """Inputs come exclusively from the test harness, never the request."""
    app = Flask(__name__, template_folder=".", static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 32768
    rows = navigation(enabled=True, operator_binding=BINDING, grants=grants,
                      observations=(Observation("product", "attention", NOW),
                                    Observation("infrastructure", "unavailable", NOW)),
                      now=NOW)
    allowed = {domain: LABELS[state] for domain, _, state, _ in rows or ()
               if state != "locked"}
    if owner is not True:
        allowed.pop("product", None)
    if not (type(infra) is InfraReadPrincipal and infra.domain == "infrastructure"
            and infra.permission == "read" and infra.mfa_verified is True):
        allowed.pop("infrastructure", None)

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
        if "website" not in allowed:
            abort(404)
        return app.response_class(render_template("editor.js"), mimetype="text/javascript")

    @app.route("/fixture/", methods=["GET", "POST"])
    def console():
        if not allowed or request.query_string:
            abort(404)
        values, result, errors = SAMPLE.copy(), None, {}
        if request.method == "POST":
            if "website" not in allowed:
                abort(404)
            if request.mimetype != "application/x-www-form-urlencoded":
                abort(415)
            keys = set(FIELDS) | {"action"}
            if (set(request.form) != keys or any(len(request.form.getlist(k)) != 1 for k in keys)
                    or request.form["action"] != "preview"):
                abort(400)
            values = {k: request.form[k].replace("\r\n", "\n") for k in FIELDS}
        if "website" in allowed:
            def check(texts):
                draft = dict(texts=texts, news=[], screens={}, windows_download=None)
                return site_content.preview(draft, (), BILLING)

            for key, value in values.items():
                try:
                    check({key: value})
                except ValueError:
                    errors[key] = "Введите от 1 до 3000 знаков без разметки, ссылок, цен и пробелов по краям."
            if not errors:
                result = check(values)
                values = result["content"]["texts"]
        return render_template("console.html", allowed=allowed, fields=FIELDS,
                               values=values, result=result, errors=errors,
                               product=PRODUCT, resources=RESOURCES), 422 if errors else 200

    return app


def demo():
    return create_fixture(owner=True, infra=InfraReadPrincipal("infrastructure", "read", True),
                          grants=tuple(ReadGrant(d, BINDING, True, NOW + 1)
                                       for d in ("product", "infrastructure", "website")))
