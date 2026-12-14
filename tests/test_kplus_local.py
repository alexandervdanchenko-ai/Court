"""КонсультантПлюс на флешке: разбор скопированных списков и документов (образцы скопированы из КонсультантПлюс 4026)."""
from pathlib import Path

import pytest

from courtmon import kplus_local as K

DATA = Path(__file__).parent / "data"


def read(name):
    return (DATA / name).read_text(encoding="utf-8")


def test_parse_list_all_sections():
    items = K.parse_list(read("kplus_list_all.txt"))
    assert len(items) >= 10
    first = items[0]
    assert first["kind"] == "Готовое решение"
    assert first["title"] == "Как рассчитать компенсационную выплату за задержку зарплаты"
    assert first["source"] == "(КонсультантПлюс, 2026)" and first["index"] == 1
    tk = next(it for it in items if "Трудовой кодекс" in it["title"])
    assert tk["edition"] == "25.05.2026" and "ключевой ставки" in tk["snippet"]
    letter = next(it for it in items if "Роструда от 14.03.2024" in it["source"])
    assert letter["kind"] == "Вопрос"


def test_parse_list_court_practice():
    items = K.parse_list(read("kplus_list_court.txt"))
    vs = next(it for it in items if "80-КГ26-4-К6" in it["title"])
    assert vs["uid"] == "73RS0004-01-2025-001608-75"
    assert vs["annotation"]["Категория спора"] == "Защита прав и интересов работника."
    assert vs["annotation"]["Решение"].startswith("Требование удовлетворено")
    assert "табеле учета" in vs["snippet"]
    guide = next(it for it in items if it["kind"].startswith("Путеводитель"))
    assert guide["title"].startswith("Правомерно ли увольнение за прогул")
    old = next(it for it in items if it["status"])
    assert old["status"] == "Документ утратил силу или отменен" and old["edition"] == "09.10.2013"
    ks = next(it for it in items if "1587-О" in it["title"])
    assert "Красникова" in ks["title"] and not ks["annotation"]


def test_extract_article():
    text = read("kplus_tk_excerpt.txt")
    a81 = K.extract_article(text, 81)
    assert a81.startswith("Статья 81. Расторжение трудового договора по инициативе работодателя")
    assert "Статья 82" not in a81 and "ликвидации организации" in a81
    a236 = K.extract_article(text, "236")
    assert "одной сто пятидесятой" in a236 and "Статья 237" not in a236
    assert K.extract_article(text, 8) == ""            # «Статья 8.» нет — не путать со статьёй 80/81
    assert K.extract_article(text, 999) == ""


def test_helpers(tmp_path):
    assert K.edition_of('"Трудовой кодекс Российской Федерации" от 30.12.2001 N 197-ФЗ (ред. от 25.05.2026)') == "25.05.2026"
    assert K.code_name("ТК РФ") == "Трудовой кодекс" and K.code_name("гпк") == "Гражданский процессуальный кодекс"
    (tmp_path / "CONS_INET.TXT").write_text(
        "21.10.2026 16:28:52.626 07D2E2958651A97E585B [INFO] Оповещение сервера об успешном обновлении\r\n",
        encoding="utf-8")
    assert K.last_update(tmp_path) == "21.10.2026"
    assert K.last_update(tmp_path / "нет") == ""


def test_windows_only():
    import sys
    if sys.platform == "win32":
        pytest.skip("проверка для других систем")
    with pytest.raises(K.LocalError, match="только в Windows"):
        K.KPlus()


def test_match_opened_document():
    items = K.parse_list(read("kplus_list_court.txt"))
    which = K.KPlus._which.__get__(object.__new__(K.KPlus))
    title = ("Определение Судебной коллегии по гражданским делам Верховного Суда Российской Федерации "
             "от 15.06.2026 N 80-КГ26-4-К6 (УИД 73RS0004-01-2025-001608-75)")
    idx = next(it["index"] for it in items if "80-КГ26" in it["title"])
    assert which(title, items) == idx
    assert which('Определение Конституционного Суда РФ от 28.05.2026 N 1587-О "Об отказе в принятии"', items) == \
        next(it["index"] for it in items if "1587-О" in it["title"])
    assert which("Новости", items) is None


def test_document_copy_waits_for_delayed_unicode_text(monkeypatch):
    """Буфер уже изменился, но текст большого документа появляется на следующем опросе."""
    class W:
        def __init__(self):
            self.seq = 1
            self.reads = 0

        def clip_seq(self):
            return self.seq

        def front(self, _main, _view):
            return True

        def key(self, name, ctrl=False):
            if name == "c" and ctrl:
                self.seq += 1

        def clip_get(self):
            self.reads += 1
            return None if self.reads == 1 else "Статья 131. Форма и содержание искового заявления"

    clock = [0.0]

    def tick():
        clock[0] += 0.25
        return clock[0]

    monkeypatch.setattr(K.time, "time", tick)
    monkeypatch.setattr(K.time, "sleep", lambda _seconds: None)
    kp = object.__new__(K.KPlus)
    kp.w = W()

    text = kp._copy(1, 2, keyboard=True, view=3, wait=5)

    assert text.startswith("Статья 131.")
    assert kp.w.reads == 2
