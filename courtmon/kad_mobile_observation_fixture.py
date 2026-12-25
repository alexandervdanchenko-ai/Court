"""Synthetic-only atomic KAD mobile observation transaction contract.

No currently verified producer can satisfy this contract. The normal KAD
party traversal has no completeness evidence; existing snapshot/status writes
are separate commits. This draft refuses all on-disk databases and is never
called by the application, LAN provider or current v5 export.
"""
from dataclasses import dataclass
import json
import sqlite3

from . import kad_mobile_public_details as D
from . import kad


class ObservationError(RuntimeError):
    pass


_FIELDS = ("id", "url", "number", "site_snapshot", "last_checked", "last_ok",
           "check_status", "check_error")
_SELECT = "SELECT " + ",".join(_FIELDS) + " FROM cases WHERE id=?"
_PROOFS = ("identity_verified", "party_coverage_verified",
           "appointments_coverage_verified", "scope_coverage_verified")


@dataclass(frozen=True)
class CaseBefore:
    id: int
    url: str
    number: str
    site_snapshot: str | None
    last_checked: str | None
    last_ok: str | None
    check_status: str | None
    check_error: str | None


def _memory_only(conn):
    if not isinstance(conn, sqlite3.Connection):
        raise ObservationError("A synthetic SQLite connection is required.")
    dbs = conn.execute("PRAGMA database_list").fetchall()
    if len(dbs) != 1 or dbs[0][1] != "main" or dbs[0][2] != "":
        raise ObservationError("This draft only accepts an isolated in-memory database.")
    if conn.in_transaction:
        raise ObservationError("This draft must own its transaction.")


def capture_before(conn, case_id):
    """Capture a synthetic case compare-and-set token before source observation."""
    _memory_only(conn)
    if type(case_id) is not int or case_id <= 0:
        raise ObservationError("Invalid fixture case.")
    row = conn.execute(_SELECT, (case_id,)).fetchone()
    return CaseBefore(*row) if row is not None else None


def _ordinary_source_evidence(raw_rows, projected_rows, card_id):
    """Optional local-only ordinary-card evidence, not a coverage proof.

    Slot binding uses the projected row, not a document/row marker as an
    official event identity. Shared markers may occur in multiple slots.
    The input URL validates document identity but is not retained here.
    """
    if not any("ordinary_source_rows" in row for row in raw_rows if isinstance(row, dict)):
        return []
    evidence = [[] for _ in projected_rows]
    total = 0
    for raw in raw_rows:
        row = D._hearing(raw)
        if (row is None or not row["proceeding_id"] or not row["court"]
                or row["incoming_id"] or row["source_event_ids"]):
            return None
        try:
            slot = projected_rows.index(row)
        except ValueError:
            return None
        rows = raw.get("ordinary_source_rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
            return None
        total += len(rows)
        if total > 10000:
            return None
        for item in rows:
            if not isinstance(item, dict):
                return None
            iid = item.get("source_instance_id")
            court = item.get("source_court")
            marker = item.get("source_row_data_id")
            doc = item.get("source_document_id")
            href = item.get("source_document_url")
            if (not isinstance(iid, str) or iid != row["proceeding_id"]
                    or not isinstance(court, str) or D._label(court) != row["court"]
                    or not isinstance(marker, str) or (marker and not D._safe_id(marker))
                    or not isinstance(doc, str) or not isinstance(href, str)
                    or item.get("source_event_id", "") != "" or item.get("incoming_id", "") != ""):
                return None
            if (doc or href) and (not doc or not href or kad.source_document_id(href, card_id) != doc):
                return None
            evidence[slot].append({"source_instance_id": iid, "source_court": row["court"],
                                   "source_row_data_id": marker, "source_document_id": doc,
                                   "source_event_id": ""})
    return [{"hearing_index": i, "rows": rows} for i, rows in enumerate(evidence)]


def _prior_generation(data):
    """Check internal marker/envelope coherence before replacing the scope."""
    prior = data.get("kad_mobile_public")
    state = D._observation_state(data)
    if prior is not None and (type(prior) is not dict or type(prior.get("version")) is not int
            or prior["version"] != 1 or not D._safe_id(prior.get("observation_id"))
            or D._stamp(prior.get("checked_at")) is None):
        return None
    if D._OBSERVATION_STATE not in data:
        return prior, None  # old unmarked envelope is not projectable
    if state is None:
        return None
    if state["result"] == "complete":
        if (prior is None or prior["observation_id"] != state["observation_id"]
                or prior["checked_at"] != state["checked_at"]):
            return None
    elif prior is not None and (prior["observation_id"] == state["observation_id"]
            or D._stamp(prior["checked_at"]) > D._stamp(state["checked_at"])):
        return None
    return prior, state


def _new_envelope(before, observation):
    if not isinstance(before, CaseBefore) or not isinstance(observation, dict):
        return None
    if not all(observation.get(k) is True for k in _PROOFS):
        return None
    if (observation.get("source_url") != before.url or
            D._identity(before.url, before.number) !=
            D._identity(observation.get("source_url"), observation.get("number"))):
        return None
    identity = D._identity(before.url, before.number)
    if identity is None or observation.get("card_id") != identity[0]:
        return None
    stamp = observation.get("checked_at")
    checked = D._stamp(stamp)
    old = D._stamp(before.last_checked)
    if checked is None or (before.last_checked and old is None) or (old and checked < old):
        return None
    generation = D._safe_id(observation.get("observation_id"))
    if not generation:
        return None
    try:
        data = json.loads(before.site_snapshot) if before.site_snapshot else {}
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    previous = _prior_generation(data)
    if previous is None:
        return None
    prior, state = previous
    if (state is not None and state["observation_id"] == generation
            or prior is not None and prior["observation_id"] == generation):
        return None  # generation is local check identity, never an official event ID
    current_state = {"version": 1, "observation_id": generation,
                     "checked_at": stamp, "result": "complete"}
    candidate = {
        "version": 1, "source_url": before.url, "number": identity[1],
        "card_id": identity[0], "checked_at": stamp, "observation_id": generation,
        "participants_complete": True, "hearings_complete": True,
        "participants_explicit_empty": observation.get("participants_explicit_empty") is True,
        "hearings_explicit_empty": observation.get("hearings_explicit_empty") is True,
        "participants": observation.get("participants"),
        "hearings": observation.get("hearings"),
    }
    # Reuse the draft's conservative identity, text and role validation. The
    # caller's evidence flags do not substitute for validating each field.
    try:
        raw = json.dumps({"kad_mobile_public": candidate, D._OBSERVATION_STATE: current_state}, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return None
    projected = D.project_kad_public_details(
        source_url=before.url, case_number=before.number, check_status="ok",
        last_checked=stamp, last_ok=stamp, snapshot_raw=raw,
        capability=D.CAPABILITY, explicit_details_grant=True,
        now=checked, max_age_minutes=1)
    if projected is None or not projected["participants_complete"] or not projected["hearings_complete"]:
        return None

    evidence = _ordinary_source_evidence(candidate["hearings"], projected["hearings"], identity[0])
    if evidence is None:
        return None

    # Store only fields admitted by the pure draft. No raw HTML, INNs, notes,
    # client flags, paths, credentials, or arbitrary unknown input keys.
    roles = {value: key for key, value in D._ROLES.items()}
    candidate["participants"] = [{"role": roles[p["role"]], "name": p["name"]}
                                  for p in projected["participants"]]
    candidate["hearings"] = [{**h, "observed": True} for h in projected["hearings"]]
    if evidence:
        # This optional source evidence is stored atomically with the same
        # check generation. The mobile projection does not expose it.
        candidate["ordinary_source_evidence"] = evidence
    data["kad_mobile_public"] = candidate
    data[D._OBSERVATION_STATE] = current_state
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")), stamp


def _atomic(conn, before, sql, params):
    _memory_only(conn)
    if not isinstance(before, CaseBefore):
        return "rejected"
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(_SELECT, (before.id,)).fetchone()
        if row is None or CaseBefore(*row) != before:
            conn.rollback()
            return "conflict"
        cur = conn.execute(sql, (*params, before.id))
        if cur.rowcount != 1:
            conn.rollback()
            return "conflict"
        conn.commit()
        return "committed"
    except sqlite3.Error:
        conn.rollback()
        raise ObservationError("Synthetic atomic write failed; observation not committed.") from None


def commit_verified_fixture(conn, before, observation):
    """One synthetic transaction for source payload and success status/stamps.

    No application caller. Wrong identity/partial coverage/malformed input
    leaves the previous case unchanged; an authorized failure status is a
    separate explicit operation below, and retains the prior source payload.
    """
    _memory_only(conn)
    prepared = _new_envelope(before, observation)
    if prepared is None:
        return "rejected"
    raw, stamp = prepared
    return _atomic(conn, before,
        "UPDATE cases SET site_snapshot=?,last_checked=?,last_ok=?,check_status='ok',check_error=NULL WHERE id=?",
        (raw, stamp, stamp))


def commit_failure_fixture(conn, before, *, checked_at, status):
    """Prior payload and last successful stamp survive even same-minute failure."""
    _memory_only(conn)
    if not isinstance(before, CaseBefore) or status not in ("partial", "error"):
        return "rejected"
    checked, old = D._stamp(checked_at), D._stamp(before.last_checked)
    if checked is None or (before.last_checked and old is None) or (old and checked < old):
        return "rejected"
    return _atomic(conn, before,
        "UPDATE cases SET last_checked=?,check_status=?,check_error=? WHERE id=?",
        (checked_at, status, "Fixture source verification incomplete"))


def commit_desktop_only_ok_fixture(conn, before, *, checked_at, observation_id):
    """Model desktop OK with mobile coverage unavailable, even same minute.

    Preserve the old mobile envelope and unrelated local fields, but atomically
    revoke its current-generation eligibility. No application caller.
    """
    _memory_only(conn)
    if not isinstance(before, CaseBefore) or D._identity(before.url, before.number) is None:
        return "rejected"
    checked, old = D._stamp(checked_at), D._stamp(before.last_checked)
    generation = D._safe_id(observation_id)
    if (not generation or checked is None or (before.last_checked and old is None)
            or (old and checked < old)):
        return "rejected"
    try:
        data = json.loads(before.site_snapshot) if before.site_snapshot else {}
    except (TypeError, ValueError, RecursionError):
        return "rejected"
    if not isinstance(data, dict):
        return "rejected"
    previous = _prior_generation(data)
    if previous is None:
        return "rejected"
    prior, state = previous
    if (state is not None and state["observation_id"] == generation
            or prior is not None and prior["observation_id"] == generation):
        return "rejected"
    data[D._OBSERVATION_STATE] = {"version": 1, "observation_id": generation,
                                 "checked_at": checked_at, "result": "unavailable"}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return _atomic(conn, before,
        "UPDATE cases SET site_snapshot=?,last_checked=?,last_ok=?,check_status='ok',check_error=NULL WHERE id=?",
        (raw, checked_at, checked_at))
