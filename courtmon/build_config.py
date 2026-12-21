"""Доверенные параметры клиента, задаваемые при сборке.

Проверенные в git значения предназначены только для разработки и тестов. Перед коммерческой сборкой
``tools/packaging/generate_build_config.py`` создаёт игнорируемый ``courtmon/_build.py`` с открытым ключом
сервера и его адресом. Обычные переменные окружения на компьютере пользователя здесь намеренно не читаются.
"""

# Ключ соответствует server/keys/dev_ed25519_private.pem и не предназначен для коммерческой поставки.
DEV_SERVER_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0=
-----END PUBLIC KEY-----
"""
DEV_DEFAULT_SERVER = ""


def _generated_or(name, default):
    """Взять значение из сгенерированного модуля, сохранив совместимость с _build.py только с BUILD."""
    try:
        from . import _build
    except ImportError:
        return default
    return getattr(_build, name, default)


SERVER_PUBLIC_KEY_PEM = _generated_or("SERVER_PUBLIC_KEY_PEM", DEV_SERVER_PUBLIC_KEY_PEM)
DEFAULT_SERVER = _generated_or("DEFAULT_SERVER", DEV_DEFAULT_SERVER)
