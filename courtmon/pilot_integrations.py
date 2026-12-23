"""Local pilot: external integrations are deliberately inert.

The build flag is compiled, not read from user settings or environment.
Normal stable and commercial builds retain their original behaviour.
"""
def active():
    from . import build_config
    return getattr(build_config, "LOCAL_PILOT_BUILD", False) is True


def notice(feature):
    return f"ЛОКАЛЬНЫЙ ПИЛОТ · Имитация: {feature}. Внешнее действие не выполнено, данные не отправлены."


def inform(parent, feature):
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.information(parent, "Локальный пилот", notice(feature))


NOTICE = "Локальный пилот: имитация. Реальное подключение и сохранение реквизитов недоступны."


def require_real(error=RuntimeError):
    if active():
        raise error(NOTICE)


def blocked_setting(key):
    return key in {"ai_proxy", "cons_login", "cons_password", "cons_host",
                   "cons_proto_dir", "kplus_dir"} or (
                       isinstance(key, str) and key.startswith(("ai_key_", "ai_base_")))
