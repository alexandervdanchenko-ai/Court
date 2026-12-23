"""RFC 6238 TOTP for the private staff portal; encrypted seeds never reach browser."""
import base64
import hashlib
import hmac
import re
import secrets
import struct
from cryptography.fernet import Fernet, InvalidToken

STEP=30


def cipher_from_env(value):
    try:
        return Fernet(value.encode("ascii")) if value else None
    except (ValueError,TypeError,UnicodeError):
        return None


def new_seed(cipher):
    if cipher is None:
        raise ValueError("Ключ защиты второго фактора не настроен.")
    seed=secrets.token_bytes(20)
    text=base64.b32encode(seed).decode("ascii").rstrip("=")
    return text,cipher.encrypt(seed).decode("ascii")


def totp_for(seed,step):
    mac=hmac.new(seed,struct.pack(">Q",step),hashlib.sha1).digest()
    offset=mac[-1]&15
    value=struct.unpack(">I",mac[offset:offset+4])[0]&0x7fffffff
    return f"{value%1000000:06d}"


def matching_step(cipher,encrypted,code,now):
    if cipher is None or not isinstance(encrypted,str) or not isinstance(code,str) or not re.fullmatch(r"[0-9]{6}",code):
        return None
    try:
        seed=cipher.decrypt(encrypted.encode("ascii"))
        if len(seed)!=20:
            return None
    except (InvalidToken,UnicodeError,ValueError):
        return None
    step=now//STEP
    matches=[n for n in (step-1,step,step+1) if n>=0 and hmac.compare_digest(totp_for(seed,n),code)]
    return max(matches) if matches else None
