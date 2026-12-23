"""Синтетический состав КАД: 500 строк, одноимённые участники, явный доверитель, локальный фильтр."""
import os
import sqlite3

import pytest

from courtmon import arb, arb_participants as AP, case_parties as P, kad


class DB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.cases = {
            1: dict(id=1, number="А40-1/2026", uid="", url="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001",
                    client="Иванов Иван Иванович", category="Арбитражное дело (АПК РФ)", court_name="Тестовый арбитражный суд",
                    parties="", site_snapshot=None, judge="", notes="не менять"),
            2: dict(id=2, number="А40-2/2026", uid="", url="", client="", category="Арбитражное дело (АПК РФ)",
                    court_name="Тестовый арбитражный суд", parties="", site_snapshot=None, judge="")
        }
        self.writes = []
        P.ensure(self)

    def case(self, cid):
        return dict(self.cases[cid]) if cid in self.cases else None

    def update_case_fields(self, cid, **fields):
        self.writes.append(fields)
        self.cases[cid].update(fields)

    def get_setting(self, key, default=""):
        return default


def _html():
    def li(name, inn=""):
        return f'<li><span><a>{name}</a><span class="js-rolloverHtml">{"ИНН: " + inn if inn else ""}</span></span></li>'
    groups = []
    sizes = [("plaintiffs", 170), ("defendants", 170), ("third", 160)]
    for role, size in sizes:
        names = [li("Иванов Иван Иванович", "100000000001"), li("Иванов Иван Иванович", "100000000002"),
                 li("Иванов Иван Иванович", "100000000002")]
        names += [li(f"ООО Тестовая организация, группа {role} {i:03d}", f"{2000000000+i:010d}") for i in range(size - 3)]
        groups.append(f'<td class="{role}"><ul>{"".join(names)}</ul></td>')
    return ('<div class="b-case-header"><span class="js-case-header-case_num">А40-1/2026</span></div>'
            '<div id="gr_case_partps"><table><tbody><tr>' + ''.join(groups) + '</tr></tbody></table></div>')


def _parsed():
    return kad.parse_card(_html(), "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001")


def test_kad_parses_500_occurrences_including_same_name_same_role_and_inn():
    card = _parsed()
    assert len(card.parties) == 500
    assert AP.role_counts(card.parties) == {"Истец/заявитель": 170, "Ответчик/должник": 170, "Третье лицо": 160}
    matches = [p for p in card.parties if p[1] == "Иванов Иван Иванович"]
    assert len(matches) == 9
    assert matches.count(("Истец/заявитель", "Иванов Иван Иванович", "100000000002")) == 2


def test_participants_snapshot_import_and_recheck_preserve_every_occurrence():
    db = DB(); card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    assert len(P.site_rows(db.case(1))) == 500
    assert P.import_from_case(db, db.case(1)) == 500
    rows = P.items(db, 1)
    assert len(rows) == 500 and len({r["id"] for r in rows}) == 500
    assert not P.marked_clients(db, 1)
    assert P.import_from_case(db, db.case(1)) == 0
    assert len(P.items(db, 1)) == 500
    chosen = rows[0]
    P.save(db, 1, {"note": "Собственные реквизиты", "inn": "123456789012"}, pid=chosen["id"])
    assert P.import_from_case(db, db.case(1)) == 0
    assert P.get(db, chosen["id"])["note"] == "Собственные реквизиты"
    assert P.get(db, chosen["id"])["inn"] == "123456789012"


def test_repeated_check_no_writes_and_empty_card_preserves_last_good_participants():
    db = DB(); card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    writes = len(db.writes)
    assert arb._apply_events(db, db.case(1), card, False) == []
    assert len(db.writes) == writes
    card.parties = []
    assert arb._apply_events(db, db.case(1), card, False) == []
    assert len(P.site_rows(db.case(1))) == 500 and len(db.writes) == writes


def test_change_message_contains_counts_not_list_of_participants():
    db = DB()
    card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    card.parties.append(("Иное лицо", "Новый участник секретное имя", ""))
    changes = arb._apply_events(db, db.case(1), card, False)
    assert len(changes) == 1 and "501" in changes[0][1]
    assert "секретное имя" not in changes[0][1] and "Иванов" not in changes[0][1]
    assert len(changes[0][1]) < 250


def test_no_name_only_merge_or_applicant_guess_and_cross_case_update_rejected():
    db = DB(); card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    manual = P.save(db, 1, {"role": "Истец/заявитель", "kind": "person", "last_name": "Иванов",
                            "first_name": "Иван", "middle_name": "Иванович", "note": "Мои сведения"})
    assert P.import_from_case(db, db.case(1)) == 500 and len(P.items(db, 1)) == 501
    assert P.get(db, manual)["note"] == "Мои сведения"
    assert P.mos_applicant(db, db.case(1)) is None
    P.save(db, 1, {"is_client": 1}, pid=manual)
    assert P.mos_applicant(db, db.case(1))["last"] == "Иванов"
    other = next(r for r in P.items(db, 1) if r["id"] != manual)
    P.save(db, 1, {"is_client": 1}, pid=other["id"])
    assert P.mos_applicant(db, db.case(1)) is None   # несколько — только явный выбор
    assert P.mos_applicant(db, db.case(1), party_id=manual)["last"] == "Иванов"
    assert P.mos_applicant(db, db.case(2), party_id=manual) is None
    with pytest.raises(ValueError):
        P.save(db, 2, {"note": "Неверное дело"}, pid=manual)
    assert P.get(db, manual)["note"] == "Мои сведения"


def test_legacy_auto_marked_client_requires_user_reaffirmation():
    db = DB()
    pid = P.save(db, 1, {"role": "Истец", "kind": "person", "last_name": "Иванов", "is_client": 1},
                 source="сайт суда")
    assert P.mos_applicant(db, db.case(1)) is None
    P.save(db, 1, {"is_client": 1}, pid=pid, confirmed_client=True)
    assert P.mos_applicant(db, db.case(1))["last"] == "Иванов"


def test_subcase_requires_explicit_mark_and_exact_unambiguous_name():
    db = DB(); card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    assert arb._client_names(db, db.case(1)) == set()
    # Девять одноимённых строк: даже если одна локальная запись отмечена, текст акта этого не различает.
    P.save(db, 1, {"role": "Истец", "kind": "person", "last_name": "Иванов", "first_name": "Иван",
                   "middle_name": "Иванович", "is_client": 1})
    assert not arb._client_names(db, db.case(1))
    unique = "ООО Тестовая организация, группа plaintiffs 000"
    P.save(db, 1, {"role": "Истец", "kind": "org", "org_name": unique, "is_client": 1})
    names = arb._client_names(db, db.case(1))
    assert names == {AP.identity_text(unique)}
    assert arb._involves_client({"applicant": unique}, names)
    assert not arb._involves_client({"applicant": unique + " плюс"}, names)


def test_legacy_kad_roles_with_slashes_and_commas_remain_separate():
    db = DB()
    db.cases[1]["parties"] = "Истец/заявитель: ООО Тест, филиал; Ответчик/должник: Иванов Иван Иванович; Ответчик/должник: Иванов Иван Иванович"
    rows = P.site_rows(db.case(1))
    assert len(rows) == 3 and rows[0][1] == "ООО Тест, филиал"
    assert P.import_from_case(db, db.case(1)) == 3
    assert len(P.items(db, 1)) == 3


_APP = None


def _qt_app():
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication([])
    return _APP


def test_500_participant_ui_role_filter_search_and_duplicate_identity():
    from courtmon.ui_case_parties import PartiesWindow
    app = _qt_app()
    db = DB(); card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    w = PartiesWindow(db, 1)
    assert w.list.count() == 500 and w.site.model.rowCount() == 500
    w.role_filter.setCurrentIndex(w.role_filter.findData("Ответчик/должник"))
    assert w.list.count() == 170
    w.search.setText("100000000002")
    assert w.list.count() == 2
    assert w.list.item(0).text() != w.list.item(1).text()
    assert w.list.item(0).data(256) != w.list.item(1).data(256)
    w.site.roles.setCurrentIndex(w.site.roles.findData("Третье лицо"))
    assert w.site.model.rowCount() == 160
    w.site.query.setText("Иванов")
    assert w.site.model.rowCount() == 3
    w.search.clear(); w.role_filter.setCurrentIndex(0)
    assert w.list.count() == 500
    w.show(); app.processEvents()
    assert w.width() <= app.primaryScreen().availableGeometry().width() and w.height() <= app.primaryScreen().availableGeometry().height()
    w.close()


def test_shorter_site_result_is_flagged_and_local_records_preserved():
    db = DB(); card = _parsed()
    arb._apply_events(db, db.case(1), card, True)
    P.import_from_case(db, db.case(1))
    card.parties = card.parties[:50]
    arb._apply_events(db, db.case(1), card, False)
    assert len(P.site_rows(db.case(1))) == 50
    assert "возможна неполная" in AP.snapshot_note(db.case(1))
    assert len(P.items(db, 1)) == 500    # официальный краткий список не удаляет локальные реквизиты
