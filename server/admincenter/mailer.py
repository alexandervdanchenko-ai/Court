"""Optional, explicitly configured TLS SMTP transport for account challenges.

No credentials or raw challenge tokens are recorded in logs. The token is placed
in a URL fragment so normal HTTP requests and access logs never carry it.
"""
import os
import re
import ssl
import smtplib
from email.message import EmailMessage
from urllib.parse import urlsplit

from .accounts import normalize_email


class ConfigurationError(ValueError):
    pass


def _origin(value):
    if not isinstance(value, str) or not value or any(ord(c) < 33 for c in value) or "\\" in value:
        raise ConfigurationError("PUBLIC_BASE_URL требуется для почты.")
    u = urlsplit(value)
    try:
        valid = (u.scheme == "https" and u.hostname and not u.username and not u.password
                 and u.port in (None, 443) and u.path in ("", "/") and not u.query and not u.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ConfigurationError("PUBLIC_BASE_URL должен быть фиксированным HTTPS origin.")
    return value.rstrip("/")


def mailer_from_env(environ=None):
    env = os.environ if environ is None else environ
    fields = ("ACCOUNT_SMTP_HOST","ACCOUNT_SMTP_PORT","ACCOUNT_SMTP_TLS","ACCOUNT_SMTP_USER",
              "ACCOUNT_SMTP_PASSWORD","ACCOUNT_SMTP_FROM")
    if not any(env.get(k) for k in fields):
        return None  # registration/reset stays 503 until configured
    host = env.get("ACCOUNT_SMTP_HOST", "")
    mode = env.get("ACCOUNT_SMTP_TLS", "ssl")
    user, password = env.get("ACCOUNT_SMTP_USER",""), env.get("ACCOUNT_SMTP_PASSWORD","")
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host) or not user or not password
            or mode not in ("ssl","starttls")):
        raise ConfigurationError("Неполная или небезопасная конфигурация SMTP.")
    try:
        port = int(env.get("ACCOUNT_SMTP_PORT", "465" if mode == "ssl" else "587"))
    except (ValueError,TypeError):
        raise ConfigurationError("Некорректный порт SMTP.") from None
    if port not in ((465,) if mode == "ssl" else (587,)):
        raise ConfigurationError("Разрешены только TLS SMTP 465 или STARTTLS 587.")
    try:
        sender = normalize_email(env.get("ACCOUNT_SMTP_FROM",""))
    except ValueError:
        raise ConfigurationError("Некорректный адрес отправителя SMTP.") from None
    base = _origin(env.get("PUBLIC_BASE_URL",""))

    def send(email, purpose, token):
        recipient = normalize_email(email)
        if purpose not in ("register","reset") or not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):
            raise ValueError("Invalid challenge.")
        url = base + ("/account/verify" if purpose == "register" else "/account/reset") + "#token=" + token
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = recipient
        msg["Subject"] = ("CourtMonitor: подтверждение электронной почты" if purpose == "register"
                          else "CourtMonitor: восстановление пароля")
        msg.set_content("В установленной программе CourtMonitor вставьте этот одноразовый код в поле «Код или ссылка»:\n"
                        + token + "\n\nЕсли вы предпочитаете личный кабинет на сайте, используйте ссылку:\n"
                        + url + "\n\nКод и ссылка подтверждают одно действие, срок действия 30 минут. Не передавайте код другим людям.\n"
                        "Если вы не запрашивали это действие, ничего делать не нужно.")
        context = ssl.create_default_context()
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        if mode == "ssl":
            with smtplib.SMTP_SSL(host,port,timeout=12,context=context) as smtp:
                smtp.login(user,password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host,port,timeout=12) as smtp:
                smtp.ehlo()
                smtp.starttls(context=context)  # fail closed before authentication
                smtp.ehlo()
                smtp.login(user,password)
                smtp.send_message(msg)
    return send
