"""Разбор текстов арбитражных определений (courtmon/arb_extract): извлечение назначенных дат,
времени и зала, типа обособленного спора, суммы требования, сторон. Образцы - типовые формулировки
определений (данные обезличены); живой сайт не требуется."""
from courtmon import arb_extract as AX

# ---------- образцы текстов определений ----------
APPOINT = ("Руководствуясь статьями 184, 185 АПК РФ, суд определил: назначить судебное заседание "
           "по рассмотрению заявления ООО «Ромашка» о включении в реестр требований кредиторов "
           "на 15 января 2026 года на 10 час. 30 мин. в помещении суда по адресу: г. Москва, "
           "зал судебных заседаний № 905.")
POSTPONE = ("Суд определил: отложить судебное разбирательство по заявлению конкурсного управляющего "
            "о признании сделки недействительной на 05.02.2026 в 14:00, зал № 3.")
RECESS = ("В судебном заседании объявлен перерыв. Суд определил: объявить перерыв до 12 января 2026 года "
          "до 16 час. 00 мин.")
SUBSID = ("Рассмотрев заявление конкурсного управляющего о привлечении к субсидиарной ответственности "
          "контролирующего должника лица Иванова И.И., суд определил назначить судебное заседание "
          "на «20» февраля 2026 г. в 11:00 час.")
REPORT = ("Назначить судебное заседание по рассмотрению отчета конкурсного управляющего о результатах "
          "проведения конкурсного производства на 03.03.2026 в 09:45, зал 12.")
COMPLAINT = ("Принять к производству жалобу на действия (бездействие) арбитражного управляющего и "
             "назначить судебное заседание на 18 марта 2026 года в 15 час. 00 мин.")


def test_appointment_text_date_with_room():
    a = AX.extract_appointment(APPOINT)
    assert a.kind == "назначено" and a.date == "15.01.2026" and a.time == "10:30" and a.place == "зал 905"


def test_appointment_numeric_date():
    a = AX.extract_appointment(POSTPONE)
    assert a.kind == "отложено" and a.date == "05.02.2026" and a.time == "14:00" and a.place == "зал 3"


def test_appointment_recess():
    a = AX.extract_appointment(RECESS)
    assert a.kind == "перерыв" and a.date == "12.01.2026" and a.time == "16:00"


def test_appointment_quoted_day():
    a = AX.extract_appointment(SUBSID)
    assert a.date == "20.02.2026" and a.time == "11:00"


def test_no_appointment_returns_empty():
    a = AX.extract_appointment("Производство по делу прекратить. Определение может быть обжаловано.")
    assert not a and a.date == ""


def test_classify_subtypes():
    assert AX.classify_subtype(APPOINT) == "включение в реестр"
    assert AX.classify_subtype(POSTPONE) == "оспаривание сделки"
    assert AX.classify_subtype(SUBSID) == "субсидиарная ответственность"
    assert AX.classify_subtype(REPORT) == "отчёт АУ"
    assert AX.classify_subtype(COMPLAINT) == "жалоба на АУ"


def test_amount_rub_kop():
    assert AX.extract_amount_kop("включить требование в размере 1 234 567 руб. 89 коп.") == 123456789
    assert AX.extract_amount_kop("на сумму 5 000 000 рублей") == 500000000
    assert AX.extract_amount_kop("определение без суммы") is None


def test_parties():
    appl, resp = AX.extract_parties("заявление ООО «Ромашка» о включении в реестр требований кредиторов")
    assert "Ромашка" in appl
    appl2, resp2 = AX.extract_parties("о признании недействительной сделки в отношении ООО «Вектор»")
    assert "Вектор" in resp2


def test_analyze_heuristic_structure():
    a = AX.analyze_act(APPOINT)
    d = a.as_dict()
    assert d["тип спора"] == "включение в реестр" and "Ромашка" in d["заявитель"]
    assert a.appointment.date == "15.01.2026" and a.source == "эвристика"


def test_analyze_uses_ai_when_heuristic_insufficient():
    # эвристика не определит тип/стороны по скудному тексту - подставляем заглушку ИИ
    calls = []

    def fake_chat(cfg, messages):
        calls.append(messages)
        return ('{"предмет": "рассмотрение требования", "тип_спора": "включение в реестр", '
                '"заявитель": "ПАО Банк", "ответчик": "ООО Должник", "сумма_руб": 1000}'), {}

    a = AX.analyze_act("Рассмотреть вопрос по существу.", cfg={"key": "x"}, ai_chat=fake_chat)
    assert calls and a.source == "ИИ" and a.subtype == "включение в реестр"
    assert a.applicant == "ПАО Банк" and a.amount_kop == 100000


def test_analyze_ai_failure_falls_back_to_heuristic():
    def boom(cfg, messages):
        raise RuntimeError("нет сети")

    a = AX.analyze_act(APPOINT, cfg={"key": "x"}, ai_chat=boom)
    assert a.source == "эвристика" and a.subtype == "включение в реестр"
