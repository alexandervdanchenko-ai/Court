"""Обращение по 59-ФЗ через ГАС «Правосудие»: тема из текста, проверка файлов до отправки на сайт."""
from courtmon import gas

TEXT = """Начальнику Управления Судебного департамента в городе Москве
Заявитель:
Иванов Иван Иванович
ЖАЛОБА
на нарушение порядка судебного делопроизводства в районном суде

Текст жалобы.
ПРОШУ:
1. Провести проверку."""


def test_subject():
    assert gas.clean_subject("ЖАЛОБАна нарушение порядка") == "Жалоба на нарушение порядка"
    assert gas.clean_subject("  Жалоба\nна действия  ") == "Жалоба на действия"
    assert gas.subject_from_text(TEXT) == "Жалоба на нарушение порядка судебного делопроизводства в районном суде"
    assert gas.subject_from_text("Просто текст") == ""
    assert len(gas.clean_subject("Жалоба " + "а" * 400)) <= gas.SUBJECT_MAX


def test_file_checks(tmp_path):
    ok = tmp_path / "1. Доверенность.pdf"; ok.write_bytes(b"%PDF")
    tif = tmp_path / "скан.tif"; tif.write_bytes(b"x")
    assert gas.letter_file_problem(ok) == ""
    assert "формат" in gas.letter_file_problem(tif)
    assert "не найден" in gas.letter_file_problem(tmp_path / "нет.pdf")
    assert gas.file_comment(ok) == "1. Доверенность"
