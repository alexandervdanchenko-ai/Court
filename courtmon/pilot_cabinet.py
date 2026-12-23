"""Pilot-only visible simulated payment; ordinary signed server reconciliation remains authoritative."""
import uuid


def checkout(db, order_id):
    from . import license as lic
    from .build_config import LOCAL_PILOT_BUILD
    if not LOCAL_PILOT_BUILD:
        raise ValueError("Тестовая оплата доступна только локальной тестовой сборке.")
    token = lic._secure_account_token(db)
    if not token:
        return False, "Войдите в тестовый аккаунт."
    if str(uuid.UUID(order_id)) != order_id or uuid.UUID(order_id).version != 4:
        raise ValueError("Некорректный номер тестовой оплаты.")
    status, payload = lic._account_post(db, "/api/pilot/desktop/checkout",
                                        {"install_id": lic.install_id(db), "order_id": order_id, "confirm": True},
                                        token=token)
    if status != 200 or payload.get("simulation") is not True or payload.get("ok") is not True:
        return False, "Тестовый сервер не принял симуляцию оплаты. Деньги не списываются."
    if payload.get("state") not in ("pending", "credited"):
        return False, "Неизвестный статус тестовой оплаты."
    # Never trust simulation endpoint to grant access; real signed lease flow only.
    ok, msg = lic.desktop_payment_check(db)
    return ok, "ТЕСТОВАЯ ОПЛАТА, деньги не списаны. " + msg


def open_cabinet(form):
    from PySide6.QtWidgets import QMessageBox
    from . import license as lic, ui_jobs
    from .build_config import LOCAL_PILOT_BUILD
    if not LOCAL_PILOT_BUILD or form._payment_busy:
        return
    if not lic._secure_account_token(form.db):
        form.result.setText("Локальный тест: сначала войдите в тестовый аккаунт.")
        return
    answer = QMessageBox.question(form, "Личный кабинет — локальный тест",
        "ТЕСТОВАЯ ОПЛАТА\nПодписка 999 ₽ / 30 дней.\n\n"
        "Проверка сценария СБП: QR/банк недоступны, реальные деньги не списываются. "
        "Сервер создаст только локальный тестовый платёж.\n\nСимулировать оплату?",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    if answer != QMessageBox.Yes:
        return
    form._payment_busy = True
    form.b_refresh.setEnabled(False)
    form.b_cabinet.setEnabled(False)
    form.result.setText("Симуляция оплаты и проверка подписанной лицензии…")
    pending = form.db.get_setting("local_pilot_payment_attempt", "")
    if not pending:
        pending = str(uuid.uuid4())
        form.db.set_setting("local_pilot_payment_attempt", pending)
    path = form.db.path

    def run():
        from .db import Database
        db = None
        try:
            db = Database(path)
            ok, msg = checkout(db, pending)
            # A network error or pending state retains the exact order for retry.
            # Only actual confirmed reconciliation permits a new test order.
            if ok and "Платёж подтверждён сервером." in msg:
                db.set_setting("local_pilot_payment_attempt", "")
        except Exception:
            ok, msg = False, "Симуляция не завершена. Повторите проверку, деньги не списаны."
        finally:
            if db is not None:
                db.conn.close()
        try:
            form._payment_result.emit(ok, msg)
        except RuntimeError:
            pass

    try:
        ui_jobs.start(run, name="Проверка оплаты и лицензии")
    except Exception:
        form._payment_done(False, "Не удалось запустить симуляцию оплаты.")
