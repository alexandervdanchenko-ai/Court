from courtmon.display import short_parties, participant_count_summary, defendant


def test_large_kad_compact_summary_counts_occurrences_without_names():
    text = "; ".join(["Истец/заявитель: Иванов Иван Иванович"] * 170
                     + ["Ответчик/должник: Иванов Иван Иванович"] * 170
                     + ["Третье лицо: Иванов Иван Иванович"] * 160)
    expected = "Истцы/заявители: 170 · Ответчики/должники: 170 · Третьи/заинтересованные: 160"
    assert participant_count_summary(text) == short_parties(text) == expected
    assert "Иванов" not in short_parties(text) and len(short_parties(text)) < 100


def test_same_surnames_not_collapsed_in_small_registry_summary():
    assert short_parties("Истец: Иванов Иван Иванович; Истец: Иванов Иван Петрович") == "Истцы/заявители: 2"


def test_legacy_display_and_hidden_rows():
    assert short_parties("Истец: Иванов Иван Иванович; Ответчик: ООО «Ромашка»; Представитель: Петров П.П.") == "Иванов — Ромашка"
    assert short_parties("Истец: Информация скрыта; Ответчик: Информация скрыта") == "стороны скрыты"
    assert defendant("Ответчик/должник: ООО Тест") == "Тест"
