"""Batch row summary accounts for every supported successful status prefix."""
from courtmon import batch


def row(status, case_id=None):
    return ("https://example.invalid", status, "fixture", "1", case_id)


def test_deferred_commercial_kad_success_is_counted():
    rows = [
        row("добавлено; подробности и акты загрузятся при следующей плановой проверке", 1),
        row("добавлено; подробности и акты можно загрузить при ручной проверке", 2),
    ]
    assert batch.summary(rows) == "Добавлено: 2; уже были в реестре или повторялись: 0; не добавлено: 0."


def test_legacy_and_query_success_and_non_success_counts():
    rows = [
        row("добавлено", 1),
        row("добавлено, но сведения загружены не полностью: fixture", 2),
        row("добавлено (fixture); уже в реестре: fixture", 3),
        row("уже есть в реестре", 9),
        row("повтор в списке — пропущено"),
        row("не обработано (остановлено)"),
        row("ошибка: fixture"),
        row("не обработано (доступ заблокирован или разрешение изменилось)"),
    ]
    assert batch.summary(rows) == "Добавлено: 3; уже были в реестре или повторялись: 2; не добавлено: 3."
