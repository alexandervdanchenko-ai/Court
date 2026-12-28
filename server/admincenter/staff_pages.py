"""Private staff dashboard, distinct from the user cabinet."""
from flask import make_response, render_template_string, request
from datetime import date
import re

from .staff import cookie_token, csrf_for
from .admin_observation_views import product_release_panel

def _decimal_rub(value):
    """Format the exact decimal string returned by Staff.dashboard_summary."""
    if type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,18})\.[0-9]{2}", value):
        whole, fraction = value.split(".")
        return f"{int(whole):,}".replace(",", " ") + "," + fraction
    return None


_TEMPLATE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>CourtMonitor | Поддержка</title>
{% if csrf %}<meta name="court-staff-csrf" content="{{ csrf }}">{% endif %}
{% if read_only %}<meta name="court-staff-stage" content="read-only">{% endif %}
<link rel="stylesheet" href="/static/account.css"><link rel="stylesheet" href="/static/staff.css"></head>
<body class="staff-view"><main class="staff-shell {% if not csrf %}staff-login{% endif %}">
<header class="staff-header"><div class="staff-brand"><div class="brand">CourtMonitor</div><h1>{% if csrf and owner %}Панель управления{% else %}Панель поддержки{% endif %}</h1></div>
{% if csrf %}<div class="staff-identity"><p id="identity">Служебный сеанс</p><button type="button" class="secondary" id="logout">Выйти</button></div>{% endif %}</header>
<p id="message" role="status" aria-live="polite"></p>{% if summary_error %}<p class="staff-input-error" role="alert">Некорректный период сводки. Откройте панель без фильтра месяца.</p>{% endif %}
{% if csrf %}
<div class="staff-layout">
<aside class="staff-sidebar"><nav aria-label="Разделы панели">
<a href="#staff-overview">Обзор</a>
<a href="#staff-users">Пользователи</a>
{% if owner and release_panel is not none %}<a href="#release-observations">Версии</a>{% endif %}
{% if owner %}<a href="#recent-payments-panel">Платежи</a>{% endif %}
<a href="#support-panel">Поддержка</a>
{% if owner %}<a href="#audit-panel">Журнал</a>{% endif %}
</nav><div class="staff-sidebar-note">Закрытая панель<br>Служебный доступ</div></aside>
<div class="staff-content">
<section class="staff-overview" id="staff-overview" aria-labelledby="overview-title">
<div class="section-title"><div><p class="eyebrow">Рабочее пространство</p><h2 id="overview-title">Обзор</h2></div>
{% if owner and summary is mapping and summary.get('month') %}<div class="staff-month"><label for="summary-month">Период поступлений, UTC</label><div class="actions"><input id="summary-month" type="month" value="{{ summary.get('month') }}"><button type="button" class="secondary" id="summary-apply">Показать</button></div></div>{% endif %}</div>
{% if owner %}
{% macro metric(key, label, note, tone='neutral', money=false) %}
<div class="staff-metric" data-tone="{{ tone }}"><span class="metric-label">{{ label }}</span>
{% set decimal_amount = decimal_rub(summary.get(key)) if money and summary is mapping else none %}
{% if money and summary is mapping and summary.get('confirmed_unrefunded_minor') is integer and summary.get('confirmed_unrefunded_minor') >= 0 %}
{% set minor = summary.get('confirmed_unrefunded_minor') %}
<strong class="metric-value">{{ '{:,}'.format(minor // 100).replace(',', ' ') }}{% if minor % 100 %},{{ '%02d'|format(minor % 100) }}{% endif %} ₽</strong>
{% elif summary is mapping and summary.get(key) is integer and summary.get(key) >= 0 %}
<strong class="metric-value">{{ '{:,}'.format(summary.get(key)).replace(',', ' ') }}{% if money %} ₽{% endif %}</strong>
{% elif decimal_amount %}
<strong class="metric-value">{{ decimal_amount }} ₽</strong>
{% else %}<strong class="metric-missing">Нет сводки</strong>{% endif %}
<span class="metric-note">{{ note }}</span></div>
{% endmacro %}
<div class="staff-metrics" aria-label="Сводка владельца">
{{ metric('total_accounts', 'Пользователи', 'Все личные аккаунты') }}
{{ metric('active_subscription', 'Платный доступ', 'Действующий доступ по журналу лицензий', 'positive') }}
{{ metric('expired', 'Истекли', 'Срок доступа закончился', 'attention') }}
{{ metric('confirmed_unrefunded_rub', 'Зачисления без возвратов', 'По доступному проверенному журналу за месяц (UTC). Платежи с любым возвратом исключены полностью. Ноль не означает нулевую выручку.', 'accent', true) }}
{{ metric('open_reports', 'Обращения', 'Нерешённые отчёты') }}
</div>
{% if summary is mapping %}
<p class="staff-summary-note">Пробный срок: {{ summary.get('trial', 'нет сводки') }} · Бессрочный доступ владельца: {{ summary.get('owner_complimentary', 'нет сводки') }} · Доступ не подтверждён: {{ summary.get('unavailable', 'нет сводки') }} · Заблокированы: {{ summary.get('blocked', 'нет сводки') }} · Сверка: {{ summary.get('review', 'нет сводки') }}. При отсутствии данных отдельных провайдеров итог может быть неполным. Сумма не учитывает комиссии и налоги и не подтверждает выдачу кассового чека.</p>
{% else %}<p class="staff-summary-note">Сводные показатели пока недоступны. Списки ниже работают независимо.</p>{% endif %}
{% else %}<p class="staff-summary-note">Выберите пользователя или импортируйте отчёт. Общие финансовые показатели доступны только владельцу.</p>{% endif %}
</section>
{% if owner and release_panel is not none %}
<section class="card staff-section" id="release-observations"><p class="eyebrow">CourtMonitor</p><h2>Версии и обновления</h2>
{% if not release_panel.available %}<p>Актуальная сводка пока недоступна.</p>
{% elif not release_panel.groups %}<p>Нет наблюдений по выпускам.</p>
{% else %}<p>По наблюдаемым установкам, не по всем подписчикам. Сведения об обновлениях за последние 30 дней; это не подтверждение текущего присутствия устройства в сети.</p>
{% for g in release_panel.groups %}<article><h3>{{ g.platform }} · {{ g.architecture }} · {{ g.channel }} · {{ g.version }}</h3>
<p>Установки: {{ g.fresh_installed }} из {{ g.fresh_observed }} с проверкой за 30 дней ({% if g.fresh_installed_basis_points is none %}нет данных{% else %}{{ '%.2f'|format(g.fresh_installed_basis_points / 100) }}%{% endif %}).</p>
<p>Всего наблюдаемых: {{ g.observed }} · Последняя известная версия совпадает: {{ g.installed }} · Версия неизвестна: {{ g.unknown_version }} · Устаревшие или отсутствующие проверки: {{ g.stale_or_unchecked }}</p>
<p>Текущий выпуск, завершённые попытки за 30 дней: успешно {{ g.success_attempts }} · ошибки {{ g.failed_attempts }} · откаты {{ g.rolled_back_attempts }}</p></article>{% endfor %}
{% endif %}</section>{% endif %}
<div class="staff-grid" id="staff-users">
<section class="card staff-list" aria-labelledby="users-title"><div class="section-title"><div><p class="eyebrow">Реестр</p><h2 id="users-title">Пользователи</h2></div><span id="accounts-count" class="staff-count">Загрузка...</span></div>
<form id="search"><label for="email-search">Точный адрес электронной почты</label>
<input id="email-search" type="email" placeholder="name@example.invalid"><div class="actions">
<button type="submit">Найти</button><button type="button" id="reset-search" class="secondary">Сбросить</button></div></form>
<ul id="accounts" aria-label="Аккаунты"><li class="list-empty">Загрузка пользователей...</li></ul><button id="next" class="secondary" type="button" disabled>Следующая страница</button></section>
<section class="card staff-detail" id="staff-detail-panel" aria-labelledby="detail-title"><p class="eyebrow">Детали</p><h2 id="detail-title">Карточка пользователя</h2>
<p id="placeholder" class="staff-empty">Выберите пользователя в реестре, чтобы увидеть подписку, платежи и обращения.</p>
<div id="detail" hidden><h3 id="selected-email"></h3><dl id="license"></dl>
{% if not read_only %}<div id="owner-tools" hidden><h3>Управление лицензией</h3><label for="reason">Основание</label>
<select id="reason"><option value="courtesy_extension">Компенсационное продление</option>
<option value="manual_payment_verified">Ручная проверка оплаты</option><option value="pilot_extension">Пилот</option>
<option value="technical_issue">Технический сбой</option><option value="security_review">Проверка безопасности</option>
<option value="nonpayment">Неоплата</option><option value="owner_decision">Решение владельца</option></select>
<label for="days">Количество дней (1-365)</label><input id="days" type="number" min="1" max="365" value="30">
<div class="actions"><button id="extend" type="button">Продлить</button><button id="block" class="secondary" type="button">Изменить статус</button></div></div>{% endif %}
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
<h3>Платежи пользователя</h3><ul id="payments"></ul>
<h3>Отчёты об ошибках</h3><div id="reports"></div></div></section>
</div>
{% if owner %}
<section class="card staff-section" id="recent-payments-panel" aria-labelledby="payments-title">
<div class="section-title"><div><p class="eyebrow">Платежи</p><h2 id="payments-title">История платежей</h2></div><button type="button" class="secondary" id="refresh-payments">Обновить</button></div>
<p>Время зачисления берётся из платёжного журнала. Повторная проверка не считается новым поступлением. Кассовый чек здесь не подтверждается. Состояние доступа и разрешения ПК показывается на текущий момент.</p>
<p>После подтверждённого зачисления программа выдаёт подписанное разрешение при подключении ПК. Его формирование сервером не подтверждает, что ПК уже получил ответ.</p>

<ul id="recent-payments" aria-label="Последние платежи"></ul>
<button type="button" id="next-payments" class="secondary" disabled>Следующая страница</button>
</section>
{% endif %}
<section class="card staff-section" id="support-panel" aria-labelledby="support-title"><p class="eyebrow">Поддержка</p>
{% if read_only %}<h2 id="support-title">Просмотр обращений</h2><p>Панель работает только для просмотра. Импорт отчётов и изменение их статуса пока недоступны.</p>
{% else %}<h2 id="support-title">Импорт отчёта из письма</h2>
<p>Выберите только JSON, который пользователь сформировал в CourtMonitor. Аккаунт определяется сервером по одноразовому номеру, не по адресу отправителя. Не загружайте письма целиком, документы или журналы.</p>
<form id="mail-import"><label for="mail-file">JSON-отчёт</label><input id="mail-file" type="file" accept=".json,application/json" required>
<button type="submit">Проверить и импортировать</button></form>
<p id="mail-result" role="status" aria-live="polite"></p>{% endif %}</section>
<section class="card staff-section" id="audit-panel" hidden><p class="eyebrow">Контроль доступа</p><h2>Журнал действий владельца и поддержки</h2><ul id="audit"></ul>
<button id="refresh-audit" class="secondary" type="button">Обновить журнал</button></section>
</div></div>
{% else %}
<section class="card staff-login-card"><p>Вход только для сотрудников, добавленных владельцем на сервере.</p>
<form id="login"><label for="email">Электронная почта</label><input id="email" type="email" autocomplete="username" required>
<label for="password">Пароль</label><input id="password" type="password" maxlength="128" autocomplete="current-password" required>
<label for="otp">Код из приложения-аутентификатора</label><input id="otp" type="text" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code" required>
<button type="submit">Войти</button></form></section>
{% endif %}
<noscript>Для работы панели необходим JavaScript.</noscript>
</main><script src="/static/staff.js" defer></script></body></html>"""


def _valid_month(value):
    """Only a real UTC calendar month, no free-form query interpolation."""
    if type(value) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}",value):
        return False
    try:
        date(int(value[:4]),int(value[5:]),1)
    except ValueError:
        return False
    return True


def register_staff_pages(app):
    @app.get("/staff")
    def staff_page():
        # Identity, owner role and summary share one read snapshot.
        with app.config["STAFF"]._read_snapshot():
            return render_staff_page()

    def render_staff_page():
        raw=cookie_token()
        user=app.config["STAFF"].session(raw) if raw else None
        csrf=csrf_for(raw) if user else ""
        owner=bool(user and user["role"]=="owner")
        summary=None
        status=200
        if owner:
            values=request.args.getlist("month")
            month=values[0] if len(values)==1 else None
            if (set(request.args)-{"month"} or len(values)>1
                    or (month is not None and not _valid_month(month))):
                status=400
            else:
                get_summary=getattr(app.config["STAFF"],"dashboard_summary",None)
                if callable(get_summary):
                    try:
                        summary=get_summary(user,month)
                    except (ValueError, PermissionError):
                        status=400
        release_panel=product_release_panel(user,stage=app.config.get("COURTMON_STAFF_STAGE"),projection=app.config.get("COURTMON_PRODUCT_RELEASE_PROJECTION"),now=app.config["STAFF"].now()) if owner and status==200 else None
        response=make_response(render_template_string(_TEMPLATE,decimal_rub=_decimal_rub,csrf=csrf,owner=owner,release_panel=release_panel,
                                                       summary=summary,summary_error=status==400,
                                                       read_only=app.config.get("COURTMON_STAFF_STAGE")=="read-only"),status)
        response.headers.update({
            "Cache-Control":"no-store","Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY"})
        return response
