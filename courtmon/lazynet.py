"""Сетевой стек по требованию (W6-A, переходящая задача №8; план 7.2 п. 1, Н15).

`from .lazynet import requests` вместо `import requests` в модулях, которые подключаются и ради лёгких функций
без сети (выбор исполнителя браузера, отметки работы, выгрузка календаря в файл): requests и urllib3 (около 14 МБ)
загружаются при первом обращении к атрибуту. Атрибуты берутся из настоящего модуля при каждом обращении, поэтому
`requests.get(...)`, `except requests.RequestException` и подмены `requests.get` в тестах работают как прежде.
Исключение в `except` вычисляется только при исключении в блоке `try`, поэтому импорт не происходит раньше нужного."""


class _LazyRequests:
    __slots__ = ()

    def __getattr__(self, name):
        import requests as _r
        return getattr(_r, name)

    def __repr__(self):
        return "<requests по требованию (courtmon.lazynet)>"


requests = _LazyRequests()
