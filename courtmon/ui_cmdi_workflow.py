"""Explicit synthetic-test CMDI workflow panel; no live inventory integration."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from . import cmdi_workflow as workflow
from .ui_cmdi_inventory import CmdiInventoryPreview


def _plain(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("boundedInfo", True)
    return label


class CmdiWorkflowPreview(QWidget):
    """One explicit local processing action followed by a metadata preview.

    Synchronous only for the isolated fixture. A production integration needs
    explicit user-approved local profile, cancellable non-blocking operation,
    stable file readiness and retention policy, and a separate save decision.
    """

    def __init__(self, files, key, *, case_root, profile_root, cache_dir,
                 workflow_enabled=False, parent=None):
        super().__init__(parent)
        self.setObjectName("cmdiWorkflowPreview")
        self.setWindowTitle("Материалы дела — локальный тест")
        self._selected = None
        self._key = None
        self._case_root = None
        self._profile_root = None
        self._cache_dir = None
        self.preview = None

        self.notice = _plain(
            "Локальный тест: только выбранный PDF и защищённый кэш. "
            "Опись на диске не меняется. OCR и сеть не запускаются."
        )
        self.document_label = _plain("")
        self.status = _plain("Обработка не включена.")
        self.status.setObjectName("cmdiWorkflowStatus")
        self.process_button = QPushButton("Обработать выбранный PDF")
        self.process_button.setObjectName("cmdiProcessSelected")
        self.process_button.setEnabled(False)
        self.process_button.clicked.connect(self._process)
        layout = QVBoxLayout(self)
        layout.addWidget(self.notice)
        layout.addWidget(self.document_label)
        layout.addWidget(self.status)
        layout.addWidget(self.process_button)
        self._preview_layout = QVBoxLayout()
        layout.addLayout(self._preview_layout, 1)

        if workflow_enabled is not True:
            return
        try:
            self._selected = workflow.select_pdf_record(files, key)
            self._key = key
            self._case_root = case_root
            self._profile_root = profile_root
            self._cache_dir = cache_dir
            self.document_label.setText(key)
            self.status.setText("Выбранный PDF ещё не открыт. Нажмите кнопку для локальной обработки.")
            self.process_button.setEnabled(True)
        except workflow.PreviewWorkflowError as exc:
            self.status.setText(str(exc))

    def _process(self):
        if self._selected is None or self.preview is not None or not self.process_button.isEnabled():
            return
        self.process_button.setEnabled(False)
        self.status.setText("Локальная обработка выбранного файла.")
        try:
            processed = workflow.prepare_pdf_preview(
                self._selected, self._key, case_root=self._case_root,
                profile_root=self._profile_root, cache_dir=self._cache_dir, enabled=True)
        except workflow.PreviewWorkflowError as exc:
            self.status.setText(str(exc))
            self.process_button.setEnabled(True)
            return
        self.preview = CmdiInventoryPreview(processed, self._key, self, preview_enabled=True)
        self._preview_layout.addWidget(self.preview)
        self.status.setText("Постраничный результат готов для предпросмотра меток. Опись не сохранена.")
        # One explicit selection/action per panel. Do not silently discard
        # manual edits by processing again; reopen for a new selection.
        self.process_button.setEnabled(False)

    def draft_record(self):
        if self.preview is None:
            return None
        return self.preview.draft_record()
