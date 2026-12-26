"""Offline conformance examples only. Run explicitly from this directory."""
from datetime import date
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator

HERE = Path(__file__).parent


def require(condition):
    if not condition:
        raise ValueError("unsupported or inconsistent synthetic view")


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: require(False),
                      parse_float=lambda _: require(False))


def read(name):
    return decode((HERE / (name + ".json")).read_text(encoding="utf-8"))


SCHEMA = read("view.schema")
Draft202012Validator.check_schema(SCHEMA)
SHAPE = Draft202012Validator(SCHEMA)


def check(view, ack, now, floor):
    """ack is an independently supplied current fixture, never part of view."""
    require(SHAPE.is_valid(view) and type(view["revision"]) is int)
    require(set(ack) == {"root", "revision", "state", "validUntil", "bindings", "observations"})
    require(all(type(x) is int for x in (ack["revision"], now, floor, ack["validUntil"])))
    require(ack["state"] == "acknowledged" and now < ack["validUntil"])
    require(view["selectionRoot"] == ack["root"] and view["revision"] == ack["revision"] > floor)
    bindings, observations = ack["bindings"], ack["observations"]
    refs, used, identities = set(), set(), set()
    for card in view["cards"]:
        ref, obs, identity = card["caseRef"], card["observationRef"], card["identity"]
        require(ref not in refs and obs not in used)
        refs.add(ref)
        used.add(obs)
        require(bindings.get(ref) == {"identity": identity, "observationRef": obs})
        url = identity["canonicalUrl"]
        if identity["kind"] == "KAD":
            require(url.rsplit("/", 1)[1] == identity["docketUuid"])
            key = ("KAD", identity["docketUuid"], identity["sourceProceedingId"])
        else:
            key = ("MGS", url)  # two UIDs for the same card are a conflict
        require(key not in identities)
        identities.add(key)
        require(obs in observations)
        evidence = observations[obs]
        require(all(type(evidence[k]) is int for k in ("revision", "observedAt", "validUntil")))
        require(evidence["observedAt"] <= now < evidence["validUntil"])
        require(evidence["complete"] is True)
        expected = {k: v for k, v in card.items() if k not in ("caseRef", "observationRef")}
        expected.update(root=ack["root"], revision=ack["revision"],
                        observedAt=evidence["observedAt"], validUntil=evidence["validUntil"])
        require(expected == evidence)
        rows, slots, unknown = set(), set(), set()
        for hearing in card["hearings"]:
            day, clock = hearing["date"], hearing["time"]["value"]
            require(date.fromisoformat(day).isoformat() == day)
            require(hearing["sourceRow"] not in rows)
            rows.add(hearing["sourceRow"])
            require((day, clock) not in slots and day not in unknown)
            if clock is None:
                require(not any(d == day for d, _ in slots))
                unknown.add(day)
            slots.add((day, clock))
    require(refs == set(bindings) and used == set(observations))
    return view["revision"]  # no cache writes or partial output


def change(data, path, value):
    keys = path.split("/")
    for k in keys[:-1]:
        data = data[int(k)] if isinstance(data, list) else data[k]
    data[keys[-1]] = value


class Contract(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(check(read("candidate"), read("ack"), 120, 6), 7)

    def test_order_independent(self):
        view = read("candidate")
        view["cards"].reverse()
        self.assertEqual(check(view, read("ack"), 120, 6), 7)

    def test_duplicate_json_key(self):
        with self.assertRaises(ValueError):
            decode('{"identity":{"kind":"MGS","kind":"KAD"}}')

    def test_replay(self):
        view, ack = read("candidate"), read("ack")
        floor = check(view, ack, 120, 6)
        with self.assertRaises(ValueError):
            check(view, ack, 120, floor)

    def test_replaced_selection(self):
        ack = read("ack")
        ack.update(root="selection-beta", revision=8)
        with self.assertRaises(ValueError):
            check(read("candidate"), ack, 120, 6)

    def test_new_revision_requires_current_observations(self):
        view, ack = read("candidate"), read("ack")
        view["revision"] = ack["revision"] = 8
        with self.assertRaises(ValueError):
            check(view, ack, 120, 7)
        for source in ack["observations"].values():
            source["revision"] = 8
        self.assertEqual(check(view, ack, 120, 7), 8)

    def test_old_evidence_under_replacement_root(self):
        view, ack = read("candidate"), read("ack")
        view["selectionRoot"] = ack["root"] = "selection-beta"
        with self.assertRaises(ValueError):
            check(view, ack, 120, 6)

    def test_absent_kad_id(self):
        for key in ("docketUuid", "sourceProceedingId"):
            view = read("candidate")
            del view["cards"][2]["identity"][key]
            with self.assertRaises(ValueError):
                check(view, read("ack"), 120, 6)

    def test_reject_decimal_revision_at_decode(self):
        with self.assertRaises(ValueError):
            decode('{"revision":7.0}')

    def test_swapped_hearings(self):
        view = read("candidate")
        a, b = view["cards"][:2]
        a["hearings"], b["hearings"] = b["hearings"], a["hearings"]
        with self.assertRaises(ValueError):
            check(view, read("ack"), 120, 6)

    def test_incomplete_card_set(self):
        view = read("candidate")
        view["cards"].pop()
        with self.assertRaises(ValueError):
            check(view, read("ack"), 120, 6)


def negative(edits):
    def test(self):
        values = {"view": read("candidate"), "ack": read("ack"), "now": 120, "floor": 6}
        for path, replacement in edits.items():
            change(values, path, replacement)
        with self.assertRaises(ValueError):
            check(**values)
    return test


for label, edits in json.loads((HERE / "reject.json").read_text(encoding="utf-8"), object_pairs_hook=unique).items():
    setattr(Contract, "test_reject_" + label, negative(edits))

if __name__ == "__main__":
    unittest.main()
