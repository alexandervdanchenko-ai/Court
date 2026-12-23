"""Инструмент администратора (владельца) для админ-центра.

Работает напрямую с базой админ-центра (sqlite). Позволяет выпускать ключи активации, продлевать подписку,
менять статус фирмы, смотреть установки и журналы диагностики, вычислять подпись webhook для теста оплаты.
Запуск: python admin_tool.py <команда> [аргументы]. Команда без аргументов печатает подсказку.
"""
import argparse
import hashlib
import hmac
import json
import os
import sys

from admincenter import keys as KEYS
from admincenter.storage import Storage

DB_PATH = os.environ.get("ADMINCENTER_DB", "admincenter.db")


def _store():
    return Storage(DB_PATH)


def _paylink(st, firm_id, base_url=None):
    token = st.ensure_pay_token(firm_id)
    if not token:
        sys.exit(f"Фирма id={firm_id} не найдена")
    base = (base_url or os.environ.get("PUBLIC_BASE_URL") or "http://127.0.0.1:8000").rstrip("/")
    return f"{base}/pay/{token}"


def cmd_new_firm(args):
    st = _store()
    blocks = [b.strip() for b in (args.blocks or "").split(",") if b.strip()]
    firm_id = st.create_firm(args.name, blocks=blocks or None, seats=args.seats, days=args.days,
                             lock_mode=args.lock_mode, period_days=args.period_days, price=args.price)
    key = st.issue_key(firm_id)
    firm = st.firm(firm_id)
    tariff = json.loads(firm["tariff"])
    print(f"Фирма создана: id={firm_id}, «{args.name}»")
    print(f"Тариф: блоки={blocks or 'все'}, рабочих мест={args.seats}, "
          f"период={tariff['period_days']} дн., цена={tariff.get('price') or 'не задана'}; "
          f"оплачено до {firm['paid_until']} (UTC)")
    print(f"Режим блокировки при неоплате: {firm['lock_mode']} "
          f"({'полная' if firm['lock_mode'] == 'hard' else 'только фоновые функции'})")
    print(f"Ключ активации (выдать фирме):\n{key}")
    print(f"Ссылка оплаты (выдать фирме):\n{_paylink(st, firm_id, getattr(args, 'base_url', None))}")


def cmd_paylink(args):
    print(_paylink(_store(), args.firm_id, args.base_url))


def cmd_issue_key(args):
    st = _store()
    if not st.firm(args.firm_id):
        sys.exit(f"Фирма id={args.firm_id} не найдена")
    print(st.issue_key(args.firm_id))


def cmd_revoke_key(args):
    _store().revoke_key(args.key)
    print("Ключ отозван")


def cmd_extend(args):
    st = _store()
    new = st.extend(args.firm_id, args.days)
    if new is None:
        sys.exit(f"Фирма id={args.firm_id} не найдена")
    print(f"Подписка продлена, оплачено до {new} (UTC)")


def cmd_status(args):
    st = _store()
    st.set_status(args.firm_id, args.value)
    print(f"Статус фирмы id={args.firm_id}: {args.value}")


def cmd_lock_mode(args):
    st = _store()
    if not st.firm(args.firm_id):
        sys.exit(f"Фирма id={args.firm_id} не найдена")
    st.set_lock_mode(args.firm_id, args.value)
    print(f"Режим блокировки фирмы id={args.firm_id}: {args.value} "
          f"({'полная' if args.value == 'hard' else 'только фоновые функции'})")


def cmd_autorenew(args):
    st = _store()
    if not st.firm(args.firm_id):
        sys.exit(f"Фирма id={args.firm_id} не найдена")
    try:
        st.set_auto_renew(args.firm_id, args.value == "on")
    except ValueError as ex:
        sys.exit(str(ex))
    firm = st.firm(args.firm_id)
    print(f"Автопродление фирмы id={args.firm_id}: {'включено' if firm['auto_renew'] else 'отключено'}; "
          f"способ оплаты: {'сохранён' if firm['saved_payment_method_id'] else 'не сохранён'}")


def cmd_firms(args):
    for f in _store().firms():
        tariff = json.loads(f["tariff"] or "{}")
        print(f"id={f['id']} «{f['name']}» статус={f['status']} до={f['paid_until']} "
              f"блокировка={f.get('lock_mode', 'soft')} период={tariff.get('period_days', 30)} дн. "
              f"цена={tariff.get('price') or 'не задана'} тариф={f['tariff']} "
              f"автопродление={'вкл' if f.get('auto_renew') else 'выкл'} "
              f"способ={'сохранён' if f.get('saved_payment_method_id') else 'нет'} "
              f"неудач={f.get('renew_fail_count', 0)} "
              f"ссылка оплаты: доступна (напечатать: paylink {f['id']})")


def cmd_installs(args):
    st = _store()
    roles = st.get_roles(args.firm_id) or {}
    backup = roles.get("backup") or []
    for i in st.installations(args.firm_id):
        if i["install_id"] == roles.get("primary"):
            role = "primary"
        elif i["install_id"] in backup:
            role = f"резерв {backup.index(i['install_id']) + 1}"
        elif i["install_id"] == roles.get("worker"):
            role = "server-worker"
        else:
            role = "без назначенной роли"
        print(f"{i['install_id']} {role}, активир.={i['activated_at']} последний раз={i['last_seen']} "
              f"машина={i['machine_info']}")
    print(f"Использовано рабочих мест: {st.seats_used(args.firm_id)}")


def cmd_primary(args):
    st = _store()
    backup = [x.strip() for x in (args.backup or "").split(",") if x.strip()]
    try:
        st.set_primary(args.firm_id, args.install_id, backup, worker=args.worker or None)
    except ValueError as ex:
        sys.exit(str(ex))
    print(f"Ведущий узел фирмы id={args.firm_id}: {args.install_id}")
    print("Резерв по порядку: " + (", ".join(backup) if backup else "не назначен"))
    print("Server-worker: " + (args.worker or "не назначен"))


def cmd_primary_clear(args):
    st = _store()
    try:
        removed = st.clear_primary(args.firm_id)
    except ValueError as ex:
        sys.exit(str(ex))
    if removed:
        print(f"Назначение ведущего узла и резерва фирмы id={args.firm_id} снято")
    else:
        print(f"Назначение ведущего узла фирмы id={args.firm_id} уже отсутствует")


def cmd_logs(args):
    for r in _store().diag_logs(args.firm_id, args.limit):
        print(f"[{r['received_at']}] firm={r['firm_id']} install={r['install_id']} v={r['app_version']} "
              f"{r['kind']}: {r['message'][:200]}")


def cmd_reconcile(args):
    from admincenter.reconciliation import reconcile_batch
    print(json.dumps(reconcile_batch(_store(), limit=args.limit), ensure_ascii=False))


def cmd_payment_reviews(args):
    rows = _store().conn.execute("SELECT * FROM payment_review_holds WHERE resolved_at IS NULL ORDER BY created_at")
    for row in rows:
        print(f"order={row['order_id']} firm={row['firm_id']} refund={row['refunded_amount']} RUB, {row['updated_at']}")


def cmd_resolve_payment_review(args):
    if not _store().resolve_payment_review(args.order_id, args.note):
        sys.exit("Открытая сверка не найдена.")
    print("Сверка отмечена завершённой. Срок и ручной статус подписки не изменены.")


def cmd_pubkey(args):
    sys.stdout.buffer.write(KEYS.public_pem())


def cmd_sign_webhook(args):
    """Подпись тела webhook тем же общим секретом - для проверки приёма оплаты вручную."""
    secret = (args.secret or os.environ.get("WEBHOOK_SECRET", "")).encode("utf-8")
    body = sys.stdin.read().encode("utf-8") if args.body == "-" else args.body.encode("utf-8")
    print(hmac.new(secret, body, hashlib.sha256).hexdigest())


def _support():
    from admincenter.accounts import Accounts
    from admincenter.support_reports import Reports
    return Reports(Accounts(_store()))


def cmd_support_import(args):
    # JSON is read only after the operator has selected the attachment.
    # Never accept an address or account ID from the email.
    raw = sys.stdin.buffer.read(16385)
    if len(raw) > 16384:
        sys.exit("Отчёт слишком велик.")
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, dict) or set(envelope) != {"ticket", "report"}:
            raise ValueError()
        result = _support().import_mail(envelope["ticket"], envelope["report"])
    except (ValueError, TypeError):
        sys.exit("Некорректный отчёт или номер обращения.")
    print(json.dumps({"report_id":result["report_id"],"status":result["status"]},ensure_ascii=False))


def cmd_support_prune(args):
    print(json.dumps(_support().prune(),ensure_ascii=False))


def _staff():
    from admincenter.staff import Staff
    reports = _support()
    return Staff(reports.service,reports)


def cmd_staff_create(args):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.exit("Запустите команду в защищённом интерактивном терминале.")
    import getpass
    import sqlite3
    password = getpass.getpass("Пароль сотрудника: ")
    repeat = getpass.getpass("Повторите пароль: ")
    if password != repeat:
        sys.exit("Пароли не совпадают.")
    try:
        seed = _staff().create_staff(args.email,password,args.role)
    except (ValueError,sqlite3.IntegrityError):
        sys.exit("Некорректные данные или сотрудник уже существует.")
    print("Сотрудник создан. Добавьте этот одноразово отображаемый секрет TOTP в приложение-аутентификатор:")
    print(seed)
    print("Не записывайте секрет в логи или переписку.")


def cmd_staff_password(args):
    import getpass
    password = getpass.getpass("Новый пароль сотрудника: ")
    repeat = getpass.getpass("Повторите пароль: ")
    if password != repeat:
        sys.exit("Пароли не совпадают.")
    try:
        _staff().reset_staff_password(args.email,password)
    except ValueError:
        sys.exit("Некорректный пароль или сотрудник не найден.")
    print("Пароль изменён, прежние сессии отозваны.")


def cmd_staff_mfa_reset(args):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.exit("Запустите команду в защищённом интерактивном терминале.")
    try:
        seed = _staff().reset_staff_mfa(args.email)
    except ValueError:
        sys.exit("Сотрудник не найден или ключ защиты второго фактора не настроен.")
    print("Старый второй фактор и сессии отозваны. Введите новый секрет TOTP в приложение-аутентификатор:")
    print(seed)
    print("Не записывайте секрет в логи или переписку.")


def cmd_staff_disable(args):
    try:
        _staff().disable_staff(args.email)
    except ValueError:
        sys.exit("Сотрудник не найден.")
    print("Доступ сотрудника отключён.")


def main():
    p = argparse.ArgumentParser(description="Админ-центр: инструмент владельца")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("new-firm", help="создать фирму и выпустить ключ активации")
    s.add_argument("name"); s.add_argument("--seats", type=int, default=1)
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--period-days", type=int, default=30, help="период продления по оплате, дней")
    s.add_argument("--price", help="ожидаемая сумма оплаты, например 1990.00")
    s.add_argument("--blocks", default="", help="разрешённые блоки через запятую (пусто - все)")
    s.add_argument("--lock-mode", choices=["soft", "hard"], default="hard",
                   help="режим при неоплате: hard - полная блокировка (по умолчанию), soft - только фоновые функции")
    s.add_argument("--base-url", help="публичный адрес сервиса для печати ссылки оплаты")
    s.set_defaults(func=cmd_new_firm)

    s = sub.add_parser("paylink", help="напечатать ссылку оплаты фирмы")
    s.add_argument("firm_id", type=int)
    s.add_argument("--base-url", help="публичный адрес сервиса (или переменная PUBLIC_BASE_URL)")
    s.set_defaults(func=cmd_paylink)

    s = sub.add_parser("issue-key", help="выпустить ещё один ключ активации для фирмы")
    s.add_argument("firm_id", type=int); s.set_defaults(func=cmd_issue_key)

    s = sub.add_parser("revoke-key", help="отозвать ключ"); s.add_argument("key"); s.set_defaults(func=cmd_revoke_key)

    s = sub.add_parser("extend", help="продлить подписку")
    s.add_argument("firm_id", type=int); s.add_argument("days", type=int); s.set_defaults(func=cmd_extend)

    s = sub.add_parser("status", help="сменить статус фирмы (active/blocked)")
    s.add_argument("firm_id", type=int); s.add_argument("value", choices=["active", "blocked"])
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("lock-mode", help="режим блокировки при неоплате (hard - полная / soft - мягкая)")
    s.add_argument("firm_id", type=int); s.add_argument("value", choices=["soft", "hard"])
    s.set_defaults(func=cmd_lock_mode)

    s = sub.add_parser("autorenew", help="включить или отключить автопродление фирмы")
    s.add_argument("firm_id", type=int); s.add_argument("value", choices=["on", "off"])
    s.set_defaults(func=cmd_autorenew)

    s = sub.add_parser("firms", help="список фирм"); s.set_defaults(func=cmd_firms)

    s = sub.add_parser("installs", help="установки (рабочие места) и назначенные роли фирмы")
    s.add_argument("firm_id", type=int); s.set_defaults(func=cmd_installs)

    s = sub.add_parser("primary", help="назначить ведущий узел, упорядоченный резерв и необязательный server-worker")
    s.add_argument("firm_id", type=int); s.add_argument("install_id")
    s.add_argument("--backup", default="", help="резервные install_id через запятую, в порядке переключения")
    s.add_argument("--worker", default="", help="install_id единственного server-worker; без опции назначение снимается")
    s.set_defaults(func=cmd_primary)

    s = sub.add_parser("primary-clear", help="снять назначение ведущего узла и всего резерва")
    s.add_argument("firm_id", type=int)
    s.set_defaults(func=cmd_primary_clear)

    s = sub.add_parser("logs", help="журналы диагностики")
    s.add_argument("--firm-id", type=int, dest="firm_id", default=None)
    s.add_argument("--limit", type=int, default=50); s.set_defaults(func=cmd_logs)

    s = sub.add_parser("reconcile", help="сверка известных платежей через API, без списаний")
    s.add_argument("--limit", type=int, default=50); s.set_defaults(func=cmd_reconcile)
    s = sub.add_parser("payment-reviews", help="открытые сверки возвратов"); s.set_defaults(func=cmd_payment_reviews)
    s = sub.add_parser("resolve-payment-review", help="закрыть сверку после проверки права на оставшийся срок")
    s.add_argument("order_id"); s.add_argument("--note", required=True); s.set_defaults(func=cmd_resolve_payment_review)

    s = sub.add_parser("support-import", help="импорт проверенного JSON-отчёта из stdin")
    s.set_defaults(func=cmd_support_import)
    s = sub.add_parser("support-prune", help="удалить просроченные отчёты и почтовые номера")
    s.set_defaults(func=cmd_support_prune)

    s = sub.add_parser("staff-create", help="создать сотрудника через интерактивный ввод пароля")
    s.add_argument("email"); s.add_argument("--role",choices=("owner","support"),required=True)
    s.set_defaults(func=cmd_staff_create)
    s = sub.add_parser("staff-password", help="сменить пароль сотрудника и отозвать сессии")
    s.add_argument("email"); s.set_defaults(func=cmd_staff_password)
    s = sub.add_parser("staff-mfa-reset", help="сменить второй фактор сотрудника и завершить сессии")
    s.add_argument("email"); s.set_defaults(func=cmd_staff_mfa_reset)
    s = sub.add_parser("staff-disable", help="отозвать доступ сотрудника и его сессии")
    s.add_argument("email"); s.set_defaults(func=cmd_staff_disable)

    s = sub.add_parser("pubkey", help="печать открытого ключа для генерации конфигурации клиента"); s.set_defaults(func=cmd_pubkey)

    s = sub.add_parser("sign-webhook", help="подпись тела webhook для теста оплаты")
    s.add_argument("body", help="тело запроса JSON или '-' для чтения из stdin")
    s.add_argument("--secret", default=""); s.set_defaults(func=cmd_sign_webhook)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
