"""Папка «_ВХОДЯЩИЕ»: классификация, разбор, опись, привязка папок, индекс поиска."""
import json
from pathlib import Path

import pytest

from courtmon import folders as FD
from courtmon import inbox as IB
from courtmon.db import Database

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name, section, conf", [
    ("2026-10-09 Решение (изготовлено в окончательной форме 01.10.2026) от 06.04.2026.doc", "03", "high"),
    ("Дело 02-6633_2025. Решение. документ - оригинал.doc", "03", "high"),
    ("Дело 02-6633_2025. Апелляционная жалоба. документ - оригинал.pdf", "07", "high"),
    ("Апелляционное определение 2026 год.pdf", "03", "high"),
    ("Заявление о выдаче решения.docx", "05", "high"),
    ("Ходатайство о выдаче апелляционного определения.docx", "05", "high"),
    ("Заявление об уточнении.docx", "01", "high"),
    ("Расчет исковых требований.docx", "01", "high"),
    ("Возражения ПНКС.pdf", "04", "medium"),
    ("ВОЗРАЖЕНИЯ на отзыв.doc", "05", "high"),
    ("Постановление о возбуждении исполнительного производства №2655862477055-ИП.pdf", "08", "high"),
    ("Жалоба председателю мотивированное решение 02-4817-2026.pdf", "09", "high"),
    ("Заявление об ускорении МГС 33-25527-2026.docx", "09", "high"),
    ("Доверенность на представителя.pdf", "00", "high"),
    ("ПКО-1.pdf", "10", "medium"),
    ("Скрины переписки.pdf", "02", "medium"),
    ("Стенограмма заседания 28.09.2026 Горбатюк.docx", "06", "high"),
    ("Проект РЕШЕНИЯ от 23.12.2025.docx", "", "low"),
    ("Письмо со штампом ЭП 142.pdf", "", "low"),
])
def test_classify_by_name(name, section, conf):
    c = IB.classify(name)
    assert (c["section"], c["confidence"]) == (section, conf)


def test_classify_text_and_ours():
    # имя ничего не говорит — судебный акт распознаётся по тексту
    c = IB.classify("L___80409416642174___20260120.pdf", "Р Е Ш Е Н И Е\nИменем Российской Федерации\nТушинский районный суд")
    assert c["section"] == "03" and c["confidence"] == "medium"
    # «отзыв» с подписью нашего представителя — к нашим документам
    c = IB.classify("Отзыв на иск окончательный вариант.docx", "… Представитель по доверенности А.В. Данченко", "Данченко")
    assert c["section"] == "05"
    assert IB.classify("Отзыв на иск.docx", "Представитель ответчика Иванов", "Данченко")["section"] == "04"


def test_dates():
    assert IB.date_from_name("Повестка 13.10.26.pdf") == "2026-10-13"
    assert IB.date_from_name("2026-10-09 Решение от 06.04.2026.doc") == "2026-10-09"
    assert IB.date_from_name("Без даты.pdf") is None


def _make(folder: Path, rel, data=b"x"):
    p = folder / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def _db(tmp_path, monkeypatch):
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    db = Database(tmp_path / "home" / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "02-2212/2026", "client": "Саликов",
                        "court_id": court, "parties": "Истец: Саликов А.О.; Ответчик: ИП Власов Д.А.", "monitored": 0})
    return db, cid


def test_sort_folder_moves_journal_rollback_and_acts(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    case = tmp_path / "001 ДЕЛА" / "Саликов трудовые" / "ИП Власов"
    _make(case, "Исковое заявление.docx", b"isk")
    inbox = case / IB.inbox_name()
    act = _make(inbox, "2026-10-09 Решение от 06.04.2026.doc", b"act")
    _make(inbox, "Доверенность.pdf", b"dov")
    _make(inbox, "копия иска.docx", b"isk")                     # точная копия имеющегося файла
    _make(inbox, "Письмо со штампом ЭП.pdf", b"post")           # остаётся с предложением
    _make(inbox, "Запись 15.10.2026.m4a", b"audio")
    db.update_case_fields(cid, folder=str(case))
    db.add_act(cid, "Решение", "https://x/1", str(act))
    (case / "Анализ дела.md").write_text("Сводка\n\n## Реестр проанализированных файлов\n\n<!-- courtmon-registry: "
                                         + json.dumps({"version": 1, "files": {
                                             str(Path(IB.inbox_name()) / act.name): {"size": 3, "modified": "x",
                                                                                      "status": "ok"}}},
                                                      ensure_ascii=False) + " -->\n", encoding="utf-8")
    plan = IB.sort_folder(case, db, dry_run=True)
    assert {m["file"] for m in plan["moves"]} == {act.name, "Доверенность.pdf", "Запись 15.10.2026.m4a"}
    assert act.exists()                                          # план ничего не меняет
    r = IB.sort_folder(case, db)
    assert r["moved"] == 3 and r["duplicates"] == 1 and r["left_in_inbox"] == 1
    new_act = case / "03 Суд — акты и протоколы" / act.name
    assert new_act.exists() and not act.exists()
    assert (case / "00 Документы доверителя" / "Доверенность.pdf").exists()
    assert (case / "06 Заседания" / "2026-10-15" / "Запись 15.10.2026.m4a").exists()
    assert (inbox / IB.rules()["duplicates"] / "копия иска.docx").exists()
    assert (inbox / "Письмо со штампом ЭП.pdf").exists()
    assert db.acts(cid)[0]["saved_path"] == str(new_act)         # путь акта в базе обновлён
    brief = (case / "Анализ дела.md").read_text(encoding="utf-8")
    assert str(Path("03 Суд — акты и протоколы") / act.name) in brief   # реестр сводки — на новом месте
    service = case / IB.service_name()
    assert (service / IB.PROPOSALS).exists() and (service / IB.OPIS_JSON).exists() and (service / IB.OPIS_MD).exists()
    assert not (service / IB.LOCK_NAME).exists()
    rb = next(service.glob("_Откатить разбор *.ps1")).read_text(encoding="utf-8-sig")
    assert "Move-Item -LiteralPath" in rb and act.name in rb
    opis = json.loads((service / IB.OPIS_JSON).read_text(encoding="utf-8"))["files"]
    key = f"03 Суд — акты и протоколы/{act.name}"
    assert opis[key]["section"] == "03 Суд — акты и протоколы" and len(opis[key]["sha256"]) == 64
    # повторный разбор: переносить нечего, предложения не переписываются
    mt = (service / IB.PROPOSALS).stat().st_mtime_ns
    r2 = IB.sort_folder(case, db)
    assert r2["moved"] == 0 and r2["left_in_inbox"] == 1 and (service / IB.PROPOSALS).stat().st_mtime_ns == mt


def test_lock_from_other_computer(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    case = tmp_path / "Дело"
    _make(case / IB.inbox_name(), "Доверенность.pdf")
    _make(case / IB.service_name(), IB.LOCK_NAME, "другой-компьютер".encode())
    r = IB.sort_folder(case, db)
    assert r.get("busy") and (case / IB.inbox_name() / "Доверенность.pdf").exists()


def test_inventory_keeps_summary_after_move(tmp_path):
    case = tmp_path / "Дело"
    f = _make(case, "Решение.pdf", b"data")
    IB.inventory(case)
    res = IB.set_inventory(case, [{"file": "Решение.pdf", "summary": "Решение о восстановлении на работе"}])
    assert res["updated"] == 1
    target = case / "03 Суд — акты и протоколы"
    target.mkdir()
    f.rename(target / f.name)
    files = IB.inventory(case)
    assert files["03 Суд — акты и протоколы/Решение.pdf"]["summary"] == "Решение о восстановлении на работе"
    assert "Решение.pdf" not in files
    assert "восстановлении" in (case / IB.service_name() / IB.OPIS_MD).read_text(encoding="utf-8")


def test_acts_dir_and_relocate_acts(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    from courtmon.monitor import case_folder
    assert IB.acts_dir(db, db.case(cid)) == case_folder(db.case(cid))      # папка не привязана — как прежде
    case = tmp_path / "Саликов" / "Власов"
    case.mkdir(parents=True)
    db.update_case_fields(cid, folder=str(case))
    assert IB.acts_dir(db, db.case(cid)) == case / IB.inbox_name()
    db.set_setting("acts_to_inbox", "0")
    assert IB.acts_dir(db, db.case(cid)) == case
    old = case / IB.inbox_name() / "Определение.doc"
    db.add_act(cid, "Определение", "u", str(old))
    moved = _make(case, "03 Суд — акты и протоколы/Определение.doc")          # перенесён сценарием без программы
    assert IB.relocate_acts(db) == 1 and db.acts(cid)[0]["saved_path"] == str(moved)


def test_case_roots_guard_check_relocate(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    root = tmp_path / "OneDrive" / "001 ДЕЛА"
    target = root / "Саликов трудовые" / "ИП Власов"
    target.mkdir(parents=True)
    from courtmon.assistant import Session
    with pytest.raises(ValueError, match="Корней папок дел"):
        Session().update_case(db, {"case_id": cid, "fields": {"folder": str(target)}})
    db.set_setting("case_roots", str(root))
    Session().update_case(db, {"case_id": cid, "fields": {"folder": str(target)}})
    assert db.case(cid)["folder"] == str(target)
    with pytest.raises(ValueError):
        Session().update_case(db, {"case_id": cid, "fields": {"folder": str(tmp_path / "чужая")}})
    # служебная папка программы при заданных корнях — «service», с предложением папки в корне
    from courtmon.paths import cases_root
    svc = cases_root() / "Саликов" / "02-2212-2026"; svc.mkdir(parents=True)
    db.update_case_fields(cid, folder=str(svc))
    rep = FD.check(db)
    row = next(r for r in rep["cases"] if r["case_id"] == cid)
    assert row["status"] == "service" and row["suggest"] == str(target)
    # папку перенесли — находится и привязывается заново
    db.update_case_fields(cid, folder=str(tmp_path / "Швили" / "Саликов трудовые" / "ИП Власов"))
    assert FD.relocate(db) == [(cid, str(tmp_path / "Швили" / "Саликов трудовые" / "ИП Власов"), str(target))]
    assert db.case(cid)["folder"] == str(target)


def test_fileindex_search(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    case = tmp_path / "Дело"
    _make(case, "Решение.txt", "Суд решил восстановить Саликова на работе в должности менеджера".encode())
    _make(case, "Иное.txt", "Ничего важного".encode())
    db.update_case_fields(cid, folder=str(case))
    from courtmon import fileindex
    st = fileindex.refresh(db)
    assert st["indexed"] == 2
    hits = fileindex.search("восстановление на работе", limit=5)
    assert len(hits) == 1 and hits[0]["file"].endswith("Решение.txt") and "«" in hits[0]["snippet"]
    assert fileindex.refresh(db)["unchanged"] == 2
    (case / "Иное.txt").unlink()
    assert fileindex.refresh(db)["removed"] == 1


def test_mcp_tools(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    from courtmon import mcp_server as M
    case = tmp_path / "Дело"
    _make(case / IB.inbox_name(), "Доверенность.pdf")
    db.update_case_fields(cid, folder=str(case))

    def call(name, **args):
        out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                       lambda: db)["result"]
        return json.loads(out["content"][0]["text"]) if not out["isError"] else out["content"][0]["text"]
    assert call("sort_inbox", case_id=cid, dry_run=True)["moves"][0]["to"].startswith("00 Документы доверителя")
    assert call("sort_inbox", case_id=cid)["moved"] == 1
    inv = call("case_inventory", case_id=cid)
    assert inv["files"] == 1 and inv["without_summary"] == 1
    assert call("set_inventory", case_id=cid, items=[{"file": "Доверенность.pdf", "summary": "Доверенность на представителя"}])["updated"] == 1
    assert "check_folders" in {t[0] for t in M.TOOLS} and call("check_folders")["total"] >= 1
    assert call("search_files", case_id=cid, query="доверенность")["results"]


def test_case_folders_migration_and_methods(tmp_path, monkeypatch):
    """Миграция старого folder в case_folders (is_primary) и работа методов нескольких папок."""
    db, cid = _db(tmp_path, monkeypatch)
    # имитируем дело, заведённое в старой версии: папка только в cases.folder, в case_folders - пусто
    old = str(tmp_path / "OneDrive" / "Дело Саликов")
    db.conn.execute("UPDATE cases SET folder = ? WHERE id = ?", (old, cid))
    db.conn.execute("DELETE FROM case_folders WHERE case_id = ?", (cid,))
    db.set_setting("case_folders_v1", "0")
    db._migrate_case_folders()
    rows = db.case_folders(cid)
    assert [r["path"] for r in rows] == [old] and rows[0]["is_primary"] == 1
    assert db.primary_folder(cid) == old
    # повторная миграция ничего не задваивает
    db.set_setting("case_folders_v1", "0")
    db._migrate_case_folders()
    assert db.case_folder_paths(cid) == [old]

    # добавление второй папки: основная не меняется
    second = str(tmp_path / "D" / "Обособленный спор")
    db.add_case_folder(cid, second)
    assert set(db.case_folder_paths(cid)) == {old, second}
    assert db.primary_folder(cid) == old and db.case(cid)["folder"] == old

    # смена основной: cases.folder синхронизируется с основной папкой
    db.set_primary_folder(cid, second)
    assert db.primary_folder(cid) == second and db.case(cid)["folder"] == second
    assert db.case_folders(cid)[0]["path"] == second      # основная - первой

    # удаление основной: основной становится оставшаяся папка, cases.folder за ней
    db.remove_case_folder(cid, second)
    assert db.case_folder_paths(cid) == [old] and db.case(cid)["folder"] == old

    # прямая запись cases.folder (update_case_fields / save_case) заводит основную папку в case_folders
    third = str(tmp_path / "E" / "Ещё папка")
    db.update_case_fields(cid, folder=third)
    assert db.primary_folder(cid) == third and set(db.case_folder_paths(cid)) == {old, third}

    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    f = str(tmp_path / "Новое" / "папка")
    nid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "1/2026", "client": "Икс",
                        "court_id": court, "monitored": 0, "folder": f})
    assert db.primary_folder(nid) == f and db.case(nid)["folder"] == f


def test_bound_folders_and_relocate_span_all(tmp_path, monkeypatch):
    """«Входящие», индекс и поиск перенесённых папок охватывают все папки дела, а не только основную."""
    db, cid = _db(tmp_path, monkeypatch)
    root = tmp_path / "OneDrive" / "001 ДЕЛА"
    main = root / "Саликов" / "Основная"
    extra = root / "Саликов" / "Обособленный спор"
    main.mkdir(parents=True); extra.mkdir(parents=True)
    db.set_setting("case_roots", str(root))
    db.set_primary_folder(cid, str(main))
    db.add_case_folder(cid, str(extra))
    # обе папки привязаны - обе попадают в разбор «Входящих» / индекс
    bound = {str(p) for p in IB.bound_folders(db).keys()}
    assert bound == {str(main), str(extra)}

    # неосновную папку перенесли - находится и перепривязывается, основная не трогается
    db.conn.execute("UPDATE case_folders SET path = ? WHERE case_id = ? AND path = ?",
                    (str(tmp_path / "где-то" / "Саликов" / "Обособленный спор"), cid, str(extra)))
    db.conn.commit()
    moved = FD.relocate(db)
    assert moved == [(cid, str(tmp_path / "где-то" / "Саликов" / "Обособленный спор"), str(extra))]
    assert db.primary_folder(cid) == str(main)            # основная осталась прежней
    assert set(db.case_folder_paths(cid)) == {str(main), str(extra)}


def test_script_rules_copy_matches():
    """Сценарий «Разобрать входящие.ps1» использует те же правила, что и программа."""
    a = json.loads((ROOT / "courtmon" / "inbox_rules.json").read_text(encoding="utf-8"))
    b = json.loads((ROOT / "tools" / "razbor" / "pravila_razbora.json").read_text(encoding="utf-8"))
    assert a == b


def test_update_act_paths_also_moves_kad_registry(tmp_path, monkeypatch):
    db, cid = _db(tmp_path, monkeypatch)
    src = str(tmp_path / "old.pdf")
    dst = str(tmp_path / "new.pdf")
    db.add_arb_act(cid, "kad-document", name="Определение", saved_path=src)
    assert IB.update_act_paths(db, [(src, dst)]) == 1
    assert db.arb_acts(cid)[0]["saved_path"] == dst
