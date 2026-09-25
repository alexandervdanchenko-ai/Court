"""Распознавание того, что пользователь ввёл: номер дела, УИД или ссылку."""
import re
from urllib.parse import urlparse, parse_qs, unquote

UID_RE = re.compile(r"\b\d{2}[A-ZА-Я]{2}\d{4}-\d{2}-\d{4}-\d{6}-\d{2}\b", re.IGNORECASE)
NUMBER_RE = re.compile(r"\b\d{1,2}[а-яa-z]?(?:[-/]\d+){1,3}/\d{4}\b|\b\d[А-ЯA-Zа-я]-\d+/\d{4}\b", re.IGNORECASE)


def detect(text: str) -> dict:
    """Возвращает словарь с ключами kind ('url'|'uid'|'number'|'unknown'), platform, uid, number, url."""
    text = (text or "").strip()
    res = {"kind": "unknown", "platform": None, "uid": None, "number": None, "url": None}
    if not text:
        return res
    if text.lower().startswith(("http://", "https://")):
        res["kind"] = "url"
        res["url"] = text
        host = urlparse(text).netloc.lower()
        if "mos-gorsud.ru" in host:
            res["platform"] = "mos-gorsud"
        elif host.endswith("sudrf.ru"):
            res["platform"] = "sudrf"
        decoded = unquote(text)
        m = UID_RE.search(decoded)
        if m:
            res["uid"] = m.group(0).upper()
        qs = parse_qs(urlparse(text).query)
        for key in ("case_uid", "caseUid", "uid"):
            if key in qs and UID_RE.fullmatch(qs[key][0] or ""):
                res["uid"] = qs[key][0].upper()
        return res
    from .kartoteki import normalize_uid, UID_FULL
    u = normalize_uid(text)
    if UID_FULL.match(u):
        res["kind"] = "uid"
        res["uid"] = u
        return res
    m = UID_RE.search(text)
    if m:
        res["kind"] = "uid"
        res["uid"] = normalize_uid(m.group(0))
        return res
    m = NUMBER_RE.search(text)
    if m:
        res["kind"] = "number"
        res["number"] = m.group(0)
    return res
