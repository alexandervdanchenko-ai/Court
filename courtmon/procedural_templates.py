"""Versioned, offline procedural drafts, no signature, AI, or submission."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from hashlib import sha256
from typing import Mapping
import unicodedata
import re


class Process(str, Enum):
    GPK = "GPK"
    KAS = "KAS"
    APK = "APK"


class Scenario(str, Enum):
    WRIT = "writ"
    ACT_COPY = "act_copy"
    ACCESS = "access"


class Source(str, Enum):
    CASE_CARD = "case_card"
    COURT_RECORD = "court_record"
    USER_CONFIRMED = "user_confirmed"
    LOCAL_PROFILE = "local_profile"
    AUTHORITY_DOCUMENT = "authority_document"


@dataclass(frozen=True)
class Fact:
    value: str | bool | date = field(repr=False)
    source: Source
    verified_on: date


@dataclass(frozen=True)
class LegalReference:
    rule: str
    official_url: str


@dataclass(frozen=True)
class TemplateSpec:
    template_id: str
    version: str
    title: str
    process: Process
    scenario: Scenario
    reviewed_on: date
    references: tuple[LegalReference, ...]


@dataclass(frozen=True)
class Draft:
    spec: TemplateSpec
    text: str = field(repr=False)
    content_sha256: str = field(repr=False)
    provenance: tuple[tuple[str, Source, date], ...]
    review_checklist: tuple[str, ...]
    status: str = field(default="manual_review_required", init=False)
    signed: bool = field(default=False, init=False)
    can_auto_submit: bool = field(default=False, init=False)


class TemplateError(ValueError):
    """Fixed diagnostic and field identifier only, never raw personal values."""


# Official court publications confirm the cited core rules; not a certification
# of the entire consolidated code or every court's local procedure.
_REVIEWED_ON = date(2026, 12, 23)
_DISTRICT_INSTRUCTION = "https://files.sudrf.ru/827/information/doc20260409-060706.pdf"
_SOU_WRIT = "https://files.sudrf.ru/124/information/doc20250516-140311.pdf"
_SOU_ACCESS = _DISTRICT_INSTRUCTION
_APK_RIGHTS = "https://spb.arbitr.ru/process/prava"
_APK_WRIT = "https://fasmo.arbitr.ru/process/Issuance_execution"
_APK_E_WRIT = "https://kaluga.arbitr.ru/material/386170"
_APK_COPY = "https://fasmo.arbitr.ru/process/poluch_sud_akt"
_WRIT_LAW = {Process.GPK: "статьёй 428 ГПК РФ", Process.KAS: "статьёй 353 КАС РФ", Process.APK: "статьёй 319 АПК РФ"}
_ACCESS_LAW = {Process.GPK: "статьёй 35 ГПК РФ", Process.KAS: "статьёй 45 КАС РФ", Process.APK: "статьёй 41 АПК РФ"}
_TITLES = {Scenario.WRIT: "Заявление об исполнительном листе", Scenario.ACT_COPY: "Заявление о выдаче копии судебного акта",
           Scenario.ACCESS: "Ходатайство об ознакомлении с материалами дела"}


def _references(process, scenario):
    if scenario == Scenario.WRIT:
        if process == Process.APK:
            return (LegalReference("Ст. 319 АПК РФ — выдача листа", _APK_WRIT),
                    LegalReference("Ст. 319 АПК РФ — направление электронного листа судом", _APK_E_WRIT))
        return (LegalReference(_WRIT_LAW[process], _SOU_WRIT),
                LegalReference("Инструкция Суддепартамента № 36, ред. 30.12.2025", _DISTRICT_INSTRUCTION))
    if scenario == Scenario.ACCESS:
        return (LegalReference(_ACCESS_LAW[process], _APK_RIGHTS if process == Process.APK else _SOU_ACCESS),)
    if process == Process.APK:
        return (LegalReference("Ст. 41 АПК РФ — получение копий судебных актов", _APK_RIGHTS),
                LegalReference("Порядок выдачи копий", _APK_COPY))
    return (LegalReference("Инструкция Суддепартамента № 36, ред. 30.12.2025, выдача копий", _DISTRICT_INSTRUCTION),)


def get_spec(process: Process, scenario: Scenario) -> TemplateSpec:
    if not isinstance(process, Process) or not isinstance(scenario, Scenario):
        raise TemplateError("Вид судопроизводства или шаблон не поддерживается.")
    return TemplateSpec(f"{process.value.lower()}.{scenario.value}", "1.0-draft",
                        _TITLES[scenario], process, scenario, _REVIEWED_ON,
                        _references(process, scenario))


def list_specs() -> tuple[TemplateSpec, ...]:
    return tuple(get_spec(p, s) for p in Process for s in Scenario)


_USER = frozenset({Source.USER_CONFIRMED})
_RECORD = frozenset({Source.COURT_RECORD, Source.USER_CONFIRMED})
_IDENTITY = frozenset({Source.CASE_CARD, Source.COURT_RECORD, Source.USER_CONFIRMED, Source.LOCAL_PROFILE})
_AUTHORITY = frozenset({Source.AUTHORITY_DOCUMENT, Source.USER_CONFIRMED})
_ROLE = {
    Process.GPK: {"истец", "ответчик", "третье лицо", "заявитель", "заинтересованное лицо"},
    Process.KAS: {"административный истец", "административный ответчик", "заинтересованное лицо"},
    Process.APK: {"истец", "ответчик", "третье лицо", "заявитель", "заинтересованное лицо"},
}
# Only ordinary district court and first-instance arbitrazh court in v1.
_SUPPORTED_COURTS = {Process.GPK: "district", Process.KAS: "district", Process.APK: "arbitration_first"}


class _Read:
    def __init__(self, facts: Mapping[str, Fact], drafted_on: date):
        if not isinstance(facts, Mapping) or type(drafted_on) != date or len(facts) > 60:
            raise TemplateError("Неверные параметры черновика.")
        self.facts = facts
        self.drafted_on = drafted_on
        self.used = {}

    def get(self, key, kind, sources, *, choices=None, max_len=500):
        fact = self.facts.get(key)
        if not isinstance(fact, Fact) or not isinstance(fact.source, Source) or fact.source not in sources:
            raise TemplateError("Требуется подтверждённый источник: " + key)
        if type(fact.verified_on) != date or fact.verified_on > self.drafted_on:
            raise TemplateError("Некорректная дата проверки: " + key)
        if type(fact.value) != kind:
            raise TemplateError("Некорректный тип поля: " + key)
        value = fact.value
        if kind == str:
            if (not value or value != value.strip() or len(value) > max_len or
                    any(unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in value)):
                raise TemplateError("Недопустимый формат поля: " + key)
            if value.casefold() in {"нет сведений", "неизвестно", "нет данных", "н/д", "-", "unknown"}:
                raise TemplateError("Недостающие сведения: " + key)
        elif kind == date and (value > self.drafted_on or value > fact.verified_on):
            raise TemplateError("Дата в будущем относительно проверки: " + key)
        if choices is not None and value not in choices:
            raise TemplateError("Неподдерживаемое значение: " + key)
        self.used[key] = (fact.source, fact.verified_on)
        return value

    def text(self, key, sources=_IDENTITY, **kwargs):
        return self.get(key, str, sources, **kwargs)

    def yes(self, key, sources=_USER):
        value = self.get(key, bool, sources, choices={True})
        if self.facts[key].verified_on != self.drafted_on:
            raise TemplateError("Подтверждение необходимо актуализировать на дату черновика: " + key)
        return value

    def choice(self, key, choices, sources=_USER):
        return self.text(key, sources, choices=choices, max_len=80)

    def optional(self, key, sources=_IDENTITY, **kwargs):
        return self.text(key, sources, **kwargs) if key in self.facts else None

    def finish(self):
        if set(self.facts) != set(self.used):
            raise TemplateError("Есть лишние поля для выбранного сценария; проверьте маршрут и шаблон.")
        return tuple((key, src, verified) for key, (src, verified) in sorted(self.used.items()))


def _d(value: date):
    return value.strftime("%d.%m.%Y")


def build_draft(process: Process, scenario: Scenario, facts: Mapping[str, Fact], drafted_on: date) -> Draft:
    """Create plain unsigned text from explicit, provenance-bearing local facts.

    Never submits, signs, saves files, computes deadlines, or declares legal
    readiness. Only the supported standard scenario; out-of-scope stops.
    """
    spec = get_spec(process, scenario)
    r = _Read(facts, drafted_on)
    if drafted_on < spec.reviewed_on:
        raise TemplateError("Историческая редакция шаблона не подтверждена.")
    r.choice("court_kind", {_SUPPORTED_COURTS[process]}, _RECORD)
    court = r.text("court_name", _RECORD, max_len=200)
    case = r.text("case_number", _RECORD, max_len=100)
    r.yes("routing_confirmed")  # User verifies exact recipient and case link.
    r.yes("ordinary_procedure_confirmed")  # No special local/legal route.
    applicant = r.text("applicant_name")
    applicant_kind = r.choice("applicant_kind", {"individual", "organization"})
    role = r.choice("role", {"взыскатель"} if scenario == Scenario.WRIT else _ROLE[process], _RECORD)
    signer_mode = r.choice("signer_mode", {"self", "representative"})
    address = r.text("applicant_address")
    lines = [court, f"Дело № {case}", f"Заявитель ({role}): {applicant}", f"Адрес: {address}"]
    attachments = []
    if signer_mode == "representative":
        signer = r.text("signer_name")
        authority = r.text("authority_reference", _AUTHORITY)
        r.yes("authority_confirmed", _AUTHORITY)
        lines.extend([f"Представитель: {signer}", f"Полномочия: {authority}"])
        if r.choice("authority_document_location", {"attached", "case_file"}) == "attached":
            attachments.append("Документ, подтверждающий полномочия представителя.")
    else:
        if applicant_kind != "individual":
            raise TemplateError("Подписание организацией без отдельной проверки полномочий не поддерживается.")
        signer = applicant
    contact = r.optional("contact", _IDENTITY, max_len=200)
    if contact:
        lines.append(f"Контакт для связи: {contact}")

    checklist = [
        "Проверить действующие нормы, процессуальный статус и правила конкретного суда на дату подачи.",
        "Сверить выбранный суд и дело, полномочия, способ подачи и необходимые приложения.",
        "Проверить и законно подписать документ. Изображение подписи не заменяет требуемую электронную подпись.",
    ]

    if scenario in (Scenario.WRIT, Scenario.ACT_COPY):
        # A distinct case number in a higher instance requires a separate linked
        # act workflow; this simple draft never silently selects it.
        act_case = r.text("act_case_number", _RECORD, max_len=100)
        if act_case != case:
            raise TemplateError("Судебный акт относится к иному номеру дела; нужна отдельная подтверждённая привязка.")
        act_court = r.text("act_court_name", _RECORD, max_len=200)
        if act_court != court:
            raise TemplateError("Судебный акт другого суда; нужна отдельная подтверждённая привязка.")
        act_kind = r.choice("act_kind", {"решение"} if scenario == Scenario.WRIT else {"решение", "определение"}, _RECORD)
        act_date = r.get("act_date", date, _RECORD)
        r.yes("act_court_confirmed")
        act = f"{act_kind} от {_d(act_date)} по делу № {case}"

    if scenario == Scenario.WRIT:
        r.yes("single_creditor_debtor_confirmed")
        r.yes("no_prior_writ_confirmed")
        r.yes("no_enforcement_block_confirmed")
        r.yes("nonbudget_standard_route_confirmed")
        r.yes("enforceable_obligation_confirmed")
        debtor = r.text("debtor_name")
        if debtor.casefold() == applicant.casefold():
            raise TemplateError("Взыскатель и должник совпадают; проверьте выбранных участников.")
        basis = r.choice("enforcement_basis", {"final", "immediate"}, _RECORD)
        effective = r.get("enforcement_basis_date", date, _RECORD)
        if effective < act_date:
            raise TemplateError("Дата основания исполнения предшествует судебному акту.")
        factual = (f"Судебный акт вступил в законную силу {_d(effective)}."
                   if basis == "final" else f"Немедленное исполнение предусмотрено: {r.text('immediate_basis_reference', _RECORD)}.")
        route = r.choice("writ_route", {"issue_paper", "court_electronic_fssp"})
        title = "Заявление о выдаче исполнительного листа" if route == "issue_paper" else "Ходатайство о направлении исполнительного листа для исполнения"
        body = [f"Принято {act}.", f"Взыскатель: {applicant}. Должник: {debtor}.",
                factual, f"В соответствии с {_WRIT_LAW[process]} прошу:"]
        if route == "issue_paper":
            delivery = r.choice("paper_delivery", {"court_pickup", "postal"})
            if delivery == "court_pickup":
                body.append("Выдать исполнительный лист взыскателю для получения в суде.")
            else:
                mailing = r.text("postal_address")
                body.append(f"Направить исполнительный лист взыскателю почтовым отправлением по адресу: {mailing}.")
        else:
            destination = r.text("fssp_destination", _RECORD)
            r.yes("execution_destination_confirmed")
            # Authority and detail completeness are attested, not inferred.
            r.yes("court_execution_details_checked")
            creditor_details = r.text("creditor_execution_details", _AUTHORITY | _IDENTITY)
            debtor_details = r.text("debtor_execution_details", _AUTHORITY | _IDENTITY)
            money = r.get("monetary_recovery", bool, _RECORD)
            body.extend([f"Сведения о взыскателе для оформления: {creditor_details}.",
                         f"Сведения о должнике для оформления: {debtor_details}."])
            if money:
                account = r.text("creditor_account", _AUTHORITY | _USER, max_len=20)
                bic = r.text("creditor_bank_bic", _AUTHORITY | _USER, max_len=9)
                bank = r.text("creditor_bank_name", _AUTHORITY | _USER)
                r.yes("creditor_bank_details_confirmed")
                if not re.fullmatch(r"[0-9]{20}", account) or not re.fullmatch(r"[0-9]{9}", bic):
                    raise TemplateError("Некорректный формат банковских реквизитов; проверьте счёт взыскателя.")
                body.append(f"Банковские реквизиты взыскателя: {bank}, БИК {bic}, счёт {account}.")
            body.extend([f"Оформить и направить судом исполнительный лист в форме электронного документа с усиленной квалифицированной электронной подписью судьи для исполнения в {destination}.",
                         "Просьба сообщить дату направления и реквизиты исполнительного листа."])
            checklist.append("Электронный оригинал ИЛ подписывает УКЭП судья и направляет сам суд; это ходатайство, не электронный ИЛ.")
            checklist.append("Проверить обязательные сведения для исполнительного документа, точную территориальность и банковские реквизиты взыскателя.")
        checklist.append("Исключить повторное получение/предъявление, изменение или приостановление исполнения, особый бюджетный порядок и множественность листов.")

    elif scenario == Scenario.ACT_COPY:
        title = _TITLES[scenario]
        copy_kind = r.choice("copy_kind", {"ordinary", "certified", "certified_final"})
        delivery = r.choice("copy_delivery", {"court_pickup", "postal", "official_electronic"})
        requested = "копию"
        if copy_kind != "ordinary":
            requested = "надлежащим образом заверенную копию"
        if copy_kind == "certified_final":
            effective = r.get("effective_date", date, _RECORD)
            if effective < act_date:
                raise TemplateError("Дата вступления в силу предшествует судебному акту.")
        mark = " с отметкой суда о вступлении в законную силу" if copy_kind == "certified_final" else ""
        body = [f"Прошу предоставить {requested} судебного акта ({act}){mark}."]
        if process == Process.APK:
            body.insert(0, "Руководствуясь статьёй 41 АПК РФ, обращаюсь с настоящим заявлением.")
        if delivery == "court_pickup":
            body.append("Прошу подготовить документ для получения в суде.")
        elif delivery == "postal":
            mailing = r.text("postal_address")
            body.append(f"Прошу направить копию по адресу: {mailing}.")
        else:
            body.append("Прошу предоставить документ посредством официальной электронной системы суда при наличии такой возможности.")
            checklist.append("Проверить, допускается ли выбранный электронный способ для требуемого вида заверенной копии.")
        checklist.append("Сверить акт, инстанцию и нужный вид заверения; не считать дату вступления в силу установленной самим шаблоном.")

    else:
        title = _TITLES[scenario]
        access = r.choice("access_mode", {"court_visit", "official_electronic"})
        scope = r.choice("material_scope", {"all", "specified"})
        selection = "со всеми доступными материалами" if scope == "all" else "с указанными материалами"
        body = [f"В соответствии с {_ACCESS_LAW[process]} прошу предоставить возможность ознакомиться {selection} дела № {case}."]
        if scope == "specified":
            body.append("Запрашиваемые материалы: " + r.text("requested_materials", _USER) + ".")
        if access == "court_visit":
            body.append("Прошу согласовать дату и время ознакомления в суде.")
            if r.get("own_copies_requested", bool, _USER):
                body.append("Прошу разрешить изготовление копий собственными техническими средствами в установленном порядке.")
        else:
            body.append("Прошу предоставить доступ посредством официальной электронной системы суда при наличии технической возможности и необходимых разрешений.")
            body.append("При невозможности электронного ознакомления прошу сообщить порядок согласования очного ознакомления.")
            checklist.append("Проверить доступ именно к выбранному делу; никакой автоматической загрузки закрытых материалов.")
        checklist.append("Ознакомление осуществляется в пределах подтверждённых процессуальных прав; не предполагать доступ к закрытым материалам.")

    # Separate unsigned draft; caller cannot mark it signed or submit-ready.
    lines.extend(["", title, "", *body])
    if attachments:
        lines.extend(["", "Приложение:", *attachments])
    lines.extend(["", f"Дата: {_d(drafted_on)}", f"Подпись: __________________  {signer}"])
    text = "\n".join(lines) + "\n"
    provenance = r.finish()
    return Draft(spec, text, sha256(text.encode("utf-8")).hexdigest(), provenance, tuple(checklist))
