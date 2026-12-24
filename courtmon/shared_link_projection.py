"""Dormant local projection of explicitly selected, controlled case-card links.

The existing wide case/mobile exports are intentionally NOT used. No network,
settings, IDs, parties, names, notes, documents or credentials leave this
function. The return value is selected links only, not a server snapshot.
"""
import json
import sqlite3
from urllib.parse import urlsplit

from . import mosgorsud as MG
from .shared_link_view import canonical_link, LinkContractError


class ProjectionUnavailable(ValueError):
    """Generic local failure; never expose URL, record content or database details."""


def _deny():
    raise ProjectionUnavailable("Selected controlled links cannot be projected safely")


def _base(raw):
    if type(raw) is not str or not raw or any(
            x.isspace() or x == "\\" or ord(x) < 32 or ord(x) == 127 for x in raw):
        _deny()
    try:
        p = urlsplit(raw)
        host = (p.hostname or "").lower()
        if (p.scheme not in ("http", "https") or not host or p.netloc.lower() != host
                or p.username is not None or p.password is not None or p.port is not None
                or "?" in raw or "#" in raw):
            _deny()
        return p, host
    except ValueError:
        _deny()


def _court_matches(link, platform, court_base):
    """Compare local registered court source without consulting a case site."""
    p = urlsplit(link)
    host = p.hostname
    if host == "kad.arbitr.ru":
        # The existing KAD court register normally has an empty URL. The
        # exact card URI identifies the chosen case; platform only identifies
        # its circuit, not verified participants/number or a fetched card.
        if platform != "kad":
            return False
        if court_base in ("", None):
            return True
        base, registered = _base(court_base)
        return (registered == "arbitr.ru" or registered.endswith(".arbitr.ru")) and base.path in ("", "/")
    base, registered = _base(court_base)
    if host == "www.mos-gorsud.ru":
        return (platform == "mos-gorsud" and MG.is_mos(court_base)
                and base.path.rstrip("/") == MG.court_path(link))
    if host == "www.vsrf.ru":
        return (platform == "vsrf" and registered in ("vsrf.ru", "www.vsrf.ru")
                and base.path in ("", "/"))
    if host and host.endswith(".sudrf.ru"):
        # Match the existing local courts.court_by_host alias convention for
        # source admission only. Do not rewrite the actual card link/host.
        def court_host(value):
            return value.removeprefix("www.").replace("--", ".")
        return (platform == "sudrf" and registered.endswith(".sudrf.ru")
                and base.path in ("", "/") and court_host(host) == court_host(registered))
    return False


def project_selected_links(db, case_ids, *, consent):
    """One read-only SQL snapshot. The caller must pass explicit local selection.

    Refuse missing, no-longer-monitored, malformed or conflicting court records
    atomically. An empty selection never represents a delete-all operation.
    Unknown local cases are untouched; no partial list is returned. The tuple
    is canonical URLs only, not account metadata, local IDs or a server cursor.
    """
    if consent is not True or type(case_ids) not in (tuple, list, set, frozenset):
        _deny()
    if not case_ids or any(type(value) is not int or not 1 <= value <= 2**63-1 for value in case_ids):
        _deny()
    ids = set(case_ids)
    if len(ids) != len(case_ids):
        _deny()
    try:
        conn = db.conn
        # Do not publish uncommitted local changes or alter transaction state.
        if conn.in_transaction:
            _deny()
        # One SELECT avoids inconsistent multi-chunk reads and the SQLite
        # parameter-count limit. Only selected URLs plus source binding are read.
        rows = conn.execute(
            """SELECT c.id,c.url,c.monitored,t.platform,t.url
               FROM cases AS c LEFT JOIN courts AS t ON c.court_id=t.id
               WHERE c.id IN (SELECT value FROM json_each(?))
               ORDER BY c.id""", (json.dumps(sorted(ids), separators=(",", ":")),)).fetchall()
        found, links = set(), set()
        for case_id, raw, monitored, platform, court_base in rows:
            if type(case_id) is not int or case_id not in ids or case_id in found:
                _deny()
            if type(monitored) is not int or monitored != 1:
                _deny()
            link = canonical_link(raw)
            if not _court_matches(link, platform, court_base):
                _deny()
            found.add(case_id)
            links.add(link)
        if found != ids:
            _deny()
        return tuple(sorted(links))
    except (sqlite3.Error, LinkContractError, AttributeError, TypeError):
        _deny()
