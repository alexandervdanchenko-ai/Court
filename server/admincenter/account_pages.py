"""One-time email confirmation and password reset pages (no tracking or external assets)."""
from flask import make_response, render_template_string

_TEMPLATE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} | CourtMonitor</title><link rel="stylesheet" href="/static/account.css"></head>
<body><main class="shell"><div class="brand">CourtMonitor</div>
<h1>{{ title }}</h1><p>Создайте пароль из 12-128 символов. Ссылка действует 30 минут и используется один раз.</p>
<form id="challenge"><label for="password">Новый пароль</label>
<input id="password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required>
<button id="submit" type="submit">Сохранить пароль</button></form>
<p id="message" role="status" aria-live="polite"></p><noscript>Для подтверждения необходим JavaScript.</noscript>
</main><script src="/static/account_challenge.js" defer></script></body></html>"""


def register_account_pages(app):
    def page(title):
        response = make_response(render_template_string(_TEMPLATE, title=title))
        response.headers.update({
            "Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options":"nosniff", "X-Frame-Options":"DENY",
        })
        return response

    @app.get("/account/verify")
    def verify_page():
        return page("Подтверждение электронной почты")

    @app.get("/account/reset")
    def reset_page():
        return page("Восстановление пароля")
