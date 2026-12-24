"""W5-D (OPT-W5D-01): лёгкий импорт monitor (backlog №9), атомарная запись актов (№3), ошибка записи одного акта не
прерывает проверку дела (№2), подготовка признака «не изменилось» (Н18, план 7.7) - без сети, на сохранённых
страницах."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from courtmon import monitor, monitor_base
from courtmon import mosgorsud as MG
from courtmon import sudrf
from courtmon.db import Database

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(__file__).parent / "data"
URL = "https://test--mo.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=case&case_id=1&delo_id=1540006"
CIVIL = "https://www.mos-gorsud.ru/rs/butyrskij/services/cases/civil/details/d1d73821-9df0-11f0-a75c-091555e9d5ce"
HEAVY = ("requests", "urllib3", "bs4", "lxml")
NET = ("courtmon.sudrf", "courtmon.mosgorsud", "courtmon.kartoteki")


def _page(**kw):
    sys.path.insert(0, str(Path(__file__).parent))
    import test_core as TC
    return TC.page(**kw), TC


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    return Database(tmp_path / "t.db")


# ---------------------------------------------------------------- №9: лёгкий импорт
PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import importlib
importlib.import_module(sys.argv[2])
from courtmon.monitor import HEARING_RE, case_folder, safe_name, KIND_ACT, case_label   # прежние импорты
print(json.dumps(sorted(m for m in sys.modules if m.split(".")[0] in %r or m in %r)))
""" % (HEAVY, NET)


@pytest.mark.parametrize("mod", ["courtmon.monitor", "courtmon.monitor_base"])
def test_import_without_network_stack(mod, tmp_path):
    env = dict(os.environ, COURTMON_HOME=str(tmp_path))
    p = subprocess.run([sys.executable, "-c", PROBE, str(ROOT), mod], capture_output=True, env=env, timeout=120)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    assert json.loads(p.stdout.decode().strip().splitlines()[-1]) == []


def test_reexport_and_single_copy():
    from courtmon import mcp_server as M
    assert monitor.HEARING_RE is monitor_base.HEARING_RE
    assert monitor.case_folder is monitor_base.case_folder and monitor.safe_name is monitor_base.safe_name
    assert M._case_folder is monitor_base.case_folder and M._safe_name is monitor_base.safe_name


def test_case_folder_follows_paths(tmp_path, monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    c = {"id": 7, "client": "ООО «Ромашка»: <x>", "number": "2-1/2026", "uid": "", "folder": ""}

    class Row(dict):
        pass
    p = monitor.case_folder(Row(c))
    assert p == tmp_path / "Дела" / "ООО «Ромашка»- -x-" / "2-1-2026" and p.is_dir()


def test_lazy_modules_resolve_and_see_patches(monkeypatch):
    assert monitor.sudrf.SudrfError is sudrf.SudrfError and monitor.MG.is_card_url is MG.is_card_url
    marker = object()
    monkeypatch.setattr(MG, "download_doc", marker)
    assert monitor.MG.download_doc is marker               # подмена модуля видна через отложенный модуль
    monkeypatch.setattr(monitor.MG, "is_doc_url", lambda u: "x")
    assert MG.is_doc_url("y") == "x"                       # и обратно: setattr через отложенный модуль - в модуль


# ---------------------------------------------------------------- №3: атомарная запись актов
def _case(db, url=URL, number="2-100/2026"):
    return db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": number, "url": url, "monitored": 1,
                         "client": "Истцов", "state": "В производстве"})


def _card_with_acts(n=2):
    html, _TC = _page()
    card = sudrf.parse_card(html, URL)
    card.inline_acts = [(f"Решение {i}", f"inline:{i}", f"<p>Текст акта {i}</p><script>alert(1)</script>")
                        for i in range(n)]
    return card


def _act_files(root):
    return sorted(p for p in Path(root).rglob("*") if p.is_file() and p.suffix in (".html", ".part"))


def test_inline_act_saved_atomically_without_leftovers(db, tmp_path):
    cid = _case(db)
    out = monitor.apply_card(db, db.case(cid), _card_with_acts(2), None)
    files = _act_files(tmp_path / "Дела")
    assert [p.suffix for p in files] == [".html", ".html"]
    text = files[0].read_text(encoding="utf-8")
    assert "Текст акта" in text and "<script" not in text and text.endswith("</body></html>")
    assert not [p for p in Path(tmp_path).rglob("*.part")]
    assert sum("Опубликован судебный акт" in x for x in out) == 2
    assert db.act_known(cid, "inline:0") and db.act_known(cid, "inline:1")


def test_act_write_error_does_not_abort_case_check(db, tmp_path, monkeypatch):
    """Ошибка диска по одному акту: остальные акты, события и журнал сохраняются, ошибка - в журнал и в результат
    (сводку); акт не отмечен известным и записывается при следующей проверке; повтор записи о сбое - не чаще раза
    в сутки."""
    cid = _case(db)
    real = MG._write_atomic

    def flaky(path, data):
        if "Решение 0" in path.name:
            raise PermissionError(13, "Отказано в доступе", str(path))
        return real(path, data)
    monkeypatch.setattr(MG, "_write_atomic", flaky)
    out = monitor.apply_card(db, db.case(cid), _card_with_acts(2), None)
    assert any(x.startswith(monitor.KIND_FIRST) for x in out)               # первая загрузка не потеряна
    errs = [x for x in out if x.startswith(monitor.KIND_ERROR) and "Решение 0" in x]
    assert len(errs) == 1 and "Отказано в доступе" in errs[0]
    assert db.act_known(cid, "inline:1") and not db.act_known(cid, "inline:0")
    assert db.events_count(cid) == 2 and db.case(cid)["check_status"] == monitor.CHECK_OK
    kinds = [r["kind"] for r in db.conn.execute("SELECT kind FROM changes WHERE case_id = ?", (cid,))]
    assert monitor.KIND_ERROR in kinds and monitor.KIND_FIRST in kinds and monitor.KIND_ACT in kinds
    # повторная проверка в тот же день: запись о сбое не дублируется
    out2 = monitor.apply_card(db, db.case(cid), _card_with_acts(2), None)
    assert not [x for x in out2 if x.startswith(monitor.KIND_ERROR)]
    # через сутки - напоминание снова
    db.conn.execute("UPDATE changes SET detected_at = '2000-01-01 00:00:00' WHERE kind = ?", (monitor.KIND_ERROR,))
    out3 = monitor.apply_card(db, db.case(cid), _card_with_acts(2), None)
    assert [x for x in out3 if x.startswith(monitor.KIND_ERROR)]
    # диск снова доступен - акт сохраняется
    monkeypatch.setattr(MG, "_write_atomic", real)
    out4 = monitor.apply_card(db, db.case(cid), _card_with_acts(2), None)
    assert db.act_known(cid, "inline:0") and any("«Решение 0»" in x for x in out4)
    assert not [p for p in Path(tmp_path).rglob("*.part")]


class _MosSession:
    browser_port = None

    def get_exact(self, url, encoding="utf-8"):
        assert url == CIVIL
        return (DATA / "mos_civil.html").read_text(encoding="utf-8")


def test_download_doc_oserror_handled_per_act(db, monkeypatch):
    """mosgorsud.download_doc поднимает OSError при ошибке записи на диск (контракт W2-C): проверка дела не
    прерывается, сбой не учитывается как недоступность акта на сайте (редкие попытки не включаются)."""
    court = db.conn.execute("SELECT * FROM courts WHERE name LIKE 'Бутырский%'").fetchone()
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "court_id": court["id"], "number": "02-6633/2025",
                        "url": CIVIL, "client": "Иванов И.И.", "monitored": 1, "state": "В производстве"})

    def disk_full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(MG, "download_doc", disk_full)
    out = monitor.check_case(_MosSession(), db, db.case(cid))
    assert any(x.startswith(monitor.KIND_FIRST) for x in out)
    assert any(x.startswith(monitor.KIND_ERROR) and "No space left" in x for x in out)
    assert db.case(cid)["judge"] == "Сидорова А.А." and db.events_count(cid) > 0
    url = MG.parse_card(_MosSession().get_exact(CIVIL), CIVIL).acts[0][1]
    assert not db.act_known(cid, url) and not db.get_setting(monitor._act_key(cid, url))


def test_download_doc_connection_error_counts_as_site_failure(db, monkeypatch):
    court = db.conn.execute("SELECT * FROM courts WHERE name LIKE 'Бутырский%'").fetchone()
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "court_id": court["id"], "number": "02-6633/2025",
                        "url": CIVIL, "client": "Иванов И.И.", "monitored": 1})

    def refused(*a, **k):
        raise ConnectionRefusedError("вкладка браузера не отвечает")
    monkeypatch.setattr(MG, "download_doc", refused)
    out = monitor.check_case(_MosSession(), db, db.case(cid))
    assert any("Не удалось скачать судебный акт" in x for x in out)
    url = MG.parse_card(_MosSession().get_exact(CIVIL), CIVIL).acts[0][1]
    assert db.get_setting(monitor._act_key(cid, url)).startswith("1|")


# ---------------------------------------------------------------- Н18: подготовка (не используется в проверке)
def test_card_digest_canonical():
    html, TC = _page()
    a, b = sudrf.parse_card(html, URL), sudrf.parse_card(html, URL)
    assert monitor.card_digest(a) == monitor.card_digest(b) and len(monitor.card_digest(a)) == 64
    # вёрстка (лишние пробелы и атрибуты) не влияет, движение дела - влияет
    styled = sudrf.parse_card(html.replace("<table>", "<table class='x'>  "), URL)
    assert monitor.card_digest(styled) == monitor.card_digest(a)
    move = (TC.TAB_MOVE[0], TC.TAB_MOVE[1] + TC.rows(("Судебное заседание", "20.04.2026", "10:00", "зал 5", "", "", "", "")))
    more = sudrf.parse_card(TC.page(tabs=[TC.TAB_CASE, move, TC.TAB_SIDES]), URL)
    assert monitor.card_digest(more) != monitor.card_digest(a)
    # неполная страница, пустая страница - «без изменений» утверждать нельзя
    broken = sudrf.parse_card(TC.page(tabs=[TC.TAB_CASE, ("ДВИЖЕНИЕ ДЕЛА", TC.rows(("Информация временно недоступна",))),
                                            TC.TAB_SIDES]), URL)
    assert broken.empty_tabs and monitor.card_digest(broken) is None
    assert monitor.card_digest(sudrf.CaseCard(url=URL)) is None and monitor.card_digest(None) is None


@pytest.mark.parametrize("name", ["mos_civil.html", "mos_appeal.html", "mos_exec.html", "mos_material.html"])
def test_card_digest_saved_mos_pages(name):
    html = (DATA / name).read_text(encoding="utf-8")
    url = CIVIL
    a = MG.parse_card(html, url)
    assert monitor.card_digest(a) == monitor.card_digest(MG.parse_card(html, url))
    a.events[-1].result = (a.events[-1].result or "") + " изменено"
    assert monitor.card_digest(a) != monitor.card_digest(MG.parse_card(html, url))


# ---------------------------------------------------------------- рецензия С1: журнал не отстаёт от базы
def test_act_parse_error_does_not_lose_changes(db, monkeypatch):
    """Исключение разбора текста акта (не OSError): проверка дела продолжается, изменения в журнале и в результате,
    ошибка по акту - в журнале, без дублей при повторной проверке."""
    cid = _case(db)
    card = _card_with_acts(0)
    card.acts = [("Решение суда", "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=doc&number=1")]

    class Sess:
        def get(self, url, encoding="cp1251"):
            return "<html>акт</html>"

    def broken(html):
        raise ValueError("неожиданная разметка акта")
    monkeypatch.setattr(sudrf, "act_text", broken)
    out = monitor.apply_card(db, db.case(cid), card, Sess())
    assert any(x.startswith(monitor.KIND_FIRST) for x in out)
    errs = [x for x in out if x.startswith(monitor.KIND_ERROR)]
    assert len(errs) == 1 and "Не удалось обработать судебный акт «Решение суда»" in errs[0] and "ValueError" in errs[0]
    assert not db.act_known(cid, card.acts[0][1]) and db.case(cid)["check_status"] == monitor.CHECK_OK
    n = db.conn.execute("SELECT COUNT(*) FROM changes WHERE case_id = ?", (cid,)).fetchone()[0]
    out2 = monitor.apply_card(db, db.case(cid), card, Sess())        # повтор в тот же день: ни дублей, ни новых записей
    assert not [x for x in out2 if not x.startswith("Проверка")]
    assert db.conn.execute("SELECT COUNT(*) FROM changes WHERE case_id = ?", (cid,)).fetchone()[0] == n


def test_unexpected_error_after_events_still_journals_saved_changes(db, monkeypatch):
    """Исключение вне цикла актов после записи событий: сохранённые в базе изменения попадают в журнал до выхода
    исключения; следующая проверка их не повторяет."""
    html, TC = _page()
    cid = _case(db)
    monitor.apply_card(db, db.case(cid), sudrf.parse_card(html, URL), None, download_acts=False)
    move = (TC.TAB_MOVE[0], TC.TAB_MOVE[1] + TC.rows(("Судебное заседание", "20.04.2099", "10:00", "зал 5", "", "", "", "")))
    newer = sudrf.parse_card(TC.page(tabs=[TC.TAB_CASE, move, TC.TAB_SIDES]), URL)

    def boom(*a, **k):
        raise RuntimeError("сбой разбора заголовка")
    from courtmon import kartoteki
    monkeypatch.setattr(kartoteki, "learn", boom)
    with pytest.raises(RuntimeError):
        monitor.apply_card(db, db.case(cid), newer, None, download_acts=False)
    rows = [r["kind"] for r in db.conn.execute("SELECT kind FROM changes WHERE case_id = ? AND kind = ?",
                                                (cid, monitor.KIND_HEARING))]
    assert rows == [monitor.KIND_HEARING]                     # новое заседание - в журнале (и в уведомлениях журнала)
    monkeypatch.undo()
    out = monitor.apply_card(db, db.case(cid), newer, None, download_acts=False)
    assert not [x for x in out if x.startswith(monitor.KIND_HEARING + ":")]
    assert db.conn.execute("SELECT COUNT(*) FROM changes WHERE case_id = ? AND kind = ?",
                           (cid, monitor.KIND_HEARING)).fetchone()[0] == 1
