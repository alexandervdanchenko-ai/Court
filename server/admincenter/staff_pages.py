"""Private staff dashboard, distinct from the user cabinet."""
from flask import make_response, render_template_string

from .staff import cookie_token, csrf_for

_TEMPLATE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>CourtMonitor | Поддержка</title>
{% if csrf %}<meta name="court-staff-csrf" content="{{ csrf }}">{% endif %}
<link rel="stylesheet" href="/static/account.css"><link rel="stylesheet" href="/static/staff.css"></head>
<body><main class="staff-shell {% if not csrf %}staff-login{% endif %}">
<header class="staff-header"><div><div class="brand">CourtMonitor / Управление</div><h1>Панель поддержки</h1></div>
{% if csrf %}<div><p id="identity"></p><button type="button" id="logout">Выйти</button></div>{% endif %}</header>
<p id="message" role="status" aria-live="polite"></p>
{% if csrf %}
{% if owner %}
<section class="card" id="recent-payments-panel">
<h2>Последние платежи по личным подпискам</h2>
<p>Новые личные платежи принимаются через СБП. Время зачисления берётся из подтверждённого платёжного журнала; проверка старого платежа не считается новым поступлением. Состояние подписки и разрешения ПК показывается на текущий момент.</p>
<p>После подтверждённого зачисления программа выдаёт подписанное разрешение при подключении ПК. Его формирование сервером не подтверждает, что ПК уже получил ответ.</p>
<button type="button" id="refresh-payments">Обновить платежи</button>
<ul id="recent-payments" aria-label="Последние платежи"></ul>
<button type="button" id="next-payments" disabled>Следующая страница</button>
</section>
{% endif %}
<section class="card"><h2>Импорт отчёта из письма</h2>
<p>Выберите только JSON, который пользователь сформировал в CourtMonitor. Аккаунт определяется сервером по одноразовому номеру, не по адресу отправителя. Не загружайте письма целиком, документы или журналы.</p>
<form id="mail-import"><label for="mail-file">JSON-отчёт</label><input id="mail-file" type="file" accept=".json,application/json" required>
<button type="submit">Проверить и импортировать</button></form>
<p id="mail-result" role="status" aria-live="polite"></p></section>
<div class="staff-grid">
<section class="card staff-list"><h2>Пользователи</h2>
<form id="search"><label for="email-search">Точный адрес электронной почты</label>
<input id="email-search" type="email" placeholder="user@example.com">
<button type="submit">Найти</button><button type="button" id="reset-search">Все</button></form>
<ul id="accounts" aria-label="Аккаунты"></ul><button id="next" type="button" disabled>Следующая страница</button></section>
<section class="card staff-detail"><h2>Карточка пользователя</h2>
<p id="placeholder">Выберите пользователя.</p>
<div id="detail" hidden><h3 id="selected-email"></h3><dl id="license"></dl>
<div id="owner-tools" hidden><h3>Управление лицензией</h3><label for="reason">Основание</label>
<select id="reason"><option value="courtesy_extension">Компенсационное продление</option>
<option value="manual_payment_verified">Ручная проверка оплаты</option><option value="pilot_extension">Пилот</option>
<option value="technical_issue">Технический сбой</option><option value="security_review">Проверка безопасности</option>
<option value="nonpayment">Неоплата</option><option value="owner_decision">Решение владельца</option></select>
<label for="days">Количество дней (1–365)</label><input id="days" type="number" min="1" max="365" value="30">
<button id="extend" type="button">Продлить</button><button id="block" type="button">Изменить статус</button></div>
<h3>Устройства и доступ</h3>
<div class="staff-device-grid" aria-label="Типы устройств">
  <section class="staff-device-card" aria-labelledby="device-desktop-title">
    <h4 id="device-desktop-title">Компьютер · 1 место</h4>
    <p id="device-desktop-state" class="device-state" aria-live="polite">Состояние не проверено</p>
    <p id="device-desktop-until"></p>
    <p class="device-note">Подписанное разрешение не подтверждает, что компьютер сейчас в сети. Перенос выполняется из аккаунта пользователя; удалённый отзыв отдельного ПК здесь недоступен.</p>
  </section>
  <section class="staff-device-card" aria-labelledby="device-mobile-title">
    <h4 id="device-mobile-title">Телефоны · отдельный доступ</h4>
    <p id="device-mobile-state" class="device-state" aria-live="polite">Локальные устройства не отображаются на сервере</p>
    <p class="device-note">Телефон не занимает место компьютера. Локальное управление доверенными устройствами предусмотрено на сопряжённом компьютере. Удалённый отзыв телефона в этой панели пока не реализован.</p>
  </section>
</div>
<p id="device-access-checked" class="device-note"></p>
<details class="staff-device-history"><summary>История разрешений Windows</summary><ul id="permits"></ul></details>
<h3>Платежи</h3><ul id="payments"></ul>
<h3>Отчёты об ошибках</h3><div id="reports"></div></div></section>
</div>
<section class="card" id="audit-panel" hidden><h2>Журнал действий владельца и поддержки</h2><ul id="audit"></ul>
<button id="refresh-audit" type="button">Обновить журнал</button></section>
{% else %}
<p>Вход только для сотрудников, добавленных владельцем на сервере.</p>
<form id="login"><label for="email">Электронная почта</label><input id="email" type="email" autocomplete="username" required>
<label for="password">Пароль</label><input id="password" type="password" maxlength="128" autocomplete="current-password" required>
<label for="otp">Код из приложения-аутентификатора</label><input id="otp" type="text" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code" required>
<button type="submit">Войти</button></form>
{% endif %}
<noscript>Для работы панели необходим JavaScript.</noscript>
</main><script src="/static/staff.js" defer></script></body></html>"""


def register_staff_pages(app):
    @app.get("/staff")
    def staff_page():
        raw=cookie_token()
        user=app.config["STAFF"].session(raw) if raw else None
        csrf=csrf_for(raw) if user else ""
        response=make_response(render_template_string(_TEMPLATE,csrf=csrf,
                                                       owner=bool(user and user["role"]=="owner")))
        response.headers.update({
            "Cache-Control":"no-store","Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY"})
        return response
