"""Запуск админ-центра.

Для разработки: python run.py (встроенный сервер Flask на 127.0.0.1:8000).
Для боя: не использовать этот запуск напрямую - поднимать через gunicorn за nginx с TLS (см. README.md),
точка входа для gunicorn: run:app через фабрику wsgi ниже.
"""
import os

os.environ.setdefault("COURTMON_LICENSE_MODE", "development" if __name__ == "__main__" else "production")

# Reject direct launch configuration before the application factory: it reads
# signing/SMTP configuration and initializes or migrates SQLite. Even a denied
# listener must not cause these side effects.
if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    if os.environ["COURTMON_LICENSE_MODE"].strip().lower() != "development" or host not in ("127.0.0.1", "::1", "localhost"):
        raise SystemExit("Встроенный сервер разрешён только для локальной разработки.")
    try:
        port = int(os.environ.get("PORT", "8000"))
        if not 0 <= port <= 65535:
            raise ValueError()
    except (TypeError, ValueError):
        raise SystemExit("Некорректный порт локального сервера.") from None

# WSGI is the only supported deployment entrypoint. Recheck the same
# admission inside the importing process, even if systemd ExecStartPre
# previously succeeded or Gunicorn was started manually.
if __name__ != "__main__":
    if __package__:
        from .deploy_readiness import pilot_is_ready
    else:
        from deploy_readiness import pilot_is_ready
    if not pilot_is_ready():
        raise RuntimeError("WSGI_PILOT_NOT_READY")

from admincenter import create_app
from admincenter.mailer import mailer_from_env

DB_PATH = os.environ.get("ADMINCENTER_DB", "admincenter.db")

# объект WSGI для gunicorn: gunicorn "run:app"
app = create_app(DB_PATH, account_mailer=mailer_from_env())


if __name__ == "__main__":
    app.run(host=host, port=port)
