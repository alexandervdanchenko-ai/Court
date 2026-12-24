from courtmon.kad_bankruptcy_scope import normalize_snapshot

CARD = "11111111-1111-4111-8111-111111111111"
NUMBER = "A40-99999/2027"


def event(eid="event-1", instance="inst-1", **changes):
    return {"instance_id": instance, "event_id": eid, "kind": "order",
            "subject": "Claim", "event_date": "2027-01-03",
            "hearing_date": "2027-01-10", "hearing_time": "12:30",
            "room": "404", "act_ids": ["act-1"], **changes}


def filing(incoming="incoming-1", people=("person-1",), events=None, **changes):
    return {"incoming_id": incoming, "participant_ids": list(people),
            "subject": "Claim", "events_complete": True,
            "events": [event()] if events is None else events, **changes}


def envelope(*items, **changes):
    return {"card_id": CARD, "number": NUMBER, "coverage": "all",
            "complete": True, "filings": list(items), **changes}


def normalize(raw, **kwargs):
    return normalize_snapshot(raw, card_id=CARD, number=NUMBER, **kwargs)


def test_same_claimant_same_title_same_date_separate_incoming_filings():
    s = normalize(envelope(filing("incoming-1"), filing("incoming-2")),
                  client_ids=["person-1"])
    assert s.complete and len(s.filings) == len(s.events) == 2
    assert {e.key for e in s.events} == {("incoming-1", "inst-1", "event-1"),
                                       ("incoming-2", "inst-1", "event-1")}
    assert all(f.client_involved for f in s.filings)
    assert len(s.act_links()) == 2


def test_identical_display_names_never_match_unselected_person_id():
    s = normalize(envelope(filing("incoming-1", ["same-name-id-1"]),
                           filing("incoming-2", ["same-name-id-2"])),
                  client_ids=["same-name-id-1"])
    assert [f.client_involved for f in s.filings] == [True, False]
    assert not any(f.client_involved for f in normalize(envelope(
        filing("incoming-1", ["same-name-id-1"]), filing("incoming-2", ["same-name-id-2"]))).filings)


def test_separate_instances_and_each_event_in_incoming_chronology():
    s = normalize(envelope(filing(events=[
        event("event-1", "inst-1", kind="appointment"),
        event("event-2", "inst-1", kind="adjournment"),
        event("event-1", "inst-2", kind="result"),
    ])))
    assert s.complete and len(s.events) == 3
    assert {e.kind for e in s.events} == {"appointment", "adjournment", "result"}
    assert len(s.act_links()) == 3


def test_pages_overlap_idempotent_and_same_parent_disjoint_child_page():
    f1 = filing(events=[event("event-1")])
    f2 = filing(events=[event("event-1"), event("event-2")])
    s = normalize(envelope(f1, f2, f1))
    assert s.complete and len(s.filings) == 1 and len(s.events) == 2
    assert normalize(envelope(f1, f2), previous=s) == s


def test_filtered_coverage_and_partial_nested_history_keep_previous_unconfirmed():
    old = normalize(envelope(filing("incoming-1"), filing("incoming-2")))
    new = normalize(envelope(filing("incoming-1", events=[], events_complete=False),
                             coverage="filtered"), previous=old)
    assert not new.complete
    assert {f.incoming_id: f.observed for f in new.filings} == {
        "incoming-1": True, "incoming-2": False}
    assert len(new.events) == 2 and not any(e.observed for e in new.events)
    assert {"partial-or-filtered", "partial-incoming-history"} <= set(new.issues)


def test_missing_former_record_is_never_deletion_even_complete_snapshot():
    old = normalize(envelope(filing("incoming-1"), filing("incoming-2")))
    new = normalize(envelope(filing("incoming-1")), previous=old)
    assert new.complete
    assert len(new.filings) == 2 and len(new.events) == 2
    assert [e.observed for e in new.events] == [True, False]


def test_empty_without_explicit_proof_and_wrong_card_fail_closed():
    old = normalize(envelope(filing()))
    for raw in [None, envelope(card_id="other"), envelope(number="wrong"), {},
                envelope(), envelope(filings=None)]:
        new = normalize(raw, previous=old)
        assert not new.complete and len(new.events) == 1
        assert not new.events[0].observed
    proven_empty = normalize(envelope(explicit_empty=True), previous=old)
    assert proven_empty.complete and not proven_empty.events[0].observed


def test_wrong_previous_identity_not_imported():
    wrong = normalize_snapshot(envelope(card_id="another"), card_id="another",
                               number=NUMBER)
    s = normalize(None, previous=wrong)
    assert not s.complete and not s.filings and not s.events


def test_missing_or_foreign_parent_instance_event_id_never_invented():
    invalid = [filing(incoming=""), filing("missing-instance", events=[event(instance="")]),
               filing("missing-event", events=[event(eid="")]),
               filing("foreign-parent", events=[event(incoming_id="wrong")])]
    s = normalize(envelope(*invalid))
    assert not s.complete and not s.events
    assert "wrong-incoming-scope" in s.issues
    assert "invalid-source-id" in s.issues


def test_conflicting_parent_or_event_rejected_without_overwriting_previous():
    old = normalize(envelope(filing()))
    conflicting = normalize(envelope(filing(), filing(events=[event(subject="different")])),
                            previous=old)
    assert not conflicting.complete and conflicting.events[0].subject == "Claim"
    assert not conflicting.events[0].observed
    assert "conflicting-event" in conflicting.issues
    parent_conflict = normalize(envelope(filing(), filing(people=["different"])),
                                previous=old)
    assert not parent_conflict.complete and not parent_conflict.filings[0].observed
    assert not parent_conflict.events[0].observed
    assert "conflicting-filing" in parent_conflict.issues


def test_conflict_without_previous_no_arbitrary_winner():
    s = normalize(envelope(filing(events=[event(), event(subject="conflict")])))
    assert not s.complete and not s.events


def test_date_only_and_publication_date_not_used_as_appointment():
    s = normalize(envelope(filing(events=[
        event("date-only", hearing_time=None),
        event("publication-only", hearing_date=None, hearing_time=None),
    ])))
    assert s.complete
    assert s.events[0].hearing_date == "2027-01-10" and s.events[0].hearing_time is None
    assert s.events[1].event_date == "2027-01-03" and s.events[1].hearing_date is None


def test_invalid_clock_or_date_and_missing_act_list_fail_closed():
    for row in [event(hearing_time="25:10"), event(hearing_date="2027-02-31"),
                event(hearing_date=None), event(act_ids=None)]:
        s = normalize(envelope(filing(events=[row])))
        assert not s.complete and not s.events


def test_client_selection_recomputed_even_on_stale_snapshot():
    old = normalize(envelope(filing()), client_ids=["person-1"])
    new = normalize(None, previous=old, client_ids=["other-id"])
    assert old.filings[0].client_involved
    assert not new.filings[0].client_involved and not new.filings[0].observed
