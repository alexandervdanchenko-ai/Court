"""Публичная демоверсия веб-версии программы - для ознакомления потенциальных клиентов прямо на сайте.

Это отдельный режим веб-сервера. Он НЕ обращается к настоящей базе court_monitor.db и к профилю пользователя, НЕ
подключается к судам и кабинетам (Госуслуги, ГАС «Правосудие», mos-gorsud.ru, КАД): всё движение дел, акты и суммы -
заранее зашитые ВЫМЫШЛЕННЫЕ примеры. Никаких реальных доверителей, реквизитов и адвокатской тайны тут нет.

Демо показывает ту же страницу и тот же набор разделов, что и настоящая веб-версия (реестр дел, карточка дела с
движением, сроками, актами, суммами, исполнительными листами, сторонами, планом, файлами, анализом и телефонами суда,
журнал изменений, сроки, ГАС «Правосудие», личный кабинет mos-gorsud.ru, зависшие обращения, телефоны судов,
калькулятор по ст. 236 ТК РФ, поиск по материалам), но на вымышленных данных и без входа по паролю.

У каждого раздела - короткое пояснение, что умеет программа, и кнопка «Заказать у разработчика». Контакт для заказа -
константа DEMO_ORDER_CONTACT ниже: почта разработчика из courtmon/author.py.

Состояние у каждого посетителя своё: демо данные ничего не сохраняют. Любая форма (добавить дело, внести срок,
изменить карточку, внести получение и т. п.) показывает результат, но ничего не записывает в общие данные - при
следующем запросе снова отдаётся исходный вымышленный набор. Изменения одного посетителя не видны другим.

Запуск демо-режима:
    python main.py --demo [порт]
или из кода: courtmon.webdemo.serve(port=8777).
"""
import copy
import json
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# ВПИШИТЕ СЮДА СВОЙ КОНТАКТ ДЛЯ ЗАКАЗА (ссылка Telegram, mailto:, адрес сайта и т. п.).
# Это плейсхолдер - демо само по себе никуда не отправляет заявки, кнопка ведёт по этому адресу.
from .author import AUTHOR_SHORT as _AUTHOR, COMPANY as _COMPANY, EMAIL as _EMAIL, PHONE as _PHONE
DEMO_ORDER_CONTACT = f"mailto:{_EMAIL}?subject=CourtMonitor"

DEFAULT_PORT = 8777
MARK = "Пример / демонстрационные данные"


def _today():
    return datetime.now()


def _d(days):
    """Дата через days дней от сегодня в формате YYYY-MM-DD."""
    return (_today() + timedelta(days=days)).strftime("%Y-%m-%d")


def _dt(days, hm="10:00"):
    """Дата-время через days дней от сегодня."""
    return (_today() + timedelta(days=days)).strftime("%Y-%m-%d") + " " + hm


def _ddmmyyyy(days):
    return (_today() + timedelta(days=days)).strftime("%d.%m.%Y")


# ====================================================================== демо-дела
# Все данные ниже - ВЫМЫШЛЕННЫЕ. Любые совпадения с реальными лицами, организациями и делами случайны.
DEMO_CATEGORIES = [
    "Гражданское дело (ГПК РФ)",
    "Арбитражное дело (АПК РФ)",
    "Банкротное дело (АПК РФ)",
    "Административное дело (КАС РФ)",
    "Дело об административном правонарушении (КоАП РФ)",
]
DEMO_STATES = ["В производстве", "Приостановлено", "Рассмотрено", "Обжалуется", "Завершено", "Архив"]
DEMO_INSTANCES = ["Первая инстанция", "Апелляция", "Кассация", "Верховный Суд РФ", "Конституционный Суд РФ"]
DEMO_GROUPS = ["Банкротство", "Трудовые споры", "Арбитраж"]

EDITABLE = {"client": "Доверитель", "opponent": "Ответчик", "status": "Статус", "state": "Состояние",
            "instance": "Инстанция", "category": "Вид дела", "parties": "Стороны", "notes": "Примечания",
            "next_hearing": "Ближайшее заседание", "url": "Ссылка на карточку", "uid": "УИД",
            "number": "Номер дела", "judge": "Судья", "monitored": "Отслеживать"}


def _cases():
    """Свежий набор демо-дел (каждый вызов - новая копия, чтобы правки посетителя никуда не копились)."""
    cases = {}

    # --- Дело 1: банкротное, с обособленными спорами ---
    cases[101] = {
        "case_id": 101, "number": "А40-100500/2025", "uid": "77RS0000-01-2025-100500-00",
        "court": "Арбитражный суд города Москвы", "instance": "Первая инстанция",
        "category": "Банкротное дело (АПК РФ)", "state": "В производстве",
        "status": "Представитель конкурсного кредитора",
        "judge": "Петрова М.И.", "client": "ООО «Ромашка» (пример)",
        "opponent": "ООО «Василёк» (должник, пример)", "parties": "Кредитор, должник, конкурсный управляющий",
        "next_hearing": _dt(9, "11:30"), "result": "", "decision_date": "", "entry_date": "15.03.2025",
        "groups": ["Банкротство"], "monitored": True, "last_checked": _dt(-1, "08:40"), "check_error": "",
        "url": "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000101",
        "events_note": "Пример движения по делу о банкротстве и обособленным спорам.",
        "events": [
            {"date": "15.03.2025", "time": "", "place": "", "name": "Заявление о признании должника банкротом принято",
             "result": "Возбуждено дело о банкротстве"},
            {"date": "20.05.2025", "time": "10:00", "place": "зал 4015",
             "name": "Проверка обоснованности заявления", "result": "Введено наблюдение, утверждён временный управляющий"},
            {"date": _ddmmyyyy(-20), "time": "14:00", "place": "зал 4015",
             "name": "Обособленный спор: включение требования в реестр", "result": "Требование признано обоснованным"},
            {"date": _ddmmyyyy(9), "time": "11:30", "place": "зал 4015",
             "name": "Обособленный спор: оспаривание сделки должника", "result": ""},
        ],
        "deadlines": [
            {"deadline_id": 1101, "due_date": _d(6), "title": "Подать отзыв на заявление об оспаривании сделки",
             "basis": "определение суда", "note": "обособленный спор № А40-100500/2025 (сделка от 01.02.2024)",
             "done": False},
            {"deadline_id": 1102, "due_date": _d(21), "title": "Заявить возражения на требования другого кредитора",
             "basis": "ст. 71 Закона о банкротстве", "note": "", "done": False},
        ],
        "acts": [
            {"act_id": 9101, "name": "Определение о введении наблюдения от 20.05.2025", "detected_at": _dt(-120),
             "file": True, "url": "https://kad.arbitr.ru/Document/Pdf/demo-101-1"},
            {"act_id": 9102, "name": "Определение о включении требования в реестр", "detected_at": _dt(-20),
             "file": True, "url": "https://kad.arbitr.ru/Document/Pdf/demo-101-2"},
        ],
        "hearing_plan": [
            {"item_id": 7101, "text": "Подготовить отзыв на заявление об оспаривании сделки", "kind": "Документ",
             "due": _d(6), "hearing": _d(9), "done": False},
            {"item_id": 7102, "text": "Запросить у управляющего копию отчёта о финансовом состоянии", "kind": "Запрос",
             "due": _d(3), "hearing": _d(9), "done": True},
        ],
        "chain": [
            {"case_id": 101, "instance": "Основное дело (наблюдение)", "number": "А40-100500/2025",
             "court": "Арбитражный суд города Москвы", "state": "В производстве"},
            {"case_id": 102, "instance": "Обособленный спор: включение в реестр", "number": "А40-100500/2025 (треб.)",
             "court": "Арбитражный суд города Москвы", "state": "Рассмотрено"},
            {"case_id": 103, "instance": "Обособленный спор: оспаривание сделки", "number": "А40-100500/2025 (сделка)",
             "court": "Арбитражный суд города Москвы", "state": "В производстве"},
        ],
        "notes": "01.03.2025: вступили в дело на стороне конкурсного кредитора.\n"
                 "21.05.2025: наблюдение введено, следим за обособленными спорами.",
        "gas_appeals": [], "mos_lk": [],
        "sums_summary": {"totals": {"Всего": "3 450 000"}},
        "writs": {"state": "Не требуется на этой стадии", "detail": "Исполнение - через реестр требований кредиторов",
                  "records": [], "template": ""},
    }

    # --- Обособленный спор 1 (включение в реестр) ---
    cases[102] = {
        "case_id": 102, "number": "А40-100500/2025 (требование)", "uid": "",
        "court": "Арбитражный суд города Москвы", "instance": "Обособленный спор",
        "category": "Банкротное дело (АПК РФ)", "state": "Рассмотрено",
        "status": "Заявитель требования", "judge": "Петрова М.И.", "client": "ООО «Ромашка» (пример)",
        "opponent": "Конкурсный управляющий (пример)", "parties": "Кредитор, управляющий",
        "next_hearing": "", "result": "Требование включено в третью очередь реестра", "decision_date": _ddmmyyyy(-20),
        "entry_date": "10.04.2025", "groups": ["Банкротство"], "monitored": True, "last_checked": _dt(-1), "check_error": "",
        "url": "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000102",
        "events_note": "", "events": [
            {"date": "10.04.2025", "time": "", "place": "", "name": "Требование кредитора принято к рассмотрению",
             "result": ""},
            {"date": _ddmmyyyy(-20), "time": "14:00", "place": "зал 4015", "name": "Рассмотрение требования",
             "result": "Требование признано обоснованным, включено в реестр"},
        ],
        "deadlines": [], "acts": [
            {"act_id": 9103, "name": "Определение о включении требования в реестр", "detected_at": _dt(-20),
             "file": True, "url": ""}],
        "hearing_plan": [], "chain": [], "notes": "", "gas_appeals": [], "mos_lk": [],
        "sums_summary": {"totals": {"Всего": "3 450 000"}},
        "writs": {"state": "", "detail": "", "records": [], "template": ""},
    }

    # --- Обособленный спор 2 (оспаривание сделки) ---
    cases[103] = {
        "case_id": 103, "number": "А40-100500/2025 (сделка)", "uid": "",
        "court": "Арбитражный суд города Москвы", "instance": "Обособленный спор",
        "category": "Банкротное дело (АПК РФ)", "state": "В производстве",
        "status": "Кредитор", "judge": "Петрова М.И.", "client": "ООО «Ромашка» (пример)",
        "opponent": "Контрагент должника (пример)", "parties": "Кредитор, ответчик по сделке, управляющий",
        "next_hearing": _dt(9, "11:30"), "result": "", "decision_date": "", "entry_date": "01.09.2025",
        "groups": ["Банкротство"], "monitored": True, "last_checked": _dt(-1), "check_error": "",
        "url": "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000103",
        "events_note": "", "events": [
            {"date": "01.09.2025", "time": "", "place": "", "name": "Заявление об оспаривании сделки принято",
             "result": ""},
            {"date": _ddmmyyyy(9), "time": "11:30", "place": "зал 4015", "name": "Рассмотрение заявления", "result": ""},
        ],
        "deadlines": [
            {"deadline_id": 1103, "due_date": _d(6), "title": "Подать отзыв на заявление об оспаривании сделки",
             "basis": "определение суда", "note": "", "done": False}],
        "acts": [], "hearing_plan": [], "chain": [], "notes": "", "gas_appeals": [], "mos_lk": [],
        "sums_summary": {"totals": {"Всего": "1 200 000"}},
        "writs": {"state": "", "detail": "", "records": [], "template": ""},
    }

    # --- Дело 2: трудовой спор ---
    cases[201] = {
        "case_id": 201, "number": "02-4855/2026", "uid": "77RS0000-02-2026-004855-11",
        "court": "Бутырский районный суд города Москвы", "instance": "Первая инстанция",
        "category": "Гражданское дело (ГПК РФ)", "state": "В производстве",
        "status": "Представитель истца", "judge": "Сидорова А.А.", "client": "Иванов И.И. (пример)",
        "opponent": "ООО «СтройМонтаж» (пример)", "parties": "Истец (работник), ответчик (работодатель)",
        "next_hearing": _dt(2, "15:00"), "result": "", "decision_date": "", "entry_date": "12.01.2026",
        "groups": ["Трудовые споры"], "monitored": True, "last_checked": _dt(-1, "08:41"), "check_error": "",
        "url": "https://mos-gorsud.ru/rs/butyrskij/cases/demo-02-4855-2026",
        "events_note": "Пример трудового спора: взыскание зарплаты, компенсаций и восстановление на работе.",
        "events": [
            {"date": "12.01.2026", "time": "", "place": "", "name": "Исковое заявление поступило в суд", "result": ""},
            {"date": "26.01.2026", "time": "10:00", "place": "каб. 312",
             "name": "Беседа (подготовка дела)", "result": "Назначено судебное заседание"},
            {"date": _ddmmyyyy(2), "time": "15:00", "place": "каб. 312",
             "name": "Судебное заседание", "result": ""},
        ],
        "deadlines": [
            {"deadline_id": 2101, "due_date": _d(1), "title": "Подготовить и подать уточнённый расчёт по ст. 236 ТК РФ",
             "basis": "к заседанию", "note": "компенсация за задержку выплат", "done": False},
            {"deadline_id": 2102, "due_date": _d(10), "title": "Подать ходатайство об истребовании табелей учёта времени",
             "basis": "ст. 57 ГПК РФ", "note": "", "done": False},
        ],
        "acts": [
            {"act_id": 9201, "name": "Определение о принятии иска к производству", "detected_at": _dt(-18),
             "file": True, "url": "https://mos-gorsud.ru/rs/butyrskij/cases/demo-02-4855-2026/acts/1"},
        ],
        "hearing_plan": [
            {"item_id": 7201, "text": "Подготовить таблицу расчёта задолженности по зарплате", "kind": "Документ",
             "due": _d(1), "hearing": _d(2), "done": False},
            {"item_id": 7202, "text": "Собрать переписку о фактическом допуске к работе", "kind": "Доказательства",
             "due": _d(1), "hearing": _d(2), "done": True},
        ],
        "chain": [], "notes": "15.01.2026: доверитель уволен без окончательного расчёта; заявлено восстановление.",
        "gas_appeals": [
            {"number": "OBG-2026-0001", "date": "12.01.2026", "kind": "Подача иска (электронно)",
             "status": "Зарегистрировано"}],
        "mos_lk": [
            {"kind": "Исковое заявление", "number": "ЭД-2026-000123", "filed": "12.01.2026", "status": "Принято"}],
        "sums_summary": {"totals": {"Всего": "812 450"}},
        "writs": {"state": "Не выдан (решение не вынесено)", "detail": "", "records": [], "template": ""},
    }

    # --- Дело 3: арбитражное исковое ---
    cases[301] = {
        "case_id": 301, "number": "А41-73974/2026", "uid": "50RS0000-03-2026-073974-22",
        "court": "Арбитражный суд Московской области", "instance": "Первая инстанция",
        "category": "Арбитражное дело (АПК РФ)", "state": "В производстве",
        "status": "Представитель истца", "judge": "Кузнецов Д.В.", "client": "ООО «Вектор» (пример)",
        "opponent": "АО «Подрядчик» (пример)", "parties": "Истец, ответчик",
        "next_hearing": _dt(16, "09:40"), "result": "", "decision_date": "", "entry_date": "05.02.2026",
        "groups": ["Арбитраж"], "monitored": True, "last_checked": _dt(-1, "08:42"), "check_error": "",
        "url": "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000301",
        "events_note": "Пример искового производства о взыскании задолженности по договору подряда.",
        "events": [
            {"date": "05.02.2026", "time": "", "place": "", "name": "Исковое заявление принято к производству",
             "result": "Дело назначено к рассмотрению"},
            {"date": _ddmmyyyy(16), "time": "09:40", "place": "зал 210", "name": "Судебное заседание", "result": ""},
        ],
        "deadlines": [
            {"deadline_id": 3101, "due_date": _d(12), "title": "Подготовить возражения на отзыв ответчика",
             "basis": "к заседанию", "note": "", "done": False}],
        "acts": [
            {"act_id": 9301, "name": "Определение о принятии искового заявления", "detected_at": _dt(-10),
             "file": True, "url": ""}],
        "hearing_plan": [
            {"item_id": 7301, "text": "Подготовить реестр первичных документов (акты, счета-фактуры)",
             "kind": "Документ", "due": _d(12), "hearing": _d(16), "done": False}],
        "chain": [], "notes": "", "gas_appeals": [], "mos_lk": [],
        "sums_summary": {"totals": {"Всего": "2 180 000"}},
        "writs": {"state": "Не выдан (решение не вынесено)", "detail": "", "records": [], "template": ""},
    }
    return cases


# Суммы, стороны, телефоны суда, анализ - отдельно (возвращаются по вкладкам карточки дела).
def _sums(case_id):
    data = {
        101: {
            "rows": [
                {"title": "Основной долг по договору поставки", "status": "включено в реестр", "basis": "договор № 7",
                 "amount_today": "3 000 000"},
                {"title": "Неустойка", "status": "включено в реестр", "basis": "п. 5.2 договора",
                 "amount_today": "450 000"},
            ],
            "totals": {"Итого имущественные требования": "3 450 000", "Всего": "3 450 000"},
            "totals_date": _ddmmyyyy(0), "calc_date": _ddmmyyyy(-20), "source": "реестр требований кредиторов (пример)",
            "received": [], "received_totals": {"Осталось получить": "3 450 000"},
        },
        201: {
            "rows": [
                {"title": "Задолженность по заработной плате", "status": "заявлено", "period_from": "01.09.2025",
                 "period_to": "31.12.2025", "basis": "трудовой договор", "amount_today": "640 000"},
                {"title": "Компенсация за задержку выплат (ст. 236 ТК РФ)", "status": "заявлено",
                 "basis": "ст. 236 ТК РФ", "amount_today": "72 450"},
                {"title": "Компенсация морального вреда", "status": "заявлено", "basis": "ст. 237 ТК РФ",
                 "amount_today": "100 000"},
            ],
            "totals": {"Итого имущественные требования": "712 450", "Всего": "812 450"},
            "totals_date": _ddmmyyyy(0), "calc_date": _ddmmyyyy(-2), "source": "расчёт представителя (пример)",
            "totals_by_status": {"заявлено": {"Всего": "812 450"}},
            "received": [], "received_totals": {"Осталось получить": "812 450"},
        },
        301: {
            "rows": [
                {"title": "Основной долг по договору подряда", "status": "заявлено", "basis": "договор подряда",
                 "amount_today": "1 900 000"},
                {"title": "Проценты по ст. 395 ГК РФ", "status": "заявлено", "basis": "ст. 395 ГК РФ",
                 "amount_today": "280 000"},
            ],
            "totals": {"Итого имущественные требования": "2 180 000", "Всего": "2 180 000"},
            "totals_date": _ddmmyyyy(0), "calc_date": _ddmmyyyy(-10), "source": "расчёт представителя (пример)",
            "received": [], "received_totals": {"Осталось получить": "2 180 000"},
        },
    }
    return data.get(case_id, {"rows": [], "totals": {}, "received": []})


def _parties(case_id):
    data = {
        101: [
            {"party_id": 1, "name": "ООО «Ромашка» (пример)", "role": "Конкурсный кредитор", "is_client": True,
             "org_name": "ООО «Ромашка»", "inn": "7700000001", "ogrn": "1150000000001",
             "legal_address": "г. Москва, ул. Примерная, д. 1 (пример)"},
            {"party_id": 2, "name": "ООО «Василёк» (пример)", "role": "Должник", "is_client": False,
             "org_name": "ООО «Василёк»", "inn": "7700000002", "ogrn": "1150000000002"},
            {"party_id": 3, "name": "Управляющий А.А. (пример)", "role": "Конкурсный управляющий", "is_client": False,
             "note": "СРО «Пример»"},
        ],
        201: [
            {"party_id": 4, "name": "Иванов Иван Иванович (пример)", "role": "Истец (работник)", "is_client": True,
             "last_name": "Иванов", "first_name": "Иван", "middle_name": "Иванович", "birth_date": "01.01.1985",
             "address_live": "г. Москва (пример)", "phone": "+7 900 000-00-00"},
            {"party_id": 5, "name": "ООО «СтройМонтаж» (пример)", "role": "Ответчик (работодатель)", "is_client": False,
             "org_name": "ООО «СтройМонтаж»", "inn": "7700000003", "ogrn": "1150000000003",
             "legal_address": "г. Москва, ул. Строителей, д. 5 (пример)"},
        ],
        301: [
            {"party_id": 6, "name": "ООО «Вектор» (пример)", "role": "Истец", "is_client": True,
             "org_name": "ООО «Вектор»", "inn": "5000000004", "ogrn": "1155000000004"},
            {"party_id": 7, "name": "АО «Подрядчик» (пример)", "role": "Ответчик", "is_client": False,
             "org_name": "АО «Подрядчик»", "inn": "5000000005", "ogrn": "1155000000005"},
        ],
    }
    return {"parties": data.get(case_id, [])}


def _files(case_id):
    base = {
        101: [
            {"name": "Заявление о включении в реестр.pdf", "modified": _ddmmyyyy(-40), "size": 240000},
            {"name": "Определение о наблюдении.pdf", "modified": _ddmmyyyy(-120), "size": 180000},
            {"name": "Отзыв на оспаривание сделки (проект).docx", "modified": _ddmmyyyy(-2), "size": 52000},
        ],
        201: [
            {"name": "Исковое заявление (трудовой спор).docx", "modified": _ddmmyyyy(-20), "size": 68000},
            {"name": "Расчёт задолженности по зарплате.xlsx", "modified": _ddmmyyyy(-2), "size": 31000},
            {"name": "Трудовой договор (копия).pdf", "modified": _ddmmyyyy(-25), "size": 410000},
        ],
        301: [
            {"name": "Исковое заявление (договор подряда).docx", "modified": _ddmmyyyy(-12), "size": 59000},
            {"name": "Акты выполненных работ.pdf", "modified": _ddmmyyyy(-12), "size": 520000},
        ],
    }
    folder = "Папка дела (пример, в демо файлы не открываются)"
    files = []
    for i, f in enumerate(base.get(case_id, [])):
        f = dict(f)
        f["path"] = f"demo://{case_id}/{i}"
        files.append(f)
    return {"folder": folder, "files": files}


def _brief(case_id):
    briefs = {
        101: "## Анализ дела (пример)\n\n**Суть:** представляем интересы конкурсного кредитора в деле о банкротстве.\n\n"
             "- Требование включено в третью очередь реестра.\n"
             "- Идёт обособленный спор об оспаривании сделки должника (подозрительная сделка).\n"
             "- **Задача к заседанию:** подать отзыв, обосновать экономическую целесообразность сделки.\n\n"
             "*Это демонстрационный, вымышленный текст.*",
        201: "## Анализ дела (пример)\n\n**Суть:** трудовой спор, взыскание зарплаты и восстановление на работе.\n\n"
             "- Доверитель уволен без окончательного расчёта.\n"
             "- Заявлено: долг по зарплате, компенсация по ст. 236 ТК РФ, моральный вред.\n"
             "- **Сильная позиция:** переписка о фактическом допуске к работе.\n\n"
             "*Это демонстрационный, вымышленный текст.*",
        301: "## Анализ дела (пример)\n\n**Суть:** взыскание задолженности по договору подряда в арбитраже.\n\n"
             "- Работы приняты по актам, оплата не произведена.\n"
             "- Заявлены основной долг и проценты по ст. 395 ГК РФ.\n\n"
             "*Это демонстрационный, вымышленный текст.*",
    }
    b = briefs.get(case_id)
    if not b:
        return {"brief": "", "note": "Сводка «Анализ дела» по этому примеру не подготовлена."}
    return {"brief": b, "file": "demo", "modified": _dt(-1, "09:00")}


def _contacts(case_id):
    data = {
        101: {"court": "Арбитражный суд города Москвы", "address": "г. Москва, ул. Большая Тульская, д. 17 (пример)",
              "phones": "+7 495 600-99-26", "site": "https://msk.arbitr.ru", "judge": "Петрова М.И."},
        201: {"court": "Бутырский районный суд города Москвы", "address": "г. Москва, ул. Образцова, д. 1 (пример)",
              "phones": "+7 495 600-00-00", "site": "https://mos-gorsud.ru", "judge": "Сидорова А.А."},
        301: {"court": "Арбитражный суд Московской области", "address": "г. Москва, пр. Академика Сахарова, д. 18 (пример)",
              "phones": "+7 495 600-00-01", "site": "https://asmo.arbitr.ru", "judge": "Кузнецов Д.В."},
    }
    c = data.get(case_id, {"court": "Суд (пример)"})
    c = dict(c)
    c["note"] = "Контакты вымышленные (демо)."
    return c


# ====================================================================== действия (/api/*)
def _case(a, cases):
    cid = a.get("id") or a.get("case_id")
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        cid = None
    c = cases.get(cid)
    if c is None:
        raise ValueError("дело не найдено (демо)")
    return c


def _change_kind(name):
    return name


def _recent_changes():
    return [
        {"when": _dt(-1, "08:42"), "kind": "Назначено заседание",
         "text": "Назначено судебное заседание на " + _ddmmyyyy(16), "case_id": 301,
         "number": "А41-73974/2026", "client": "ООО «Вектор» (пример)"},
        {"when": _dt(-1, "08:41"), "kind": "Новый документ",
         "text": "Опубликовано определение о принятии иска к производству", "case_id": 201,
         "number": "02-4855/2026", "client": "Иванов И.И. (пример)"},
        {"when": _dt(-2, "08:40"), "kind": "Движение по делу",
         "text": "Назначен обособленный спор об оспаривании сделки должника на " + _ddmmyyyy(9), "case_id": 103,
         "number": "А40-100500/2025 (сделка)", "client": "ООО «Ромашка» (пример)"},
        {"when": _dt(-20, "14:30"), "kind": "Новый документ",
         "text": "Определение о включении требования в реестр", "case_id": 102,
         "number": "А40-100500/2025 (требование)", "client": "ООО «Ромашка» (пример)"},
    ]


def _hearings():
    return [
        {"when": _dt(2, "15:00"), "case_id": 201, "client": "Иванов И.И. (пример)", "number": "02-4855/2026",
         "court": "Бутырский районный суд города Москвы", "opponent": "ООО «СтройМонтаж» (пример)"},
        {"when": _dt(9, "11:30"), "case_id": 103, "client": "ООО «Ромашка» (пример)",
         "number": "А40-100500/2025 (сделка)", "court": "Арбитражный суд города Москвы",
         "opponent": "Контрагент должника (пример)"},
        {"when": _dt(16, "09:40"), "case_id": 301, "client": "ООО «Вектор» (пример)", "number": "А41-73974/2026",
         "court": "Арбитражный суд Московской области", "opponent": "АО «Подрядчик» (пример)"},
    ]


def _all_deadlines():
    out = []
    for c in _cases().values():
        for d in c.get("deadlines", []):
            dd = datetime.strptime(d["due_date"], "%Y-%m-%d").date()
            out.append({"deadline_id": d["deadline_id"], "due_date": d["due_date"],
                        "days_left": (dd - _today().date()).days, "title": d["title"], "case_id": c["case_id"],
                        "number": c["number"], "court": c["court"], "client": c["client"], "basis": d.get("basis", ""),
                        "note": d.get("note", ""), "legal_due": None})
    out.sort(key=lambda x: x["due_date"])
    return out


def a_overview(a):
    cases = _cases()
    live = [c for c in cases.values() if c["state"] != "Архив"]
    dls = _all_deadlines()
    by_case = [
        {"case_id": 101, "number": "А40-100500/2025", "client": "ООО «Ромашка» (пример)",
         "remaining": 3450000, "planned": 3450000},
        {"case_id": 201, "number": "02-4855/2026", "client": "Иванов И.И. (пример)",
         "remaining": 812450, "planned": 812450},
        {"case_id": 301, "number": "А41-73974/2026", "client": "ООО «Вектор» (пример)",
         "remaining": 2180000, "planned": 2180000},
    ]
    remaining = sum(x["remaining"] for x in by_case)
    planned = sum(x["planned"] for x in by_case)
    return {"version": _ver(), "now": _today().strftime("%Y-%m-%d %H:%M"),
            "money": {"remaining": remaining, "planned": planned,
                      "remaining_text": _money(remaining), "planned_text": _money(planned), "cases": by_case},
            "cases_total": len(cases), "cases_live": len(live), "failed": 0,
            "last_checked": _dt(-1, "08:42"), "checking": False,
            "hearings": _hearings(), "deadlines": dls, "recent": _recent_changes(),
            "mos_lk_last": _dt(-1, "08:30"), "gas_last": _dt(-1, "08:35")}


def a_cases(a):
    cases = _cases()
    query = (a.get("query") or "").lower().strip()
    state = a.get("state") or "active"
    group = a.get("group") or ""
    rows = []
    for c in cases.values():
        if state == "active" and c["state"] in ("Архив", "Завершено"):
            continue
        if state not in ("active", "all") and c["state"] != state:
            continue
        if group and group not in c.get("groups", []):
            continue
        if query and query not in " ".join(str(c.get(k) or "") for k in
                                           ("number", "client", "court", "opponent", "parties")).lower():
            continue
        rows.append({"case_id": c["case_id"], "number": c["number"], "client": c["client"], "court": c["court"],
                     "state": c["state"], "instance": c["instance"], "next_hearing": c["next_hearing"],
                     "opponent": c["opponent"], "groups": c.get("groups", []),
                     "check_status": "ok", "monitored": c["monitored"]})
    rows.sort(key=lambda x: (x["next_hearing"] or "9999"))
    return {"cases": rows, "total": len(rows), "states": list(DEMO_STATES), "groups": list(DEMO_GROUPS)}


def a_case(a):
    cases = _cases()
    c = copy.deepcopy(_case(a, cases))
    c["editable"] = dict(EDITABLE)
    c["values"] = {k: c.get(k, "") for k in EDITABLE}
    c["values"]["monitored"] = c["monitored"]
    c["states"], c["instances"], c["categories"] = list(DEMO_STATES), list(DEMO_INSTANCES), list(DEMO_CATEGORIES)
    c["all_groups"] = list(DEMO_GROUPS)
    c["check_status"] = "ok"
    c["changes"] = [{"when": x["when"], "kind": x["kind"], "text": x["text"]}
                    for x in _recent_changes() if x["case_id"] == c["case_id"]]
    return c


def a_case_sums(a):
    return _sums(_case(a, _cases())["case_id"])


def a_case_parties(a):
    return _parties(_case(a, _cases())["case_id"])


def a_case_files(a):
    return _files(_case(a, _cases())["case_id"])


def a_case_brief(a):
    return _brief(_case(a, _cases())["case_id"])


def a_case_contacts(a):
    return _contacts(_case(a, _cases())["case_id"])


def a_read_act(a):
    return {"name": "Судебный акт (пример)", "text": "Это демонстрационный текст судебного акта.\n\n"
            "В настоящей программе здесь отображается распознанный текст акта, загруженного с сайта суда. "
            "Все данные в демоверсии вымышленные."}


def a_read_file(a):
    return {"text": "Демонстрационный документ. В программе здесь отображается текст файла из папки дела. "
            "В демоверсии файлы не открываются - данные вымышленные."}


def a_changes(a):
    kinds = ["Назначено заседание", "Дата заседания", "Новый документ", "Движение по делу", "Сбой проверки",
             "Изменено вручную", "Сведения о деле"]
    hidden_default = ["Изменено вручную"]
    hidden = set(a["hidden"]) if isinstance(a.get("hidden"), list) else set(hidden_default)
    query = (a.get("query") or "").lower().strip()
    items = []
    for x in _recent_changes():
        if x["kind"] in hidden:
            continue
        if query and query not in (x["text"] + " " + (x["number"] or "") + " " + (x["client"] or "")).lower():
            continue
        items.append({"when": x["when"], "kind": x["kind"], "text": x["text"], "case_id": x["case_id"],
                      "number": x["number"], "client": x["client"], "court": ""})
    return {"kinds": kinds, "hidden_default": hidden_default, "hidden": sorted(hidden), "items": items,
            "total": len(items)}


def a_deadlines(a):
    days = int(a.get("days") or 60)
    items = [d for d in _all_deadlines() if d["days_left"] <= days]
    return {"items": items}


def a_writs(a):
    return {"items": [
        {"case_id": 201, "number": "02-4855/2026", "client": "Иванов И.И. (пример)",
         "court": "Бутырский районный суд города Москвы", "state": "не запрошен", "days": 0,
         "detail": "Исполнительный лист запрашивается после вступления решения в силу (пример)."},
    ], "note": "В программе здесь собираются дела, где исполнительный лист задержан или не запрошен."}


def a_plan(a):
    out = []
    for c in _cases().values():
        plan = c.get("hearing_plan", [])
        if plan and c.get("next_hearing"):
            out.append({"case_id": c["case_id"], "client": c["client"], "number": c["number"],
                        "hearing": c["next_hearing"], "items": plan})
    return {"cases": out}


def a_gas(a):
    appeals = [
        {"number": "OBG-2026-0001", "date": "12.01.2026", "kind": "Подача иска (электронно)", "court":
         "Бутырский районный суд города Москвы", "case_number": "02-4855/2026", "status": "Зарегистрировано",
         "case_id": 201},
    ]
    query = (a.get("query") or "").lower().strip()
    if query:
        appeals = [x for x in appeals if query in json.dumps(x, ensure_ascii=False).lower()]
    return {"appeals": appeals, "total": len(appeals)}


def a_moslk(a):
    return {"docs": {"total": 1, "items": [
                {"number": "ЭД-2026-000123", "filed": "12.01.2026", "court": "Бутырский районный суд города Москвы",
                 "party": "Иванов И.И. (пример)", "case_number": "02-4855/2026", "status": "Принято",
                 "comment": "", "case_id": 201}]},
            "access": {"total": 1, "items": [
                {"number": "ОЗН-2026-45", "filed": _ddmmyyyy(-3), "court": "Бутырский районный суд города Москвы",
                 "party": "Иванов И.И. (пример)", "case_number": "02-4855/2026",
                 "status": "Ожидает рассмотрения", "comment": "ознакомление с материалами", "case_id": 201}]},
            "last": _dt(-1, "08:30")}


def a_stale(a):
    return {"total": 1, "items": [
        {"source": "mos-gorsud.ru", "number": "ОЗН-2026-45", "filed": _ddmmyyyy(-12),
         "court": "Бутырский районный суд города Москвы", "case_number": "02-4855/2026", "case_id": 201,
         "status": "Ожидает рассмотрения", "days": 12, "problem": "Ходатайство об ознакомлении без ответа 12 дней",
         "template": "Напоминание в суд"}]}


DEMO_COURTS = [
    {"name": "Бутырский районный суд города Москвы", "region": "Москва"},
    {"name": "Арбитражный суд города Москвы", "region": "Москва"},
    {"name": "Арбитражный суд Московской области", "region": "Московская область"},
    {"name": "Второй кассационный суд общей юрисдикции", "region": "Москва"},
]


def a_courts(a):
    q = (a.get("query") or "").lower().strip()
    return {"courts": [c for c in DEMO_COURTS if not q or q in c["name"].lower()]}


def a_court_contacts(a):
    name = a.get("court") or a.get("query") or ""
    for cid, cc in ((101, 101), (201, 201), (301, 301)):
        c = _contacts(cid)
        if c["court"] == name:
            return c
    return {"court": name or "Суд (пример)", "note": "Контакты вымышленные (демо)."}


def a_search_files(a):
    q = (a.get("query") or "").strip()
    if not q:
        raise ValueError("введите текст для поиска")
    return {"results": [
        {"name": "Исковое заявление (трудовой спор).docx", "path": "demo://201/0",
         "snippet": "…взыскать задолженность по заработной плате и компенсацию по ст. 236 ТК РФ…",
         "case": "Иванов И.И. (пример)"},
        {"name": "Отзыв на оспаривание сделки (проект).docx", "path": "demo://101/2",
         "snippet": "…сделка совершена в процессе обычной хозяйственной деятельности…",
         "case": "ООО «Ромашка» (пример)"},
    ]}


def a_calc236(a):
    """Иллюстративный расчёт компенсации по ст. 236 ТК РФ (демо, значения примерные)."""
    return {"interest": 72450.00, "periods": [
        {"from": "2026-01-01", "to": "2026-02-15", "days": 46, "rate": 21.0, "sum": 41238.00},
        {"from": "2026-02-16", "to": _d(0), "days": 30, "rate": 20.0, "sum": 31212.00},
    ], "note": "Пример расчёта. В программе расчёт делается по ключевой ставке Банка России на фактические даты."}


def a_overview_program(a):
    cases = _cases()
    facts = [["Версия программы", _ver()], ["Дел всего", len(cases)],
             ["- В производстве", sum(1 for c in cases.values() if c["state"] == "В производстве")],
             ["- Рассмотрено", sum(1 for c in cases.values() if c["state"] == "Рассмотрено")],
             ["Последнее чтение ГАС «Правосудие»", _dt(-1, "08:35")],
             ["Последнее чтение кабинета mos-gorsud.ru", _dt(-1, "08:30")]]
    sections = [
        {"title": "Сбои проверки", "items": []},
        {"title": "Дела без доверителя", "items": []},
        {"title": "Дела без ссылки на сайт суда", "items": []},
        {"title": "Дела не отслеживаются", "items": []},
    ]
    return {"facts": facts, "sections": sections}


# --- формы: в демо показывают результат, но ничего не сохраняют ---
_DEMO_NOTE = "Это демоверсия: изменения не сохраняются. В программе действие выполняется и записывается в дело."


def a_add_note(a):
    return {"ok": True, "notes": "(демо) примечание не сохранено", "note": _DEMO_NOTE}


def a_add_deadline(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_deadline_done(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_update_case(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_set_groups(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_plan_item(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_add_plan_item(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_add_receipt(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_delete_receipt(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_set_writ(a):
    return {"ok": True, "note": _DEMO_NOTE}


def a_check(a):
    return {"ok": True, "note": "В демоверсии проверка на сайтах судов не выполняется - это пример. "
            "В программе здесь запускается проверка выбранных дел на сайтах судов."}


def a_add_case(a):
    return {"ok": True, "note": "В демоверсии дело не добавляется. В программе дело добавляется по ссылке на карточку "
            "суда (sudrf.ru, mos-gorsud.ru, КАД) и ставится в мониторинг."}


def a_delete_case(a):
    return {"ok": True, "note": _DEMO_NOTE}


DEMO_API = {name[2:]: fn for name, fn in dict(globals()).items() if name.startswith("a_") and callable(fn)}


def _ver():
    from . import __version__
    return __version__


def _money(v):
    return f"{int(round(v)):,}".replace(",", " ") + " ₽"


# ====================================================================== страница демо
EXPL = {
    "home": "Сводка по всем делам: сколько денег заявлено и осталось получить, ближайшие заседания и сроки, последние "
            "изменения с сайтов судов. Программа сама проверяет дела и показывает, что изменилось.",
    "cases": "Реестр всех дел с поиском по доверителю, номеру, суду и сторонам. По каждому делу - карточка: движение, "
             "сроки, акты, суммы, исполнительные листы, стороны, план к заседанию, файлы, анализ и телефоны суда.",
    "journal": "Журнал всех изменений по делам с фильтром по видам событий: новые заседания, документы, движение по "
               "делу. Программа отслеживает сайты судов и записывает сюда каждое изменение.",
    "cal": "Процессуальные сроки и заседания в одном месте, с обратным отсчётом дней. Можно выгрузить календарь (.ics) "
           "в телефон, чтобы не пропустить ни одной даты.",
    "more": "Дополнительные разделы: исполнительные листы, план к заседаниям, ГАС «Правосудие», личный кабинет "
            "mos-gorsud.ru, зависшие обращения, телефоны судов, калькулятор по ст. 236 ТК РФ, поиск по материалам дел.",
}


def demo_page():
    """Страница демо: та же веб-версия, но с демо-оформлением, без входа и на вымышленных данных."""
    from .web_ui import PAGE
    page = PAGE.replace("{{VERSION}}", _ver() + " (демо)").replace("{{CREDIT}}", f"Разработка: {_AUTHOR}, {_COMPANY}")
    page = page.replace("<title>Мониторинг судебных дел</title>",
                        "<title>Мониторинг судебных дел - демоверсия</title>")

    demo_css = """
.demobar{background:#A15C00;color:#fff;padding:9px 14px;font-size:13px;line-height:1.35;text-align:center}
.demobar b{font-weight:700}
.demobar a{color:#fff;text-decoration:underline;font-weight:600;white-space:nowrap}
.demoinfo{max-width:820px;margin:10px auto 0;padding:0 12px}
.demonote{background:var(--accent-soft);color:var(--ink);border-radius:12px;padding:11px 14px;font-size:13.5px;line-height:1.4}
.demonote b{color:var(--accent)}
.demo-order{margin:10px 0 0;text-align:center}
.demo-order a{display:inline-block;background:var(--accent);color:#fff;border-radius:10px;padding:10px 18px;font-weight:600;font-size:14px}
</style></head>"""
    page = page.replace("</style></head>", demo_css)

    bar = ('<div class="demobar"><b>' + MARK + '.</b> Это ознакомительная демоверсия программы. '
           'Данные вымышленные, суды не опрашиваются. '
           '<a href="' + DEMO_ORDER_CONTACT + '">Заказать у разработчика</a> &nbsp;·&nbsp; '
           f'Разработчик: {_AUTHOR}, {_COMPANY}, <a href="tel:{_PHONE.replace(" ", "").replace("-", "")}">{_PHONE}</a></div>')
    page = page.replace("<body>", "<body>\n" + bar, 1)
    return page


# JS демо-режима добавляется в конце страницы (переопределяет вход и добавляет пояснения с кнопкой заказа).
_DEMO_JS = r"""
/* ------- демо-режим ------- */
const DEMO_ORDER=%(order)s;
const DEMO_EXPL=%(expl)s;
function demoOrder(){return '<div class="demo-order"><a href="'+DEMO_ORDER+'" target="_blank" rel="noopener">Заказать у разработчика</a></div>'}
function demoInfo(t){var el=document.getElementById("demoinfo");if(!el)return;
  var x=DEMO_EXPL[t]||"";el.innerHTML=(x?'<div class="demonote"><b>Что умеет программа.</b> '+x+'</div>':'')+demoOrder()}
showLogin=function(){start()};
logout=function(){toast("Это демоверсия - вход и выход не нужны.")};
var _render=render;render=async function(f){await _render(f);demoInfo(TAB)};
"""


def demo_js():
    return _DEMO_JS % {"order": json.dumps(DEMO_ORDER_CONTACT, ensure_ascii=False),
                       "expl": json.dumps(EXPL, ensure_ascii=False)}


def _full_page():
    page = demo_page()
    # контейнеры для демо-пояснений (над основным содержимым)
    page = page.replace('<main id="main"></main>', '<div id="demoinfo" class="demoinfo"></div><main id="main"></main>')
    # демо-JS перед вызовом start()
    page = page.replace("\nstart();\n</script>", "\n" + demo_js() + "\nstart();\n</script>")
    return page


# ====================================================================== сервер
def _ics_demo():
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//CourtMonitor//Demo//RU\r\n"
            "BEGIN:VEVENT\r\nUID:demo-1@court-monitor\r\nSUMMARY:Пример: судебное заседание (демо)\r\n"
            "DESCRIPTION:Демонстрационные данные\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def _handler():
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "CourtMonitorDemo"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype, headers=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False, default=str), "application/json; charset=utf-8")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            try:
                return json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                return {}

        def do_GET(self):
            p = urlparse(self.path).path
            if p in ("/", "/index.html"):
                return self._send(200, _full_page(), "text/html; charset=utf-8")
            if p == "/ping":
                return self._send(200, "ok", "text/plain; charset=utf-8")
            if p == "/manifest.json":
                return self._json(200, {"name": "Мониторинг судебных дел - демо", "short_name": "Суды (демо)",
                                        "start_url": "/", "display": "standalone", "background_color": "#f4f6fa",
                                        "theme_color": "#39404B",
                                        "icons": [{"src": "/icon.png", "sizes": "180x180", "type": "image/png"}]})
            if p in ("/icon.png", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico"):
                from .web_icon import png
                return self._send(200, png(), "image/png", {"Cache-Control": "max-age=86400"})
            if p == "/ics":
                return self._send(200, _ics_demo(), "text/calendar; charset=utf-8")
            if p in ("/file", "/act"):
                return self._send(200, "Демонстрационный документ. В демоверсии файлы не открываются - "
                                  "данные вымышленные.", "text/plain; charset=utf-8")
            return self._send(404, "Не найдено", "text/plain; charset=utf-8")

        do_HEAD = do_GET

        def do_POST(self):
            p = urlparse(self.path).path
            data = self._body()
            if p in ("/login",):
                return self._json(200, {"ok": True})     # демо без пароля
            if p == "/logout":
                return self._json(200, {"ok": True})
            if not p.startswith("/api/"):
                return self._json(404, {"error": "не найдено"})
            fn = DEMO_API.get(p[5:])
            if fn is None:
                return self._json(404, {"error": "неизвестное действие"})
            try:
                return self._json(200, fn(data or {}))
            except (ValueError, KeyError) as ex:
                return self._json(400, {"error": str(ex).strip("'")})
            except Exception as ex:  # noqa
                return self._json(500, {"error": f"{type(ex).__name__}: {ex}"})
    return H


def make_server(port=DEFAULT_PORT, host="127.0.0.1"):
    """Создать (но не запускать) демо-сервер. Отдельный режим: настоящая база и кабинеты не задействованы."""
    httpd = ThreadingHTTPServer((host, port), _handler())
    httpd.daemon_threads = True
    return httpd


def serve(port=DEFAULT_PORT, host="0.0.0.0"):
    """Запустить демо-сервер (блокирующе). Для размещения на сайте/локальной проверки."""
    httpd = make_server(port, host)
    url = f"http://{host}:{port}"
    print(f"Демоверсия веб-версии запущена: {url}  (Ctrl+C - остановить)")
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nОстановка демоверсии.")
    finally:
        httpd.server_close()


def start_background(port=DEFAULT_PORT, host="127.0.0.1"):
    """Запустить демо-сервер в фоне, вернуть (httpd, thread) - для тестов и встраивания."""
    httpd = make_server(port, host)
    th = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True,
                          name="Веб-демо")
    th.start()
    return httpd, th
