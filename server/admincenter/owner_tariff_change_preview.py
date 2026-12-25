"""Dormant owner tariff-change preview; explicit synthetic data only.

No persistence, publication, notification, payment, account or route.
The result describes a proposed change, never an effective price authority.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .versioned_tariff import amount_text, _time, PERIOD_DAYS


@dataclass(frozen=True)
class OwnerTariffChangePreview:
    previous_amount: str
    proposed_amount: str
    period_days: int
    as_of_utc: str
    effective_utc: str
    effective_moscow: str

    @property
    def can_publish(self):
        return False

    @property
    def state(self):
        return "synthetic-preview-only"


def _utc_datetime(value):
    # Same canonical UTC seconds accepted by the synthetic version model.
    return datetime.strptime(_time(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def build_preview(*, current_minor, proposed_minor, as_of_utc, effective_utc):
    """Render a hypothetical future price without selecting/publishing a version."""
    previous = amount_text(current_minor)  # missing catalog is an error, not a legacy fallback
    proposed = amount_text(proposed_minor)
    if current_minor == proposed_minor:
        raise ValueError("Proposed tariff is unchanged")
    now = _utc_datetime(as_of_utc)
    effective = _utc_datetime(effective_utc)
    if effective <= now:
        raise ValueError("Proposed effective time must be in the future")
    try:
        moscow = effective.astimezone(ZoneInfo("Europe/Moscow"))
    except ZoneInfoNotFoundError:
        raise ValueError("Moscow timezone data unavailable") from None
    return OwnerTariffChangePreview(
        previous, proposed, PERIOD_DAYS,
        now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        effective.isoformat(timespec="seconds").replace("+00:00", "Z"),
        moscow.isoformat(timespec="seconds"),
    )


def render_preview(preview):
    """Semantic read-only fragment for a private synthetic UX example."""
    if type(preview) is not OwnerTariffChangePreview:
        raise ValueError("Expected owner tariff preview")
    old, new, as_of, utc, moscow = map(escape, (
        preview.previous_amount, preview.proposed_amount, preview.as_of_utc,
        preview.effective_utc, preview.effective_moscow,
    ))
    days = escape(str(preview.period_days))
    return (
        '<section class="tariff-change-preview" aria-labelledby="tariff-preview-title"'
        ' data-state="synthetic-preview-only">'
        '<h2 id="tariff-preview-title">Предпросмотр изменения тарифа</h2>'
        '<p><strong>Только учебный пример. Публикация недоступна.</strong></p>'
        '<dl><dt>Прежняя цена (пример)</dt><dd>' + old + ' ₽ / ' + days + ' дней</dd>'
        '<dt>Предлагаемая цена (пример)</dt><dd>' + new + ' ₽ / ' + days + ' дней</dd>'
        '<dt>Момент проверки (UTC)</dt><dd>' + as_of + '</dd>'
        '<dt>Предлагаемое вступление в силу (UTC)</dt><dd>' + utc + '</dd>'
        '<dt>То же время (Москва)</dt><dd>' + moscow + ' (Europe/Moscow)</dd></dl>'
        '<h3>Что изменится при будущем утверждённом запуске</h3><ul>'
        '<li>Уже оплаченные периоды: срок и сумма не пересчитываются.</li>'
        '<li>Действующие согласованные заказы: прежняя цена сохраняется в пределах утверждённого срока действия.</li>'
        '<li>Устаревшее несогласованное предложение: требуется новое предложение и явное согласие.</li>'
        '<li>Новый заказ после даты: новая цена только после доказанного уведомления и подтверждения покупателем.</li>'
        '</ul><p>Число затронутых покупателей/заказов неизвестно и не рассчитывается: '
        'реальные данные не подключены.</p>'
        '<h3>До публикации необходимы</h3><ul>'
        '<li>Подтверждённая владельцем новая цена и дата.</li>'
        '<li>Утверждённые условия и срок предварительного уведомления, доказательство его выполнения.</li>'
        '<li>Проверенная единая ценовая модель сайта и кабинета, неизменяемый заказ и явное согласие.</li>'
        '</ul><p>Предпросмотр не отправляет уведомлений, не создаёт заказ или чек и ничего не списывает.</p></section>'
    )
