"""Read-only Moscow court board directory and unhydrated shell recognition.

This module performs no network requests and never interprets hearing states.
The caller supplies HTML retrieved from the exact official index over HTTPS.
"""
from datetime import datetime
from html.parser import HTMLParser
import re
from urllib.parse import parse_qsl, urlsplit

INDEX_URL = "https://msk.arbitr.ru/node/15971"
BOARD_HOST = "schedule.arbitr.ru"
BOARD_PATH = "/Schedule/Operator/"
COURT_TAG = "MSK"
MAX_HTML = 1_000_000
_ROOM = re.compile(r"(?:зал(?: судебных заседаний)?\s*)?(?:№\s*)?([0-9]{4,5})", re.I)
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")

def normalize_room(value: str) -> str:
    if not isinstance(value, str) or len(value) > 80:
        return ""
    m = _ROOM.fullmatch(" ".join(value.split()))
    return m.group(1) if m else ""

def _validated_link(href: str, room: str) -> bool:
    if not href or len(href) > 1000 or not href.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in href):
        return False
    if re.search(r"%(?![0-9A-Fa-f]{2})", href):
        return False
    try:
        u = urlsplit(href)
        if (u.scheme, u.netloc, u.path, u.fragment) != ("https", BOARD_HOST, BOARD_PATH, ""):
            return False
        pairs = parse_qsl(u.query, strict_parsing=True, errors="strict", max_num_fields=4)
        q = dict(pairs)
        if len(pairs) != 4 or set(q) != {"cabinetName", "cabinets", "courtTag", "clientTime"}:
            return False
        expected = "Зал судебных заседаний № " + room
        if q["cabinetName"] != expected or q["cabinets"] != expected or q["courtTag"] != COURT_TAG:
            return False
        if not _STAMP.fullmatch(q["clientTime"]):
            return False
        datetime.fromisoformat(q["clientTime"])
    except (ValueError, UnicodeError):
        return False
    return True

class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.anchor = None
        self.skip = 0
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template"):
            self.skip += 1
        if self.skip:
            return
        if tag == "a":
            if self.anchor is not None:
                raise ValueError("nested anchor")
            hrefs = [v for k, v in attrs if k == "href"]
            self.anchor = (hrefs[0] if len(hrefs) == 1 else "", [])
    def handle_data(self, data):
        if self.anchor is not None and not self.skip:
            self.anchor[1].append(data)
    def handle_endtag(self, tag):
        if tag in ("script", "style", "template") and self.skip:
            self.skip -= 1
            return
        if self.skip:
            return
        if tag == "a" and self.anchor is not None:
            href, parts = self.anchor
            self.links.append((href or "", "".join(parts)))
            self.anchor = None

def directory_from_index(html: str, *, source_url: str) -> dict[str, str]:
    """Resolve validated literal room links only; no guessed links or timestamps.
    Unknown or ambiguous room returns no link, and malformed duplicate/conflicting
    official-looking entries fail the entire directory closed. A parsed index is
    not a live schedule or freshness guarantee.
    """
    if source_url != INDEX_URL or not isinstance(html, str) or len(html) > MAX_HTML:
        return {}
    parser = _Anchors()
    try:
        parser.feed(html)
        parser.close()
        if parser.anchor is not None or parser.skip:
            return {}
    except (ValueError, OverflowError):
        return {}
    found = {}
    for href, label in parser.links:
        room = normalize_room(label)
        if not room:
            continue
        try:
            u = urlsplit(href)
            looks_board = u.hostname == BOARD_HOST or "/Schedule/Operator/" in u.path
        except ValueError:
            return {}
        if not looks_board:
            continue
        if not _validated_link(href, room) or room in found:
            return {}
        found[room] = href
    return found

def resolve_room(html: str, *, source_url: str, room: str, court_tag: str) -> str | None:
    if court_tag != COURT_TAG:
        return None
    return directory_from_index(html, source_url=source_url).get(normalize_room(room))

# Recognition of observed public page shell only. Do not execute templates or
# embedded handlers. No row, empty-state or live status semantics are admitted.
class _Shell(HTMLParser):
    required = {"currentDate": "span", "currentTime": "span", "cabinet": "span",
                "courtName": "div", "sessions": "div", "sessionsOuter": "div",
                "sessionsTemplate": "script"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = {}
        self.open = []
        self.nonempty = set()
    def handle_starttag(self, tag, attrs):
        ids = [v for k, v in attrs if k == "id" and v in self.required]
        for ident in ids:
            self.ids.setdefault(ident, []).append(tag)
            self.open.append((tag, ident))
        for _, ident in self.open:
            if ident == "sessions" and ident not in ids:
                self.nonempty.add(ident)
    def handle_endtag(self, tag):
        # The observed required value fields are single tags. If nested markup
        # makes proof uncertain, recognition remains unavailable regardless.
        for i in range(len(self.open)-1, -1, -1):
            if self.open[i][0] == tag:
                del self.open[i]
                break
    def handle_data(self, data):
        if data.strip():
            self.nonempty.update(ident for _, ident in self.open)

def recognize_board_shell(html: str, *, board_url: str, room: str) -> str:
    """Return only 'unhydrated_shell' or 'unverified'; both mean unavailable.

    Even a populated DOM cannot produce a current hearing or queue count here.
    Caller must use an exact directory-resolved board_url, never arbitrary.
    """
    room = normalize_room(room)
    if not room or not _validated_link(board_url, room) or not isinstance(html, str) or len(html) > MAX_HTML:
        return "unverified"
    p = _Shell()
    try:
        p.feed(html)
        p.close()
    except (ValueError, OverflowError):
        return "unverified"
    if any(p.ids.get(ident) != [tag] for ident, tag in p.required.items()):
        return "unverified"
    if p.nonempty.intersection({"currentDate","currentTime","cabinet","courtName","sessions"}):
        return "unverified"
    return "unhydrated_shell"
