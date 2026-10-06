"""Доработки по итогам разбора реальных данных: папки дел, справочник Мосгорсуда, обрыв связи с браузером."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import folders as F
from courtmon import phonebook as PB
from courtmon.phonebook_mos import normalize


def _db(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    return db, court


def _case(db, court, number, client, opponent="", folder="", instance="Первая инстанция"):
    db.conn.execute("INSERT INTO cases(category, court_id, number, client, opponent, folder, instance, monitored) "
                    "VALUES ('Гражданское', ?, ?, ?, ?, ?, ?, 1)", (court, number, client, opponent, folder, instance))
    db.conn.commit()
    return db.conn.execute("SELECT max(id) FROM cases").fetchone()[0]


def test_folders_found_by_client_and_opponent(tmp_path):
    db, court = _db(tmp_path)
    od = tmp_path / "OneDrive" / "001 ДЕЛА"
    for p in ("МАЪРУФОВ/15. Трудовой спор  РТК", "МАЪРУФОВ/17. МАНИС", "Саликов трудовые/ИП Власов",
              "Саликов трудовые/ИП Кутукова", "Авдоян Мария КАС/Химкинский суд/Апелляция", "Иванов"):
        (od / p).mkdir(parents=True)
    _case(db, court, "2-1831/2026", "Маъруфов", "ООО «МАНИС»", str(od / "МАЪРУФОВ/17. МАНИС"))
    _case(db, court, "2а-1591/2026", "Авдоян", "ОПК", str(od / "Авдоян Мария КАС/Химкинский суд"))
    c1 = _case(db, court, "8Г-34024/2026", "Маъруфов", "ООО «РТК»")
    c2 = _case(db, court, "02-2212/2026", "Саликов А.О.", "ИП Власов Дмитрий Андреевич")
    c3 = _case(db, court, "33а-26873/2026", "Авдоян", "", instance="Апелляция")
    c4 = _case(db, court, "2-1/2026", "Петров", "ООО «Ромашка»")
    assert F.roots(db) == [str(od)]
    s = F.suggest(db, db.case(c1)); assert s["path"].endswith("15. Трудовой спор  РТК") and s["strong"]
    s = F.suggest(db, db.case(c2)); assert s["path"].endswith("ИП Власов") and s["strong"]
    s = F.suggest(db, db.case(c3)); assert s["path"].endswith("Апелляция") and not s["strong"]
    assert F.suggest(db, db.case(c4)) is None
    assert F.auto_link(db, c1).endswith("РТК") and db.case(c1)["folder"].endswith("РТК")
    assert F.auto_link(db, c3) is None                         # не уверенно — только предложение
    rows = {c["id"]: s for c, s in F.missing(db)}
    assert c1 not in rows and rows[c4] is None and rows[c3]["path"].endswith("Апелляция")


def test_folder_window(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db, court = _db(tmp_path)
    od = tmp_path / "OD"
    (od / "Сидоров/ИП Глухов").mkdir(parents=True); (od / "Петров").mkdir()
    _case(db, court, "2-5/2026", "Петров", "", str(od / "Петров"))
    cid = _case(db, court, "2-6/2026", "Сидоров", "ИП Глухов А.М.")
    from courtmon.ui_folders import FoldersDialog
    d = FoldersDialog(db)
    assert d.table.rowCount() == 1 and d.table.item(0, 0).checkState() == Qt.Checked
    d.apply()
    assert db.case(cid)["folder"].endswith("ИП Глухов") and d.table.rowCount() == 0


MOS = {"platform": "mos-gorsud", "site": "https://www.mos-gorsud.ru/rs/butyrskij",
       "header": {"address": "127018, г. Москва, ул. Образцова, д.26 Как проехать", "phones": ["+7 (495) 482-30-00"]},
       "pages": [
           {"title": "Помощники судей", "url": "https://www.mos-gorsud.ru/rs/butyrskij/structure/judges-assistant", "files": [],
            "entries": [
                {"section": "Помощники судей", "name": "Щипанов Эдуард Александрович", "position": "помощник судьи Досаевой Г.С.",
                 "phone": "+7 (495) 482-51-49", "room": "323", "note": ""},
                {"section": "Помощники судей", "name": "Дегтярева Варвара Владимировна",
                 "position": "(секретарь с/з) судьи Трофимова М.А.", "phone": "+7 (495) 482-12-94", "room": "512", "note": ""},
                {"section": "Помощники судей", "name": "Ефимова Галина Алексеевна", "position": "помощник судьи судьи Завьяловой С.И.",
                 "phone": "+7 (495) 482-00-07", "room": "524", "note": ""},
                {"section": "Помощники судей", "name": "Перовой Т.В.", "position": "помощник судьи", "phone": "+7 (495) 482-12-56",
                 "room": "403", "note": ""}]},
           {"title": "Судьи", "url": "https://www.mos-gorsud.ru/rs/butyrskij/structure/judges", "files": [],
            "entries": [{"section": "Судьи", "name": "Досаева Глера Сулеймановна",
                         "position": "Назначена Указом Президента РФ № 625 от 08 ноябр ... раскрыть", "phone": "", "room": "310", "note": ""}]},
           {"title": "Как проехать", "url": "https://www.mos-gorsud.ru/rs/butyrskij/help/hours", "files": [],
            "entries": [{"section": "Как проехать в суд", "name": "", "position": "Показать на карте", "phone": "+7 (499) 530-58-06",
                         "room": "", "note": ""}]},
           {"title": "Председатели", "url": "https://www.mos-gorsud.ru/mgs/info/history/predsedateli-moskovskogo-gorodskogo-suda",
            "files": [], "entries": [{"section": "", "name": "Смирнов Иван Александрович", "position": "1891", "phone": "",
                                      "room": "", "note": ""}]}]}


def test_mos_normalize_links_staff_to_judges():
    import copy
    d = normalize(copy.deepcopy(MOS))
    assert d["header"]["address"] == "127018, г. Москва, ул. Образцова, д.26"
    es = PB.all_entries(d)
    by = {e["name"]: e for e in es}
    assert by["Щипанов Эдуард Александрович"]["section"] == "Аппарат судьи Досаевой Г.С."
    assert by["Щипанов Эдуард Александрович"]["position"] == "Помощник судьи"
    assert by["Дегтярева Варвара Владимировна"]["position"] == "Секретарь судебного заседания"
    assert by["Ефимова Галина Алексеевна"]["section"] == "Аппарат судьи Завьяловой С.И."
    assert by["Досаева Глера Сулеймановна"]["position"] == "Судья" and "Указом" in by["Досаева Глера Сулеймановна"]["note"]
    assert any(e["section"] == "Аппарат судьи Перовой Т.В." and not e["name"] for e in es)
    assert "Смирнов Иван Александрович" not in by and not any(e["position"] == "Показать на карте" for e in es)
    staff = PB.judge_staff(d, "Досаева Г.С.")
    assert [e["name"] for e in staff] == ["Досаева Глера Сулеймановна", "Щипанов Эдуард Александрович"]


def test_refresh_reconnects_after_browser_link_loss(tmp_path, monkeypatch):
    db, _ = _db(tmp_path)
    courts = [(r["id"], r["name"], "https://a.sudrf.ru/") for r in db.conn.execute("SELECT id, name FROM courts LIMIT 3")]
    tabs = []

    class Ctx:
        def __enter__(self):
            tabs.append(1); return object()

        def __exit__(self, *a):
            return False

    class FakeChrome:
        def __init__(self, *a):
            pass

        def running(self):
            return True

        def background_tab(self):
            return Ctx()

    import courtmon.cdp as cdp
    monkeypatch.setattr(cdp, "Chrome", FakeChrome)
    monkeypatch.setattr(PB, "browser_fetcher", lambda tab: None)
    calls = []

    def collect(fetch, url, say=None, judges=()):
        calls.append(url)
        if len(calls) == 2:
            raise ConnectionAbortedError(10053, "Программа на вашем хост-компьютере разорвала установленное подключение")
        return {"site": url, "header": {"phones": ["1"]}, "pages": [{"title": "x", "url": url, "entries": [], "files": []}]}
    monkeypatch.setattr(PB, "collect", collect)
    ok, errors, _ch = PB.refresh(db, 9222, courts)
    assert (ok, errors) == (3, 0) and len(tabs) == 2 and len(calls) == 4
    # ошибка — повтор через 6 часов, а не через неделю
    PB.save(db, courts[0][0], None, "сайт недоступен")
    db.conn.execute("UPDATE court_phonebook SET checked_at = '2000-01-01 00:00' WHERE court_id = ?", (courts[0][0],))
    assert PB.connection_lost(RuntimeError("socket is already closed.")) and not PB.connection_lost(RuntimeError("404"))


def test_parties_switch_after_edit(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db, court = _db(tmp_path)
    cid = _case(db, court, "2-9/2026", "Иванов", "")
    from courtmon import case_parties as P
    a = P.save(db, cid, {"role": "Истец", "kind": "person", "last_name": "Иванов"})
    b = P.save(db, cid, {"role": "Ответчик", "kind": "person", "last_name": "Петров"})
    from courtmon.ui_case_parties import PartiesWindow
    w = PartiesWindow(db, cid)
    w.reload(select=a)
    w.edits["phone"].setText("+7 900 000-00-00"); w._changed()
    row_b = next(i for i in range(w.list.count()) if w.list.item(i).data(0x0100) == b)
    w.list.setCurrentRow(row_b); app.processEvents()            # раньше — RuntimeError: QListWidgetItem already deleted
    assert w.current == b and P.get(db, a)["phone"] == "+7 900 000-00-00"
    w.close()
