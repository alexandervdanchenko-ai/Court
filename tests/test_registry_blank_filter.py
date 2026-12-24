# Synthetic cases only; no database or application instance.
from courtmon.ui_main import _registry_matches_text


FIELDS = ("client", "number", "uid", "court_name", "parties", "notes", "result", "opponent")


def _previous(case, groups_of, text):
    hay = " ".join([str(case[k] or "") for k in FIELDS] + [g for _i, g in groups_of.get(case["id"], [])]).lower()
    return not text or text in hay


class CountingCase(dict):
    reads = 0

    def __getitem__(self, key):
        self.reads += 1
        return super().__getitem__(key)


def _case(cid):
    return CountingCase(id=cid, client="CLIENT", number="123", uid=None, court_name="COURT",
                        parties="P1 P2", notes="long note " * 1000, result=0, opponent="OPP")


def test_blank_filter_avoids_all_search_field_reads_at_registry_scale():
    for size in (170, 500):
        cases = [_case(i) for i in range(size)]
        groups = {i: [(1, "GROUP")] for i in range(size)}
        assert all(_previous(c, groups, "") for c in cases)
        assert sum(c.reads for c in cases) == 9 * size
        for c in cases:
            c.reads = 0
        assert all(_registry_matches_text(c, groups, "") for c in cases)
        assert sum(c.reads for c in cases) == 0


def test_nonblank_filter_retains_exact_previous_matching():
    cases = [_case(1), _case(2)]
    groups = {1: [(1, "Group Alpha"), (2, "Group Beta")]}
    for raw in ("", "  ", "CLIENT", "123", "client 123", "p1 p2", "group alpha group beta",
                "opp group", "0", "absent", "long note", "COURT"):
        text = raw.lower().strip()
        assert [_registry_matches_text(c, groups, text) for c in cases] == [
            _previous(c, groups, text) for c in cases]
