"""Windows current-user DPAPI provider for the isolated client directory.

Not registered or imported by the application. No plaintext or machine-scope
fallback. The future UI must independently authorize local client operations.
"""
import ctypes
from ctypes import wintypes
import re
import sys


class ClientProtectionError(ValueError):
    """Fixed message; never carries native errors, record values or context."""


_ERROR = "Локальная защита карточки клиента недоступна."
_MARKER = b"CMCLIENT-DPAPI-1\x00"
_INNER = b"CMCLIENT-PRIVATE-1\x00"
_MAX_PLAINTEXT = 512 * 1024
_MAX_BLOB = 1024 * 1024
_UI_FORBIDDEN = 0x1
_CONTEXT = re.compile(
    rb"courtmonitor:local-client:v1:[0-9a-f]{8}-[0-9a-f]{4}-"
    rb"[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[1-9][0-9]{0,18}"
)


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(value):
    buf = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    return _Blob(len(value), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def _context_ok(context):
    return type(context) is bytes and len(context) <= 128 and bool(_CONTEXT.fullmatch(context))


def _require_context(context):
    if not _context_ok(context):
        raise ClientProtectionError(_ERROR)


class _WindowsDPAPI:
    def __init__(self):
        if sys.platform != "win32":
            raise ClientProtectionError(_ERROR)
        try:
            self.crypt32 = ctypes.WinDLL("crypt32.dll", use_last_error=True, winmode=0x800)
            self.kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
            pblob = ctypes.POINTER(_Blob)
            self.protect = self.crypt32.CryptProtectData
            self.protect.argtypes = [pblob, wintypes.LPCWSTR, pblob,
                                     ctypes.c_void_p, ctypes.c_void_p,
                                     wintypes.DWORD, pblob]
            self.protect.restype = wintypes.BOOL
            self.unprotect = self.crypt32.CryptUnprotectData
            self.unprotect.argtypes = [pblob, ctypes.c_void_p, pblob,
                                       ctypes.c_void_p, ctypes.c_void_p,
                                       wintypes.DWORD, pblob]
            self.unprotect.restype = wintypes.BOOL
            self.free = self.kernel32.LocalFree
            self.free.argtypes = [ctypes.c_void_p]
            self.free.restype = ctypes.c_void_p
        except (AttributeError, OSError):
            raise ClientProtectionError(_ERROR) from None

    def transform(self, payload, context, *, encrypt):
        input_blob, input_buffer = _blob(payload)
        context_blob, context_buffer = _blob(context)
        output_blob = _Blob()
        try:
            call = self.protect if encrypt else self.unprotect
            # NULL description, reserved/prompt; current-user scope is default.
            # Do not set CRYPTPROTECT_LOCAL_MACHINE or add an alternate key.
            ok = call(ctypes.byref(input_blob), None,
                      ctypes.byref(context_blob), None, None,
                      _UI_FORBIDDEN, ctypes.byref(output_blob))
            limit = _MAX_BLOB if encrypt else _MAX_PLAINTEXT + 256
            if (not ok or not bool(output_blob.pbData)
                    or not 1 <= output_blob.cbData <= limit):
                raise ClientProtectionError(_ERROR)
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        except Exception:
            raise ClientProtectionError(_ERROR) from None
        finally:
            # Clear native input and native output where bounded. Python bytes
            # copies cannot be promised to be securely wiped; avoid logging them.
            ctypes.memset(input_buffer, 0, ctypes.sizeof(input_buffer))
            ctypes.memset(context_buffer, 0, ctypes.sizeof(context_buffer))
            if bool(output_blob.pbData):
                try:
                    if 0 < output_blob.cbData <= _MAX_BLOB:
                        ctypes.memset(output_blob.pbData, 0, output_blob.cbData)
                finally:
                    self.free(ctypes.cast(output_blob.pbData, ctypes.c_void_p))


class WindowsClientProtector:
    """Explicit, current-user DPAPI; constructor fails on unsupported hosts."""
    def __init__(self):
        self._native = _WindowsDPAPI()

    def seal(self, data, context):
        _require_context(context)
        if type(data) is not bytes or not 1 <= len(data) <= _MAX_PLAINTEXT:
            raise ClientProtectionError(_ERROR)
        # Bind the record context in both native optional entropy and the
        # encrypted versioned content. Context is not a secret.
        framed = _INNER + context + b"\x00" + data
        native = self._native.transform(framed, context, encrypt=True)
        sealed = _MARKER + native
        if not 1 <= len(sealed) <= _MAX_BLOB:
            raise ClientProtectionError(_ERROR)
        return sealed

    def open(self, blob, context):
        _require_context(context)
        if (type(blob) is not bytes or not len(_MARKER) < len(blob) <= _MAX_BLOB
                or not blob.startswith(_MARKER)):
            raise ClientProtectionError(_ERROR)
        result = self._native.transform(blob[len(_MARKER):], context, encrypt=False)
        prefix = _INNER + context + b"\x00"
        if not result.startswith(prefix):
            raise ClientProtectionError(_ERROR)
        data = result[len(prefix):]
        if not 1 <= len(data) <= _MAX_PLAINTEXT:
            raise ClientProtectionError(_ERROR)
        return data
