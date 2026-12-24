"""Commercial-specific date-only hearing regressions, synthetic sources only."""
from datetime import datetime
from unittest.mock import patch
from courtmon.db import Database
from courtmon import monitor
from courtmon.sudrf import CaseCard, Event

URL = "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=777"
HEARING = "Судебное заседание"
MOVEMENT = "движение дела"


class Clock(datetime):
    @classmethod
    def now(cls, *args, **kwargs):
        return cls(2026, 12, 24, 12)


def test_date_only_today_prevents_false_final_state():
    db = Database(":memory:")
    try:
        cid = db.save_case(dict(category="fixture", number="2-7777/2026", monitored=1, url=URL))
        db.update_case_fields(cid, state="В производстве")
        card = CaseCard(url=URL, number="2-7777/2026",
                       events=[Event(HEARING, "24.12.2026", "")],
                       tabs=[MOVEMENT], info={"Результат рассмотрения": "Иск удовлетворен"})
        with patch.object(monitor, "datetime", Clock):
            monitor.apply_card(db, db.case(cid), card, None, download_acts=False)
        actual = db.case(cid)
        assert actual["next_hearing"] == "2026-12-24"
        assert actual["state"] == "В производстве"
    finally:
        db.conn.close()


def test_highcourt_partial_snapshot_preserves_date_only_fallback():
    from courtmon import highcourts as H
    number = "5-КГ26-1-К2"
    url = H.VSRF + "/lk/practice/claims/fixture"
    db = Database(":memory:")
    try:
        cid = db.save_case(dict(category="Гражданское дело (ГПК РФ)", number=number, monitored=1, url=url))
        complete = H.parse_vsrf_card(
            f"<h1>Карточка производства</h1><div>{number}</div><div>Жалоба</div>"
            "<div>01.06.2026</div><div>Ключевые сведения</div>"
            "<div>Суд 1-й инстанции:</div><div>Первый районный суд</div>"
            "<div>Номер дела 1-й инстанции: 2-1/2026</div>"
            "<div>Участники</div><div>В интересах:</div><div>Учебный заявитель</div>"
            "<div>Ход рассмотрения</div><div>1</div><div>10.07.2026</div>"
            "<div>Отказано в передаче жалобы</div>", url)
        partial = H.parse_vsrf_card(
            f"<h1>Карточка производства</h1><div>{number}</div><div>Жалоба</div>"
            "<div>01.06.2026</div><div>Ключевые сведения</div>"
            "<div>Суд 1-й инстанции:</div><div>Первый районный суд</div>"
            "<div>Номер дела 1-й инстанции: 2-1/2026</div>", url)
        with patch.object(monitor, "datetime", Clock):
            monitor.apply_card(db, db.case(cid), complete, None, download_acts=False)
            db.update_case_fields(cid, next_hearing="2026-12-24")
            monitor.apply_card(db, db.case(cid), partial, None, download_acts=False)
        actual = db.case(cid)
        assert actual["check_status"] == monitor.CHECK_PARTIAL
        assert actual["next_hearing"] == "2026-12-24"
    finally:
        db.conn.close()
