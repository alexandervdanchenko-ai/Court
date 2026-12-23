"""Запасной канал связи с приложением для iPhone — через интернет, без OneDrive: секретный gist на GitHub.

Компьютер кладёт в gist зашифрованный снимок (файл snapshot.txt — base64 того же содержимого, что и
mobile/snapshot-<узел>.bin), а телефон записывает свой журнал правок в файл journal-<узел телефона>.jsonl того же
gist. Компьютер переносит журнал телефона в общую папку синхронизации (journal/<узел>.jsonl), и дальше правки
применяются обычной синхронизацией. Содержимое зашифровано ключом из парольной фразы — без кода подключения
прочитать его нельзя; сам gist не виден в поиске и в профиле.
"""
import base64
import re

import requests

from .calendar_sync import GH_API

SNAP_FILE = "snapshot.txt"
JOURNAL_RE = re.compile(r"^journal-([A-Za-z0-9_-]{3,40})\.jsonl$")


class GistError(Exception):
    pass


def enabled(db):
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        return False
    return db.get_setting("mobile_gist_enabled", "0") == "1"


def token(db):
    from .github_tokens import dedicated_token
    return dedicated_token(db, "mobile_token")


def _req(session, tok, method, path, **kw):
    if not tok:
        raise GistError("Укажите отдельный токен GitHub для iPhone с правом «Gists: Read and write» (Настройки → «Совместная работа»). Токен обновлений или Pages не используется.")
    r = session.request(method, GH_API + path, timeout=60, headers={
        "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CourtMonitor"}, **kw)
    if r.status_code in (401, 403):
        raise GistError("GitHub отклонил токен: нужен токен с разрешением «Gists: Read and write».")
    return r


def publish(db, blob: bytes, session=None):
    """Положить зашифрованный снимок в gist (создаётся при первом обращении). Возвращает id gist."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise GistError("Устаревшая синхронизация недоступна.")
    session = session or requests.Session()
    tok = token(db)
    gid = db.get_setting("mobile_gist", "")
    files = {"files": {SNAP_FILE: {"content": base64.b64encode(blob).decode("ascii")}}}
    r = None
    if gid:
        r = _req(session, tok, "PATCH", f"/gists/{gid}", json=files)
        if r.status_code == 404:
            gid, r = "", None
    if not gid:
        r = _req(session, tok, "POST", "/gists", json=dict(files, description="CourtMonitor — данные для iPhone (зашифровано)",
                                                          public=False))
    if r.status_code not in (200, 201):
        raise GistError(f"GitHub: {r.status_code} {r.text[:200]}")
    d = r.json()
    db.set_setting("mobile_gist", d["id"])
    db.set_setting("mobile_login", (d.get("owner") or {}).get("login", ""))
    return d["id"]


def pull_journals(db, rootp, session=None):
    """Перенести журналы телефонов из gist в общую папку синхронизации. Возвращает число обновлённых журналов."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise GistError("Устаревшая синхронизация недоступна.")
    gid = db.get_setting("mobile_gist", "")
    if not gid:
        return 0
    session = session or requests.Session()
    r = _req(session, token(db), "GET", f"/gists/{gid}")
    if r.status_code != 200:
        return 0
    n = 0
    jdir = rootp / "journal"
    jdir.mkdir(parents=True, exist_ok=True)
    for name, f in (r.json().get("files") or {}).items():
        m = JOURNAL_RE.match(name)
        if not m:
            continue
        text = f.get("content") or ""
        if f.get("truncated") and f.get("raw_url"):
            rr = session.get(f["raw_url"], timeout=60)
            text = rr.text if rr.ok else ""
        if not text:
            continue
        target = jdir / f"{m.group(1)}.jsonl"
        data = text.encode("ascii", "ignore")
        if not data.endswith(b"\n"):
            data = data[: data.rfind(b"\n") + 1]           # последняя строка ещё дописывается
        old = target.read_bytes() if target.exists() else b""
        if len(data) > len(old) and data.startswith(old[: len(old)]):
            target.write_bytes(data)
            n += 1
    return n
