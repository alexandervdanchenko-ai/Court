"""Closed synthetic reconciliation queue; no routes, writes, credentials or grants."""
from dataclasses import dataclass
from html import escape
import re
from .tochka_receipt_evidence import Expected, Evidence, classify

_STATUS = {
    "pending": ("Ожидает", "Нужна сверка с журналом кассы и ОФД/ФНС"),
    "failed": ("Ошибка", "Подтверждён сбой кассы; передать бухгалтеру"),
    "mismatch": ("Расхождение", "Сопоставить заказ и фискальный документ"),
    "duplicate": ("Повтор документа", "Не выдавать повторный чек"),
    "duplicate_event": ("Повтор операции", "Не закрывать повторно"),
    "manual_correction_required": ("Коррекция", "Только бухгалтерская сверка"),
    "manual_advance_settlement_required": ("Аванс / зачёт", "Нужна сверка полного цикла"),
    "blocked_registry_incomplete": ("Заблокировано", "Реестр сверки неполон"),
    "blocked_original_receipt_unknown": ("Заблокировано", "Не подтверждён исходный чек"),
    "blocked_untrusted": ("Заблокировано", "Нет доверенного подтверждения"),
    "blocked_independent_confirmation_missing": ("Заблокировано", "Нет подтверждения ОФД/ФНС"),
    "blocked_malformed_document": ("Заблокировано", "Недостаточно данных документа"),
    "blocked_manual_verification_incomplete": ("Заблокировано", "Проверка реквизитов и доставки не завершена"),
    "synthetic_match_only": ("Совпадение на учебных данных", "Реальная фискализация не подтверждена"),
}
_KIND = {"sale":"Приход", "refund":"Возврат", "advance":"Аванс",
         "settlement":"Зачёт аванса", "correction_sale":"Коррекция прихода",
         "correction_refund":"Коррекция возврата"}

class QueueDenied(ValueError):
    """Fixed diagnostics; never include bank or customer metadata."""

@dataclass(frozen=True)
class SyntheticCase:
    expected: Expected
    evidence: Evidence | None
    used_keys: tuple = ()
    used_events: tuple = ()
    registry_complete: bool = False

def _guard(role, synthetic):
    # This is NOT authentication: future closed admin route must independently
    # enforce identity, tenant and permissions. Role is a local fixture selector.
    if synthetic is not True or type(role) is not str or role not in ("owner","admin"):
        raise QueueDenied("synthetic_admin_only")

def _ref(v):
    return type(v) is str and re.fullmatch(r"fixture-[A-Za-z0-9_-]{1,60}", v) is not None

def _amount(v):
    if type(v) is not int or not 0 < v <= 10**12:
        raise QueueDenied("invalid_fixture")
    return f"{v//100:,}".replace(",", " ") + f",{v%100:02d} ₽"

def _project(case):
    if type(case) is not SyntheticCase or type(case.expected) is not Expected:
        raise QueueDenied("invalid_fixture")
    expected = case.expected
    if not _ref(expected.order) or type(expected.kind) is not str or expected.kind not in (
        "sale","refund","advance","settlement"):
        raise QueueDenied("invalid_fixture")
    amount = _amount(expected.amount_minor)
    code = classify(expected,case.evidence,used_keys=case.used_keys,
                    used_events=case.used_events,registry_complete=case.registry_complete,
                    synthetic=True)
    if code not in _STATUS:
        raise QueueDenied("invalid_fixture")
    status, reason = _STATUS[code]
    kind = (case.evidence.kind if code == "manual_correction_required"
            and type(case.evidence) is Evidence and case.evidence.kind in (
                "correction_sale","correction_refund") else expected.kind)
    # The parent classifier proves a synthetic match only; no real evidence.
    proof = ("Есть совпадение в учебной фикстуре" if code == "synthetic_match_only"
             else "Не подтверждено")
    return (expected.order, _KIND[kind], amount, status, proof, reason)

def render_queue(cases, *, role, synthetic=False):
    """Static HTML fragment with no forms/buttons/links/routes or mutating state."""
    _guard(role, synthetic)
    if type(cases) is not tuple or len(cases) > 100:
        raise QueueDenied("invalid_fixture")
    # Fail entire view rather than guess identity/amount of any malformed row.
    projected = [_project(x) for x in cases]
    rows = []
    for row in projected:
        rows.append("<tr>" + "".join("<td>"+escape(v,quote=True)+"</td>" for v in row) + "</tr>")
    return ("<section aria-label=\"Учебная очередь сверки чеков\">"
            "<h2>Очередь фискальной сверки</h2>"
            "<p>Учебные данные. Только просмотр. Реальная фискализация не подтверждена.</p>"
            "<p>Выдача лицензии, изменение статуса, создание чека или возврат недоступны.</p>"
            "<table><caption>Результаты изолированной учебной сверки</caption>"
            "<thead><tr><th>Заказ</th><th>Операция</th><th>Сумма</th><th>Статус</th>"
            "<th>Подтверждение ОФД/ФНС</th><th>Причина / следующий шаг</th></tr></thead>"
            "<tbody>"+"".join(rows)+"</tbody></table></section>")
