"""Pure public-source schema5 projection tests, no database/network/credentials."""
import json
import unittest

from courtmon.public_case_details import project_details

MOS = "https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/11111111-2222-3333-4444-555555555555"
SUD = "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123"
KAD = "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"


def event(name="Предварительное судебное заседание", time="09:35", place="Зал 12", **kwargs):
    return dict(name=name, event_date="25.12.2026", event_time=time, place=place, removed=0,
                missing_since=None, **kwargs)


def project(parties=None, tabs=None, **changes):
    snap = {"number": "2-123/2026", "parties": parties if parties is not None else [
        ["ИСТЕЦ", "Иванов И.И."], ["ОТВЕТЧИК", "ООО Учебное общество"]],
        "tabs": tabs if tabs is not None else ["ДЕЛО", "СТОРОНЫ", "ДВИЖЕНИЕ ДЕЛА"],
        "info": {"частная заметка": "не отправлять"}, "acts": ["не отправлять"]}
    data = dict(source_url=SUD, case_number="2-123/2026", next_hearing="2026-12-25 09:35",
                snapshot_raw=json.dumps(snap, ensure_ascii=False), check_status="ok",
                last_checked="2026-12-23 08:30", last_ok="2026-12-23 08:31", events=[event()])
    data.update(changes)
    return project_details(**data)


class PublicDetailsTests(unittest.TestCase):
    def test_public_source_projection_has_only_exact_fields(self):
        value = project()
        self.assertEqual(value, {
            "hearing_type": "preliminary", "hearing_date": "2026-12-25", "hearing_time": "09:35",
            "room": "Зал 12", "plaintiffs": ["Иванов И.И."],
            "defendants": ["ООО Учебное общество"], "participants_complete": True})
        self.assertNotIn("не отправлять", str(value))
        self.assertNotIn("total", str(value))

    def test_source_validation_rejects_unproven_paths(self):
        for url in (KAD, None, "http://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123",
                    MOS + "?participant=private", "https://mos-gorsud.ru.evil.example/" + MOS.split("ru/")[1],
                    "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=doc&case_id=123",
                    SUD + "&token=private", SUD + "&case_id=999",
                    "https://user@fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123",
                    "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=0"):
            with self.subTest(kind="url"):
                self.assertIsNone(project(source_url=url))
        self.assertEqual(project(source_url=MOS)["defendants"], ["ООО Учебное общество"])

    def test_snapshot_wrong_number_stale_failed_or_malformed_is_unavailable(self):
        for condition in (dict(case_number="2-124/2026"), dict(check_status="error"),
                          dict(check_status="partial"), dict(last_ok="2026-12-22 08:00"),
                          dict(last_ok=""), dict(snapshot_raw="{broken"), dict(snapshot_raw="[]"),
                          dict(snapshot_raw=json.dumps({"number":"2-123/2026","parties":[],"tabs":[],"miss":1}))):
            self.assertIsNone(project(**condition))

    def test_unpublished_or_unknown_roles_and_private_extras_not_exported(self):
        parties = [["ИСТЕЦ", "Информация скрыта"], ["ИСТЕЦ", "Петров П.П. ИНН 1234567890"],
                   ["ИСТЕЦ", "Петров П.П. user@example.invalid"], ["ОТВЕТЧИК", "ООО Учебное"],
                   ["ТРЕТЬЕ ЛИЦО", "Третье лицо"], ["УЧАСТНИК", "Неизвестная роль"],
                   ["СОИСТЕЦ", "Сидоров С.С."], ["АДМИНИСТРАТИВНЫЙ ИСТЕЦ", "Смирнов С.С."],
                   ["ОТВЕТЧИК", "Павлов П.П.\u202e"], ["ОТВЕТЧИК", "ООО Учебное"]]
        value = project(parties=parties, events=[event(place="Личное примечание: +7 999 999 99 99")])
        self.assertEqual(value["plaintiffs"], ["Сидоров С.С.", "Смирнов С.С."])
        self.assertEqual(value["defendants"], ["ООО Учебное"])
        self.assertFalse(value["participants_complete"])
        self.assertEqual(value["room"], "")

    def test_moscow_card_has_public_named_parties_but_no_verified_party_tab(self):
        value = project(source_url=MOS, tabs=["ДВИЖЕНИЕ ДЕЛА"])
        self.assertEqual(value["plaintiffs"], ["Иванов И.И."])
        self.assertFalse(value["participants_complete"])

    def test_no_artificial_count_limit(self):
        names = [["ИСТЕЦ", "ООО Учебный истец " + str(i)] for i in range(1500)]
        value = project(parties=names + [["ОТВЕТЧИК", "ООО Учебный ответчик"]])
        self.assertEqual(len(value["plaintiffs"]), 1500)
        self.assertTrue(value["participants_complete"])

    def test_missing_time_not_invented_midnight(self):
        value = project(next_hearing="2026-12-25 00:00", events=[event(time="", name="Беседа")])
        self.assertEqual(value["hearing_date"], "2026-12-25")
        self.assertIsNone(value["hearing_time"])
        self.assertEqual(value["hearing_type"], "conversation")
        value = project(next_hearing="2026-12-25 00:00", events=[event(time="00:00")])
        self.assertEqual(value["hearing_time"], "00:00")
        value = project(events=[event(time="9:35")])
        self.assertEqual(value["hearing_time"], "09:35")

    def test_event_ambiguity_removed_or_manual_date_does_not_pass(self):
        cases = [dict(events=[event(place="Зал 1"), event(place="Зал 2")]),
                 dict(events=[dict(event(), removed=1)]), dict(events=[dict(event(), missing_since="2026-12-22")]),
                 dict(next_hearing="2027-01-12 09:35"), dict(events=[event(name="Документ: протокол заседания")]),
                 dict(events=[event(name="Местонахождение дела в зале заседания")])]
        for conditions in cases:
            with self.subTest(category="unproven"):
                value = project(**conditions)
                self.assertIsNone(value["hearing_date"])
                self.assertEqual(value["hearing_type"], "unknown")
                self.assertEqual(value["room"], "")

    def test_all_procedural_types(self):
        for name, expected in [("Судебное заседание","hearing"),("Собеседование","interview"),
                               ("Подготовка дела","preparation"),("Беседа","conversation")]:
            self.assertEqual(project(events=[event(name=name)])["hearing_type"], expected)


if __name__ == "__main__":
    unittest.main()
