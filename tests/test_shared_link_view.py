"""Pure local contract tests: no server schema, network, DB or case mutations."""
import pytest

from courtmon.shared_link_view import (canonical_link, complete_view, compare_views,
                                       LinkContractError, LocalLinkView)

GUID = "11111111-2222-3333-4444-555555555555"
MOS_PATH = "/mgs/services/cases/appeal-civil/details/" + GUID
MOS = "https://www.mos-gorsud.ru" + MOS_PATH
KAD = "https://kad.arbitr.ru/Card/" + GUID
VS = "https://www.vsrf.ru/lk/practice/claims/123"
SUDRF = "https://fixture--mo.sudrf.ru/modules.php?"
CLASSIC = "name=sud_delo&name_op=case&srv_num=1&case_id=123&delo_id=1540006"
MODERN = "name=sud_delo&name_op=case&srv_num=1&_uid=" + GUID + "&_deloId=1540006&_new=1"


def test_public_card_canonicalization_drops_mgs_search_data_and_reorders_sudrf():
    assert canonical_link(" http://m.mos-gorsud.ru" + MOS_PATH + "?participant=synthetic-secret ") == MOS
    assert canonical_link(KAD) == KAD
    assert canonical_link("http://vsrf.ru/lk/practice/claims/123/") == VS
    original = canonical_link(SUDRF + CLASSIC)
    assert original == canonical_link(SUDRF + "&".join(reversed(CLASSIC.split("&"))))
    assert canonical_link(original) == original
    assert canonical_link(SUDRF + CLASSIC.replace("&srv_num=1", "")) == original
    assert canonical_link(canonical_link(SUDRF + MODERN)) == canonical_link(SUDRF + MODERN)


def test_distinct_court_selectors_never_collapsed():
    variants = [SUDRF + CLASSIC,
                SUDRF + CLASSIC.replace("srv_num=1", "srv_num=2"),
                SUDRF + CLASSIC.replace("delo_id=1540006", "delo_id=1540004"),
                SUDRF + CLASSIC + "&new=1",
                SUDRF + MODERN,
                SUDRF.replace("fixture--mo", "other--mo") + CLASSIC,
                SUDRF.replace("fixture--mo", "www.fixture.mo") + CLASSIC]
    assert len({canonical_link(v) for v in variants}) == len(variants)


@pytest.mark.parametrize("bad", [
    "https://example.invalid/path",
    "https://mos-gorsud.ru.evil.invalid" + MOS_PATH,
    "https://user@mos-gorsud.ru" + MOS_PATH,
    "https://mos-gorsud.ru:443" + MOS_PATH,
    MOS + "#token",
    MOS.replace("details", "search"),
    MOS.replace(GUID, "synthetic-person"),
    "https://www.mos-gorsud.ru/mgs/cases/docs/content/" + GUID,
    KAD + "?token=private",
    KAD.replace("/Card/", "/PdfDocument/"),
    VS + "?keywords=synthetic-name",
    "https://www.ksrf.ru/Petition/CurrentStatus.php?decNumber=1&fio=synthetic",
    SUDRF + CLASSIC + "&case_id=456",
    SUDRF + CLASSIC + "&_uid=" + GUID,
    SUDRF + CLASSIC + "&delo_id=1540006",
    SUDRF + CLASSIC + "&token=private",
    SUDRF + CLASSIC.replace("case_id=123", "case_id=abc"),
    SUDRF + MODERN.replace(GUID, "synthetic-person"),
    SUDRF + CLASSIC.replace("name_op=case", "name_op=doc"),
    SUDRF.replace(".ru/", ".ru.evil.invalid/") + CLASSIC,
    SUDRF + CLASSIC + "&_deloId=1540006",
    SUDRF + CLASSIC + "&unknown=1",
    MOS + "\nextra",
])
def test_private_search_document_ambiguous_and_lookalike_rejected(bad):
    with pytest.raises(LinkContractError, match="^Unsupported"):
        canonical_link(bad)


def test_complete_view_atomic_monotone_and_idempotent():
    first = complete_view("local-scope-a", 1, [MOS, KAD, MOS + "?participant=synthetic"], complete=True)
    assert len(first.links) == 2
    assert compare_views(None, first).added == first.links
    same = complete_view("local-scope-a", 1, [KAD, MOS], complete=True)
    delta = compare_views(first, same)
    assert delta.view == first and not delta.added and not delta.removed
    newer = complete_view("local-scope-a", 2, [KAD, VS], complete=True)
    delta = compare_views(first, newer)
    assert delta.added == (VS,) and delta.removed == (MOS,)
    # A diff is metadata only; previous remains immutable and no files/DB touched.
    assert first.links == tuple(sorted((MOS, KAD)))
    assert compare_views(newer, complete_view("local-scope-a", 3, [], complete=True)).removed == newer.links


def test_stale_conflicting_wrong_scope_incomplete_or_forged_view_rejected():
    old = complete_view("local-scope-a", 10, [MOS], complete=True)
    for candidate in (complete_view("local-scope-a", 9, [MOS], complete=True),
                      complete_view("local-scope-a", 10, [KAD], complete=True),
                      complete_view("local-scope-b", 11, [MOS], complete=True),
                      LocalLinkView("local-scope-a", 11, ("https://example.invalid/case",)),
                      LocalLinkView("local-scope-a", 11, (MOS, MOS))):
        with pytest.raises(LinkContractError):
            compare_views(old, candidate)
    for complete, raw in ((False, []), (1, []), (True, [MOS, "invalid"])):
        with pytest.raises(LinkContractError):
            complete_view("local-scope-a", 11, raw, complete=complete)
    for revision in (-1, True, 2**63, 1.0, "11"):
        with pytest.raises(LinkContractError):
            complete_view("local-scope-a", revision, [], complete=True)
    assert old.links == (MOS,)


def test_large_local_view_has_no_case_count_cap():
    urls = [f"https://www.vsrf.ru/lk/practice/claims/{i}" for i in range(1, 1202)]
    view = complete_view("scope", 1, urls + urls[:4], complete=True)
    assert len(view.links) == 1201
