"""Local CMDI page metadata preview, without file access or persistence.

The caller supplies one existing inventory key and explicitly enables this
preview. No PDF text, cache operations, OCR, network, or registry writes.
"""
import copy

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from . import cmdi_inventory as inventory


_PAGE_LABELS = {
    "text_layer": "Текстовый слой",
    "needs_ocr": "Требуется проверка / OCR",
    "extraction_error": "Ошибка извлечения",
}

_DOCUMENT_LABELS = {
    "hash_required": "Нужно подтвердить хеш документа",
    "pending": "Актуальных сведений об обработке пока нет",
    "empty_document": "Страницы не обнаружены",
    "text_layer": "Для всех страниц обнаружен текстовый слой",
    "needs_ocr": "Есть страницы, требующие проверки / OCR",
    "extraction_error": "Есть ошибки извлечения",
}


def _plain_label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setProperty("boundedInfo", True)
    return label


class CmdiInventoryPreview(QWidget):
    """Reusable page selector editing only a copied selected inventory record."""

    def __init__(self, files, key, parent=None, *, preview_enabled=False):
        super().__init__(parent)
        self.setObjectName("cmdiInventoryPreview")
        self.setWindowTitle("Материалы дела — предварительный просмотр")
        self._key = None
        self._draft = None
        self._selected = None
        self._original_label = ""
        self._changing = False

        self.notice = _plain_label(
            "Локальный предпросмотр. Изменения меток только в памяти; "
            "сохранение, загрузка документов, OCR и сеть не выполняются."
        )
        self.document_label = _plain_label()
        self.document_label.setObjectName("cmdiDocument")
        self.summary_label = _plain_label()
        self.summary_label.setObjectName("cmdiSummary")
        self.cache_label = _plain_label()
        self.cache_label.setObjectName("cmdiCacheStatus")

        self.page_list = QListWidget()
        self.page_list.setObjectName("cmdiPages")
        self.page_list.setAccessibleName("Страницы документа")
        self.page_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.page_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_list.setWordWrap(True)
        self.page_list.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.selected_label = _plain_label("Страница не выбрана")
        self.selected_label.setObjectName("cmdiPageStatus")
        self.label_edit = QLineEdit()
        self.label_edit.setObjectName("cmdiManualLabel")
        self.label_edit.setAccessibleName("Ручная метка страницы")
        self.label_edit.setMaxLength(200)
        self.label_edit.setPlaceholderText("Например: проверить или отмечено юристом")
        self.apply_button = QPushButton("Применить метку")
        self.apply_button.setObjectName("cmdiApplyLabel")
        self.cancel_button = QPushButton("Отменить правку")
        self.cancel_button.setObjectName("cmdiCancelLabel")
        self.feedback = _plain_label()
        self.feedback.setObjectName("cmdiFeedback")

        buttons = QHBoxLayout()
        buttons.addWidget(self.apply_button)
        buttons.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.notice)
        layout.addWidget(self.document_label)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.cache_label)
        layout.addWidget(self.page_list, 1)
        layout.addWidget(self.selected_label)
        layout.addWidget(_plain_label("Ручная метка страницы:"))
        layout.addWidget(self.label_edit)
        layout.addLayout(buttons)
        layout.addWidget(self.feedback)

        self.page_list.currentRowChanged.connect(self._select_row)
        self.label_edit.textChanged.connect(self._edit_changed)
        self.label_edit.returnPressed.connect(self.apply_button.click)
        self.apply_button.clicked.connect(self._apply_label)
        self.cancel_button.clicked.connect(self._cancel_edit)
        self._disable_controls()

        if preview_enabled is not True:
            self.summary_label.setText("Предпросмотр не включён.")
            return
        try:
            # Validate exact key and Windows alias ambiguity against the
            # original mapping. Copy only the selected record, never the rest.
            inventory.view_document_status(files, key)
            self._draft = {key: copy.deepcopy(dict(files[key]))}
            self._key = key
            self.document_label.setText(key)
            self._load_summary()
        except (inventory.InventoryLinkError, TypeError, ValueError, LookupError):
            self._draft = None
            self._key = None
            self.document_label.clear()
            self.summary_label.setText("Не удалось однозначно выбрать документ.")
            self._disable_controls()

    def _disable_controls(self):
        self.page_list.setEnabled(False)
        self.label_edit.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.cancel_button.setEnabled(False)

    def _view(self):
        return inventory.view_document_status(self._draft, self._key)

    @staticmethod
    def _page_text(page):
        suffix = " · есть метка" if "manual_label" in page else ""
        return f"Страница {page['page']} — {_PAGE_LABELS[page['state']]}{suffix}"

    def _load_summary(self):
        view = self._view()
        state = view["state"]
        counts = view.get("counts")
        summary = _DOCUMENT_LABELS[state]
        if counts is not None:
            summary += (
                f"\nСтраниц: {len(view['pages'])}; текст: {counts['text_layer']}; "
                f"проверка / OCR: {counts['needs_ocr']}; ошибки: {counts['extraction_error']}."
            )
        if view.get("historical_label_versions", 0):
            summary += f"\nИсторические версии с метками: {view['historical_label_versions']}."
        self.summary_label.setText(summary)
        if "cache_observed" in view:
            self.cache_label.setText(
                "Кэш наблюдался при последней обработке; текущая доступность не проверялась."
                if view["cache_observed"] else
                "При последней обработке сохранённый результат не подтверждён."
            )
        else:
            self.cache_label.clear()

        self._changing = True
        try:
            self.page_list.clear()
            for page in view["pages"]:
                item = QListWidgetItem(self._page_text(page))
                item.setData(Qt.ItemDataRole.UserRole, page["page"])
                self.page_list.addItem(item)
        finally:
            self._changing = False
        if view["pages"]:
            self.page_list.setEnabled(True)
            self.page_list.setCurrentRow(0)
        else:
            self._disable_controls()

    def _dirty(self):
        return self._selected is not None and self.label_edit.text() != self._original_label

    def _select_row(self, row):
        if self._changing or self._draft is None:
            return
        if self._dirty():
            # Switching pages cannot silently discard or transfer a pending edit.
            previous = self._selected - 1
            with QSignalBlocker(self.page_list):
                self.page_list.setCurrentRow(previous)
            self.feedback.setText("Сначала примените или отмените правку текущей метки.")
            return
        if row < 0:
            self._selected = None
            self._original_label = ""
            self.label_edit.clear()
            self.label_edit.setEnabled(False)
            self.selected_label.setText("Страница не выбрана")
            self._edit_changed()
            return
        page = self._view()["pages"][row]
        self._selected = page["page"]
        self._original_label = page.get("manual_label", "")
        self.selected_label.setText(f"Страница {self._selected}: {_PAGE_LABELS[page['state']]}")
        with QSignalBlocker(self.label_edit):
            self.label_edit.setText(self._original_label)
        self.label_edit.setEnabled(True)
        self.feedback.clear()
        self._edit_changed()

    def _edit_changed(self):
        dirty = self._dirty()
        self.apply_button.setEnabled(dirty and bool(self.label_edit.text().strip()))
        self.cancel_button.setEnabled(dirty)

    def _apply_label(self):
        if self._draft is None or self._selected is None or not self._dirty():
            return
        try:
            self._draft = inventory.set_page_label(
                self._draft, self._key, self._selected, self.label_edit.text()
            )
        except inventory.InventoryLinkError:
            self.feedback.setText("Метка не применена: проверьте содержание и выбранную страницу.")
            return
        row = self._selected - 1
        page = self._view()["pages"][row]
        self._original_label = page["manual_label"]
        self.page_list.item(row).setText(self._page_text(page))
        self.feedback.setText("Метка применена только в предпросмотре. Ничего не сохранено на диск.")
        self._edit_changed()

    def _cancel_edit(self):
        with QSignalBlocker(self.label_edit):
            self.label_edit.setText(self._original_label)
        self.feedback.setText("Правка метки отменена.")
        self._edit_changed()

    def draft_record(self):
        """Return a copy of the explicitly selected record; no writeback."""
        if self._draft is None:
            return None
        return copy.deepcopy(self._draft[self._key])
