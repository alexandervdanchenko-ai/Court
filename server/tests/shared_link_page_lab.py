"""Synthetic extension of the existing encrypted channel. No route or durable cursor."""
from dataclasses import dataclass
from hashlib import sha256
import re
import secrets

from admincenter.keys import canonical
from admincenter.shared_link_sync import SharedLinks, Conflict, ResponseTooLarge, _history
from courtmon.shared_link_view import canonical_link, complete_view, compare_views

PAGE_ITEMS = 2048
PAGE_BYTES = 512 * 1024  # plaintext including the channel's reply_to envelope
TTL = 60
_CURSOR = re.compile("[0-9a-f]{64}")
_SNAPSHOT = re.compile("[0-9a-f]{32}")


@dataclass(frozen=True)
class _Continuation:
    nonce: str
    issued: int
    snapshot: str
    revision: int
    fingerprint: bytes
    offset: int


class PagedLinks(SharedLinks):
    def _channel_handler(self):
        # One slot per provisioned channel, never a global token lookup.
        # The enclosing BEGIN IMMEDIATE serializes checks/consumption. A
        # failed commit cannot expose a successor. Restart after lost replies.
        pending = None
        clock = self._authority.accounts.now

        def handle(db, owner, request):
            nonlocal pending
            if type(request) is not list or request[:1] != ["page/1"]:
                return self._apply(db, owner, request)
            if len(request) != 2:
                raise ValueError("Invalid page request")
            cursor = request[1]
            start = clock()
            prior = None
            if cursor is not None:
                if (type(cursor) is not str or not _CURSOR.fullmatch(cursor)
                        or pending is None or not secrets.compare_digest(pending.nonce, cursor)):
                    raise Conflict("Restart read")
                prior = pending
            pending = None
            if prior and not 0 <= start - prior.issued < TTL:
                raise Conflict("Restart read")

            offset = prior.offset if prior else 0
            snapshot = prior.snapshot if prior else secrets.token_hex(16)
            digest = sha256()
            count = used = 0
            items = []
            # Reserve the exact maximum metadata size for signed SQLite
            # revisions, offsets and totals. Never skip an item that won't fit.
            maximum = 2**63 - 1
            result = dict(snapshot=snapshot, revision=maximum, offset=offset,
                          total=maximum, links=items, complete=False, next="0"*64)
            budget = PAGE_BYTES - len(canonical({"reply_to": "0"*64, "result": result}))

            def collect(rev, link_id, url):
                nonlocal count, used
                digest.update(rev.to_bytes(8, "big"))
                digest.update(link_id)
                count += 1
                if count != offset + len(items) + 1 or len(items) >= PAGE_ITEMS:
                    return
                size = len(canonical(url)) + bool(items)
                if used + size <= budget:
                    items.append(url)
                    used += size

            head, _ = _history(db, owner, reading=False, visit=collect)
            end = clock()
            fingerprint = digest.digest()
            if end < start or (prior and (head != prior.revision or fingerprint != prior.fingerprint
                                         or end - prior.issued >= TTL)):
                raise Conflict("Restart read")
            position = offset + len(items)
            done = position == count
            if not done and not items:
                raise ResponseTooLarge()
            nonce = None if done else secrets.token_hex(32)
            result.update(revision=head, total=count, complete=done, next=nonce)
            if len(canonical({"reply_to": "0"*64, "result": result})) > PAGE_BYTES:
                raise ResponseTooLarge()
            if not done:
                pending = _Continuation(nonce, end, snapshot, head, fingerprint, position)
            return result
        return handle


def read_complete(fetch, lineage, previous=None):
    """Reference receiver. fetch must validate HTTP proof and request binding.
    Stage locally, then return an immutable delta only after the final page.
    """
    staged = []
    cursor = identity = None
    while True:
        page = fetch(cursor)
        if (type(page) is not dict or set(page) !=
                {"snapshot", "revision", "offset", "total", "links", "complete", "next"}
                or type(page["snapshot"]) is not str or not _SNAPSHOT.fullmatch(page["snapshot"])
                or any(type(page[k]) is not int or not 0 <= page[k] < 2**63
                       for k in ("revision", "total", "offset"))
                or page["offset"] != len(staged) or page["total"] > page["revision"]
                or type(page["links"]) is not list or len(page["links"]) > PAGE_ITEMS
                or len(canonical({"reply_to": "0"*64, "result": page})) > PAGE_BYTES):
            raise Conflict("Malformed page")
        current = page["snapshot"], page["revision"], page["total"]
        if identity is not None and current != identity:
            raise Conflict("Mixed snapshots")
        identity = current
        for url in page["links"]:
            if canonical_link(url) != url:
                raise Conflict("Noncanonical link")
            staged.append(url)
        done = len(staged) == page["total"]
        if (len(staged) > page["total"] or page["complete"] is not done
                or (not page["links"] and page["total"])):
            raise Conflict("Incomplete page")
        if done:
            if page["next"] is not None:
                raise Conflict("Unexpected continuation")
            view = complete_view(lineage, page["revision"], staged, complete=True)
            if len(view.links) != len(staged):
                raise Conflict("Duplicate link")
            return compare_views(previous, view)
        if (type(page["next"]) is not str or not _CURSOR.fullmatch(page["next"])
                or cursor == page["next"]):
            raise Conflict("Invalid continuation")
        cursor = page["next"]
