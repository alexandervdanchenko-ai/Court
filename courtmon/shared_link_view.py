"""Dormant local-only shared case-link view, not a server wire schema or DB sync.

Only official public card links with narrow, evidenced selector shapes are
accepted. The caller must handle unknown links manually and must not delete
local cases/documents/notes from a view difference. No I/O is performed here.
"""
from dataclasses import dataclass
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .kad_search import official_card_url as kad_card
from .mosgorsud import canonical_card_url as mos_card

_GUID = r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
_MOS = re.compile(r"/(?:mgs|(?:rs|ms)/[a-z0-9-]{1,80})/services/cases/[a-z0-9-]{1,80}/details/" + _GUID + r"/?")
_VS = re.compile(r"/lk/practice/claims/[0-9]{1,20}/?")
_OPAQUE = re.compile(r"(?:" + _GUID + r"|[0-9A-Fa-f]{32})")
_DECIMAL = re.compile(r"[0-9]{1,20}")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_LINEAGE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MOS_HOSTS = frozenset(("mos-gorsud.ru", "www.mos-gorsud.ru", "m.mos-gorsud.ru"))
_SUDRF_FIELDS = frozenset(("name", "name_op", "srv_num", "case_id", "case_uid", "_uid",
                          "delo_id", "_deloId", "new", "_new", "_hideJudge"))


class LinkContractError(ValueError):
    """Generic local failure; never interpolate the pasted link into errors."""


def _deny():
    raise LinkContractError("Unsupported or ambiguous shared case-link view")


def _number(value):
    return isinstance(value, str) and _DECIMAL.fullmatch(value) and any(ch != "0" for ch in value)


def _sudrf(p, host):
    if (p.path != "/modules.php" or not host.endswith(".sudrf.ru")
            or any(not _LABEL.fullmatch(label) for label in host.split("."))):
        _deny()
    try:
        # Unknown selectors can change identity; do not strip/guess them.
        fields = parse_qsl(p.query, keep_blank_values=True, strict_parsing=True,
                           encoding="ascii", errors="strict", max_num_fields=len(_SUDRF_FIELDS))
    except (ValueError, UnicodeError):
        _deny()
    q = dict(fields)
    if len(q) != len(fields) or set(q) - _SUDRF_FIELDS or any(not value for value in q.values()):
        _deny()
    if q.get("name", "sud_delo") != "sud_delo" or q.get("name_op") != "case":
        _deny()
    identifiers = [key for key in ("case_id", "case_uid", "_uid") if key in q]
    if len(identifiers) != 1:
        _deny()
    selector = identifiers[0]
    if selector == "case_id":
        if not _number(q[selector]):
            _deny()
    elif not _OPAQUE.fullmatch(q[selector]):
        _deny()
    if not _number(q.get("srv_num", "1")):
        _deny()
    for a, b in (("delo_id", "_deloId"), ("new", "_new")):
        if a in q and b in q:
            _deny()
    for key in ("delo_id", "_deloId"):
        if key in q and not _number(q[key]):
            _deny()
    for key in ("new", "_new", "_hideJudge"):
        if key in q and q[key] not in ("0", "1"):
            _deny()
    # Do NOT collapse old/new host spelling or classic/modern selector
    # spelling into a different URL. Different forms may need different
    # routes, and aliases have not been independently proven fetch-equivalent.
    q.setdefault("name", "sud_delo")
    q.setdefault("srv_num", "1")
    return urlunsplit(("https", host, p.path, urlencode(sorted(q.items())), ""))


def canonical_link(raw):
    """Public card URL only; reject unsupported links without touching local cases."""
    if type(raw) is not str or not 1 <= len(raw) <= 4096:
        _deny()
    raw = raw.strip(" ")
    if not raw or any(ch.isspace() or ch == "\\" or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        _deny()
    try:
        p = urlsplit(raw)
        host = (p.hostname or "").lower()
        if (p.scheme not in ("http", "https") or not host or p.netloc.lower() != host
                or p.username is not None or p.password is not None or p.port is not None
                or "#" in raw):
            _deny()
        if host in _MOS_HOSTS:
            if not _MOS.fullmatch(p.path):
                _deny()
            # MGS's official card guard already discards search query data.
            return mos_card(raw) or _deny()
        if host == "kad.arbitr.ru":
            return kad_card(raw) or _deny()
        if host in ("vsrf.ru", "www.vsrf.ru"):
            if p.query or not _VS.fullmatch(p.path):
                _deny()
            return "https://www.vsrf.ru" + p.path.rstrip("/")
        if host.endswith(".sudrf.ru"):
            return _sudrf(p, host)
    except (ValueError, UnicodeError):
        _deny()
    # KSRF search links include FIO, and an exact public card route is not
    # established. Never forward searches, private cabinet or document URLs.
    _deny()


@dataclass(frozen=True)
class LocalLinkView:
    lineage: str
    revision: int
    links: tuple[str, ...]


@dataclass(frozen=True)
class LocalLinkDelta:
    view: LocalLinkView
    added: tuple[str, ...]
    removed: tuple[str, ...]


def complete_view(lineage, revision, links, *, complete):
    """Validate an explicitly complete local candidate; no transport is implied.

    The opaque lineage is an application-provided LOCAL scope label, not a
    server account/device/token. The revision is a local monotonic ordering
    marker after the future transport's admission, not a server cursor shape.
    """
    if (complete is not True or type(lineage) is not str or not _LINEAGE.fullmatch(lineage)
            or type(revision) is not int or not 0 <= revision <= 2**63-1
            or type(links) not in (tuple, list, set, frozenset)):
        _deny()
    # No hard case count limit. Any unsupported item rejects the entire
    # candidate; partial lists are not evidence of deletion.
    normalized = tuple(sorted({canonical_link(raw) for raw in links}))
    return LocalLinkView(lineage, revision, normalized)


def compare_views(previous, candidate):
    """Pure monotonic view delta; removed links never authorize DB deletion."""
    def checked(view):
        if type(view) is not LocalLinkView or type(view.links) is not tuple:
            _deny()
        if complete_view(view.lineage, view.revision, view.links, complete=True) != view:
            _deny()
        return view
    candidate = checked(candidate)
    if previous is None:
        return LocalLinkDelta(candidate, candidate.links, ())
    previous = checked(previous)
    if candidate.lineage != previous.lineage or candidate.revision < previous.revision:
        _deny()
    if candidate.revision == previous.revision and candidate.links != previous.links:
        _deny()
    before, after = set(previous.links), set(candidate.links)
    return LocalLinkDelta(candidate, tuple(sorted(after-before)), tuple(sorted(before-after)))
