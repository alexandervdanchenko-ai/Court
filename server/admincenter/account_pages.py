"""One-time email confirmation and password reset pages (no tracking or external assets)."""
from flask import make_response, render_template_string

_TEMPLATE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="court-registration-mode" content="{{ registration_mode }}">
<title>{{ title }} | CourtMonitor</title><link rel="stylesheet" href="/static/account.css?registration=2"></head>
<body><main class="shell"><div class="brand">CourtMonitor</div>
<h1>{{ title }}</h1><p>Создайте пароль из 12-128 символов. Ссылка действует 30 минут и используется один раз.</p>
<form id="challenge"><label for="password">Новый пароль</label>
<input id="password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required>
{% if registration_mode == "ordinary-contract-v2" %}{{ policy_panel | safe }}{% endif %}
<button id="submit" type="submit"{% if registration_mode == "ordinary-contract-v2" %} disabled{% endif %}>Сохранить пароль</button></form>
<p id="message" role="status" aria-live="polite"></p><p><a href="/account">Личный кабинет</a></p><noscript>Для подтверждения необходим JavaScript.</noscript>
</main><script src="/static/account_challenge.js?registration=2" defer></script></body></html>"""


# Static markup only; reviewed document bytes are fetched separately and
# rendered as text by the browser. Never interpolate policy text into HTML.
_POLICY_PANEL = """<fieldset id="registration-policy" hidden><legend>Документы регистрации</legend>
<p id="policy-status" role="status" aria-live="polite"></p>
<details open><summary>Условия бесплатной регистрации</summary><pre id="policy-terms" tabindex="0"></pre></details>
<label><input id="accept-terms" type="checkbox" disabled> Принимаю условия бесплатной регистрации</label>
<details open><summary>Политика обработки персональных данных</summary><pre id="policy-privacy-notice" tabindex="0"></pre></details>
<label><input id="acknowledge-privacy-notice" type="checkbox" disabled> Ознакомился с политикой обработки персональных данных</label>
<button id="refresh-policy" type="button" class="secondary">Обновить документы</button></fieldset>"""

def register_account_pages(app):
    from .web_auth import browser_token, csrf_for

    def stage_available(name):
        available = app.config.get(name)
        try:
            return callable(available) and available() is True
        except Exception:
            return False

    def registration_mode():
        # An owner-only stage is never promoted by page rendering or API flags.
        if app.config.get("COURTMON_ACCOUNT_STAGE") == "read-only":
            if (stage_available("COURTMON_ORDINARY_INVITE_AVAILABLE")
                    or stage_available("COURTMON_ORDINARY_PUBLIC_AVAILABLE")):
                return "ordinary-contract-v2"
            return "owner"
        preview = getattr(app.config.get("ACCOUNTS"), "registration_policy_preview", None)
        try:
            p = preview() if callable(preview) else None
            if (isinstance(p, dict) and set(p) == {"contract", "terms", "privacy_notice"}
                    and p.get("contract") == "courtmon-registration/2"):
                return "ordinary-contract-v2"
        except Exception:
            pass
        return "disabled"

    @app.get("/account")
    def cabinet_page():
        raw = browser_token()
        csrf = csrf_for(raw) if raw and app.config["ACCOUNTS"].session(raw) else ""
        stage_read_only = app.config.get("COURTMON_ACCOUNT_STAGE") == "read-only"
        stage_mail = app.config.get("COURTMON_ACCOUNT_STAGE_MAIL") is True
        # Display only; registration authority remains exclusively in the stage gate.
        stage_registration = False
        available = app.config.get("COURTMON_REGISTRATION_AVAILABLE",
                                   app.config.get("COURTMON_OWNER_ENROLLMENT_AVAILABLE"))
        if stage_read_only and stage_mail and callable(available):
            try:
                stage_registration = available() is True
            except Exception:
                stage_registration = False
        response = make_response(render_template_string(_CABINET, csrf=csrf,
            stage_read_only=stage_read_only, stage_mail=stage_mail,
            stage_registration=stage_registration, stage_public_registration=stage_read_only and stage_mail and
            stage_registration and stage_available("COURTMON_ORDINARY_PUBLIC_AVAILABLE"), registration_mode=registration_mode(),
            policy_panel=_POLICY_PANEL))
        response.headers.update({
            "Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options":"nosniff", "X-Frame-Options":"DENY",
        })
        return response

    def page(title, mode):
        response = make_response(render_template_string(_TEMPLATE, title=title,
            registration_mode=mode, policy_panel=_POLICY_PANEL))
        response.headers.update({
            "Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options":"nosniff", "X-Frame-Options":"DENY",
        })
        return response

    @app.get("/account/verify")
    def verify_page():
        return page("Подтверждение электронной почты", registration_mode())

    @app.get("/account/reset")
    def reset_page():
        return page("Восстановление пароля", "reset")

_CABINET = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
{% if csrf %}<meta name="court-csrf" content="{{ csrf }}">{% endif %}
<meta name="court-registration-mode" content="{{ registration_mode }}">
{% if stage_read_only %}<meta name="court-account-stage" content="read-only">
<meta name="court-registration" content="{{ 'enabled' if stage_registration else 'disabled' }}">
<meta name="court-reset" content="{{ 'enabled' if stage_mail else 'disabled' }}">{% endif %}
<title>Личный кабинет | CourtMonitor</title><link rel="stylesheet" href="/static/account.css?registration=2"></head>
<body class="account-view"><main class="shell account-shell"><header class="account-header"><div><div class="brand">CourtMonitor</div><h1>Личный кабинет</h1><p class="subtitle">Подписка, учётная запись и поддержка</p></div>{% if csrf %}<div class="account-header-actions"><details class="section-menu" id="sections-menu"><summary>Разделы</summary>
<nav aria-label="Разделы личного кабинета"><a href="#section-subscription">Подписка и доступ</a>
<a href="#section-renewal">Продление подписки</a>
<a href="#section-history">История платежей</a><a href="#section-support">Поддержка</a>
<a href="#section-devices">Устройства и сеансы</a></nav></details>
<button type="button" class="secondary" id="logout">Выйти</button></div>{% endif %}</header>
<p id="message" role="status" aria-live="polite"></p>
{% if csrf %}
<section id="cabinet" class="account-grid" aria-label="Подписка">
<div class="card subscription-card"><h2 id="section-subscription" tabindex="-1">Подписка и доступ</h2><p class="account-email" id="email"></p>
<dl><dt>Статус</dt><dd id="status" class="status-value" data-state="loading">Загрузка...</dd>
<dt>Действует до</dt><dd id="until"></dd>
<dt>Пробный период до</dt><dd id="trial"></dd>
<dt>Стоимость продления</dt><dd id="price"></dd>
<dt>Количество дел</dt><dd>Без ограничений</dd></dl></div>
<div class="card renewal-card"><h2 id="section-renewal" tabindex="-1">Продление подписки</h2>
<p>7 дней бесплатно без банковской карты. Далее продление вручную через СБП, без сохранения способа оплаты и автоматических списаний. Новая цена действует только для будущего периода после вашего подтверждения; уже оплаченный период не пересчитывается.{% if stage_read_only %} Оформление и сверка платежей пока недоступны.{% endif %}</p>
<p id="payment-note"></p>
<div class="actions"><button type="button" id="pay" disabled>{{ "Оплата недоступна" if stage_read_only else "Оплатить по СБП" }}</button>
<button type="button" class="secondary" id="reconcile" disabled>{{ "Сверка недоступна" if stage_read_only else "Проверить оплату" }}</button></div></div>
<div class="card auto-card" id="previous-renewal" hidden><h2>Прежнее согласие</h2><p id="renew-status"></p>
<button type="button" class="secondary" id="renew" disabled>Отключить прежнее автопродление</button></div>
<div class="card history-card"><h2 id="section-history" tabindex="-1">История платежей</h2><ul id="orders" aria-label="Заказы"></ul></div>
<div class="card support-card"><h2 id="section-support" tabindex="-1">Обращения в поддержку</h2><ul id="support-reports" aria-label="Обращения"></ul>
<p id="support-note"></p><button type="button" class="secondary" id="support-refresh">Обновить обращения</button>
<details class="support-draft" id="support-draft-panel"><summary class="secondary">Подготовить обращение в поддержку</summary>
<p id="support-draft-note">Это локальный черновик. CourtMonitor не отправляет и не сохраняет этот текст. Данные аккаунта и диагностика не добавляются автоматически.</p>
<label for="support-draft">Описание проблемы</label><textarea id="support-draft" rows="5" maxlength="2000" autocomplete="off" spellcheck="false" aria-describedby="support-draft-note" placeholder="Опишите проблему и действия, после которых она возникла."></textarea>
<p>Не указывайте пароли, данные судебных дел и документы. При необходимости выделите и скопируйте текст перед закрытием страницы. Подготовка технического отчёта с отдельным подтверждением отправки доступна в настольной программе.</p></details></div>
<div class="card device-card"><h2 id="section-devices" tabindex="-1">Устройства и сеансы</h2><p>Один активный ПК по личной подписке. Управление подключением в настольной программе.</p><p>Выход из веб-кабинета завершает только сеанс браузера.</p></div>
</section>
{% else %}
<section class="card auth-card"><h2>Учётная запись</h2><p>{% if stage_read_only %}Войдите по электронной почте и паролю. {% if stage_public_registration %}Доступна бесплатная регистрация с подтверждением электронной почты.{% elif stage_registration %}Регистрация доступна только по приглашению.{% else %}Регистрация новых пользователей пока недоступна.{% endif %}{% if not stage_mail %} Восстановление пароля пока недоступно.{% endif %}{% elif registration_mode == "ordinary-contract-v2" %}Войдите по электронной почте и паролю или ознакомьтесь с документами для регистрации.{% else %}Войдите по электронной почте и паролю. Регистрация новых пользователей пока недоступна.{% endif %}</p>
<form id="login"><label for="email">Электронная почта</label>
<input id="email" type="email" autocomplete="username" required maxlength="254">
<label for="password">Пароль</label><input id="password" type="password" autocomplete="current-password" maxlength="128" required>
<button type="submit" id="enter">Войти</button>
</form>
<div class="actions"><button type="button" class="secondary" id="register"{% if (stage_read_only and not stage_registration) or registration_mode == "disabled" %} disabled{% else %} aria-describedby="registration-hint"{% endif %}>Регистрация</button>
<button type="button" class="secondary" id="reset"{% if stage_read_only and not stage_mail %} disabled{% endif %}>Забыли пароль?</button></div>{% if registration_mode == "ordinary-contract-v2" %}
<p id="registration-hint">Откройте документы, отдельно подтвердите их и запросите письмо на свою электронную почту. Пароль зададите по ссылке из письма.</p>{{ policy_panel | safe }}{% elif stage_registration %}
<p id="registration-hint">Для регистрации введите только электронную почту, нажмите «Регистрация» и дождитесь сообщения на этой странице. Пароль зададите по ссылке из письма.</p>{% endif %}</section>
{% endif %}
<noscript>Для личного кабинета необходим JavaScript.</noscript>
</main>{% if registration_mode == "ordinary-contract-v2" and not csrf %}<script src="/static/account_challenge.js?registration=2" defer></script>{% endif %}<script src="/static/account_cabinet.js?registration=2" defer></script></body></html>"""
