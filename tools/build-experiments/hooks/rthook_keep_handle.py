# ЭКСПЕРИМЕНТ W3-A1, вариант Г (только ветка perf/w3a1, в продукт не вливается).
#
# Проверка осуществимости: процесс один раз открывает свой exe и читает встроенный архив модулей (PYZ) через этот
# описатель, а не по имени файла.
#
# Почему это нужно. PyInstaller 6.11.1 (PyInstaller/loader/pyimod01_archive.py, ZlibArchiveReader.extract,
# строки 111-114) открывает файл архива по имени при КАЖДОМ чтении модуля:
#     with open(self._filename, "rb") as fp: fp.seek(self._start_offset + entry_offset); obj = fp.read(entry_length)
# Комментарий там же: файл намеренно не держится открытым, чтобы exe можно было переименовать. После подмены exe
# (updater.install_and_restart: CourtMonitor.exe -> CourtMonitor.old.exe, новый файл на прежнее имя) работающий
# процесс читает модуль по старому смещению из НОВОГО файла: «Error -3 while decompressing data» (Н1).
#
# Что делает хук. Загрузчик (bootloader, C) не меняется: он читает PKG только при запуске. Runtime hook выполняется
# после pyimod02_importers.install(), берёт объект pyimod02_importers.pyz_archive (на него ссылаются все
# PyiFrozenImporter) и заменяет у ЭТОГО объекта метод extract: чтение идёт через постоянный описатель.
# В Windows описатель открывается CreateFileW с FILE_SHARE_READ | FILE_SHARE_DELETE (без FILE_SHARE_WRITE):
# переименование и удаление файла другими процессами разрешены, запись в него - нет. Описатель следует за файлом
# при переименовании, поэтому процесс и после подмены читает свой (старый) архив.
# Ограничения: используется недокументированный внутренний объект PyInstaller (pyz_archive, _filename,
# _start_offset, toc) - при обновлении PyInstaller хук нужно проверять заново; распакованные файлы onefile (_MEI)
# этим не защищаются (вариант Г не решает очистку %TEMP%).
import os
import sys


def _install():
    try:
        import pyimod01_archive as _arc
        import pyimod02_importers as _imp
    except ImportError:
        return "нет модулей загрузчика PyInstaller"
    arch = getattr(_imp, "pyz_archive", None)
    if arch is None or not hasattr(arch, "_filename"):
        return "нет pyz_archive"
    filename, start = arch._filename, arch._start_offset
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        GENERIC_READ, FILE_SHARE_READ, FILE_SHARE_DELETE, OPEN_EXISTING = 0x80000000, 0x1, 0x4, 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        h = k.CreateFileW(filename, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, None, OPEN_EXISTING,
                          FILE_ATTRIBUTE_NORMAL, None)
        if h is None or h == wintypes.HANDLE(-1).value:
            return f"CreateFileW: ошибка {ctypes.get_last_error()}"
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
    else:
        fd = os.open(filename, os.O_RDONLY)
    import threading
    import marshal
    import zlib
    f = os.fdopen(fd, "rb", buffering=0)
    lock = threading.Lock()
    code_types = (_arc.PYZ_ITEM_MODULE, _arc.PYZ_ITEM_PKG, _arc.PYZ_ITEM_NSPKG)

    def extract(name, raw=False):
        entry = arch.toc.get(name)
        if entry is None:
            return None
        typecode, entry_offset, entry_length = entry
        with lock:                                   # модули могут загружаться из разных потоков
            f.seek(start + entry_offset)
            chunks, left = [], entry_length
            while left > 0:
                b = f.read(left)
                if not b:
                    break
                chunks.append(b)
                left -= len(b)
        obj = zlib.decompress(b"".join(chunks))
        if typecode in code_types and not raw:
            try:
                obj = marshal.loads(obj)
            except EOFError as e:
                raise ImportError(f"Failed to unmarshal PYZ entry {name!r}!") from e
        return obj

    arch.extract = extract                           # атрибут экземпляра закрывает метод класса
    arch._w3a1_handle = f
    return "ok"


try:
    sys._w3a1_keep_handle = _install()
except Exception as _ex:  # noqa - эксперимент: при сбое остаётся штатное чтение по имени
    sys._w3a1_keep_handle = f"ошибка: {_ex!r}"
if os.environ.get("W3A1_DIAG_DIR"):                  # след для замеряющего скрипта (окно собрано без консоли)
    try:
        with open(os.path.join(os.environ["W3A1_DIAG_DIR"], "keep_handle.txt"), "a", encoding="utf-8") as _f:
            _f.write(f"{os.getpid()} {sys._w3a1_keep_handle}\n")
    except OSError:
        pass
