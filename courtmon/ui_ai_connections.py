"""Source-only AI connection preview dialog. No client or network operations."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)
from . import mcp_client_catalog as C
from .ui_common import fit_to_screen, wrap_rows

def _info(text, name):
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label

class AIConnectionsDialog(QDialog):
    """Prepare a local snippet only; current shared MCP grant is not changed."""
    def __init__(self, launcher=None, *, launcher_verified=False, parent=None):
        super().__init__(parent)
        self._launcher = launcher
        self._launcher_verified = launcher_verified is True
        self._preview = None
        self._copy = C.onboarding_copy()
        self.setWindowTitle(self._copy["title"])
        self.setModal(True)
        outer = QVBoxLayout(self)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("aiConnectionsScroll")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.content = QWidget()
        self.content.setMinimumWidth(0)
        body = QVBoxLayout(self.content)
        self.intro = _info("Подготовьте настройку локального ИИ-клиента.", "aiConnectionsIntro")
        self.intro.setToolTip(self._copy["intro"]); self.intro.setAccessibleDescription(self._copy["intro"])
        body.addWidget(self.intro)

        self.client = QComboBox()
        self.client.setObjectName("aiConnectionClient")
        self.client.setAccessibleName("ИИ-клиент")
        self.client.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.client.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.client.setMinimumContentsLength(12)
        for row in C.catalogue():
            self.client.addItem(row["title"], row["key"])
        client_label = QLabel("ИИ-клиент")
        client_label.setBuddy(self.client)
        body.addWidget(client_label)
        body.addWidget(self.client)

        self.scope = QComboBox()
        self.scope.setObjectName("aiConnectionScope")
        self.scope.setAccessibleName("Объём чтения")
        self.scope.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.scope.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.scope.setMinimumContentsLength(12)
        self.scope.addItem("Реестр и сведения о делах", "metadata")
        self.scope.addItem("Полный разрешённый режим чтения", "documents")
        self.scope_label = QLabel("Объём чтения")
        self.scope_label.setBuddy(self.scope)
        body.addWidget(self.scope_label)
        body.addWidget(self.scope)
        self.scope_note = _info("", "aiConnectionFullRead")
        detail = self._copy["documents"] + "\n" + self._copy["limits"]
        self.scope_note.setToolTip(detail); self.scope_note.setAccessibleDescription(detail)
        body.addWidget(self.scope_note)

        self.mode = _info("", "aiConnectionMode")
        body.addWidget(self.mode)
        self.hint = _info("", "aiConnectionHint")
        body.addWidget(self.hint)
        self.shared = _info("Доступ общий для всех локальных клиентов.", "aiConnectionSharedNotice")
        self.shared.setToolTip(self._copy["shared_notice"]); self.shared.setAccessibleDescription(self._copy["shared_notice"])
        body.addWidget(self.shared)
        self.consent_notice = _info("ИИ может получить запрошенные данные.", "aiConnectionConsentNotice")
        self.consent_notice.setToolTip(self._copy["consent"]); self.consent_notice.setAccessibleDescription(self._copy["consent"])
        body.addWidget(self.consent_notice)
        self.consent = QCheckBox("Согласен подготовить фрагмент")
        self.consent.setObjectName("aiConnectionConsent")
        self.consent.setAccessibleDescription(self._copy["consent"])
        self.shared_ack = QCheckBox("Понимаю общий доступ")
        self.shared_ack.setObjectName("aiConnectionSharedAck")
        self.shared_ack.setAccessibleDescription(self._copy["shared_notice"])
        body.addWidget(self.consent)
        body.addWidget(self.shared_ack)

        self.output = QPlainTextEdit()
        self.output.setObjectName("aiConnectionPreview")
        self.output.setAccessibleName("Фрагмент настройки")
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Фрагмент появится после подтверждения.")
        self.output.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.output.setMinimumHeight(72)
        self.output.setMaximumHeight(150)
        body.addWidget(self.output)
        self.status = _info("", "aiConnectionStatus")
        body.addWidget(self.status)
        self.revoke = _info("Отзыв: запретите MCP в CourtMonitor.", "aiConnectionRevoke")
        self.revoke.setToolTip(self._copy["revoke"]); self.revoke.setAccessibleDescription(self._copy["revoke"])
        body.addWidget(self.revoke)
        body.addStretch(1)
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll, 1)

        # Footer deliberately outside scrolling content. Existing light theme
        # and common responsive window helpers supply style and geometry.
        footer = QHBoxLayout()
        self.prepare = QPushButton("Подготовить")
        self.prepare.setObjectName("aiConnectionPrepare")
        self.copy_preview = QPushButton("Копировать")
        self.copy_preview.setObjectName("aiConnectionCopy")
        self.close_btn = QPushButton("Закрыть")
        self.close_btn.setObjectName("aiConnectionClose")
        for button in (self.prepare, self.copy_preview, self.close_btn):
            button.setAutoDefault(False)
            footer.addWidget(button)
        outer.addLayout(footer)
        self.client.currentIndexChanged.connect(self._selection_changed)
        self.scope.currentIndexChanged.connect(self._selection_changed)
        self.consent.toggled.connect(self._consent_changed)
        self.shared_ack.toggled.connect(self._consent_changed)
        self.prepare.clicked.connect(self._prepare)
        self.copy_preview.clicked.connect(self._copy_preview)
        self.close_btn.clicked.connect(self.reject)
        self._selection_changed()
        wrap_rows(self, min_width=300)
        fit_to_screen(self, 620, 560)

    def _local(self):
        return C.BY_KEY[self.client.currentData()].transport == "local-stdio"

    def _selection_changed(self, *_):
        self._preview = None
        self.output.clear()
        self.consent.setChecked(False)
        self.shared_ack.setChecked(False)
        selected = C.BY_KEY[self.client.currentData()]
        local = self._local()
        self.intro.setText("Подготовьте настройку локального ИИ-клиента." if local else "Подключение ChatGPT")
        self.scope.setEnabled(local)
        self.consent.setEnabled(local)
        self.shared_ack.setEnabled(local)
        for part in (self.scope_label, self.scope, self.scope_note, self.shared,
                     self.consent_notice, self.consent, self.shared_ack, self.output, self.revoke):
            part.setVisible(local)
        if self.scope.currentData() == "documents":
            self.scope_note.setText("Все разрешённые дела и материалы, только чтение. Полное постраничное перечисление ещё не доступно.")
        else:
            self.scope_note.setText("Только сведения о делах. Секреты и произвольные файлы исключены.")
        self.mode.setText("Локальный STDIO; подключение вручную."
                          if local else self._copy["chatgpt"])
        self.hint.setText(selected.location_hint)
        self.hint.setToolTip(selected.docs)
        self.hint.setAccessibleDescription(selected.docs)
        self._consent_changed()

    def _ready(self):
        return (self._local() and self._launcher_verified and self.consent.isChecked()
                and self.shared_ack.isChecked())

    def _consent_changed(self, *_):
        # Changing approval always clears prepared text before another request.
        self._preview = None
        self.output.clear()
        self.copy_preview.setEnabled(False)
        self.prepare.setEnabled(self._ready())
        if not self._local():
            self.status.setText("Фрагмент локальной настройки недоступен.")
        elif not self._launcher_verified:
            self.status.setText("Штатный запускатель не подтверждён. Подготовка недоступна.")
        else:
            self.status.clear()

    def _prepare(self):
        if not self._ready():
            return
        try:
            self._preview = C.prepare_application_preview(
                self.client.currentData(), self._launcher, self.scope.currentData(),
                launcher_verified=self._launcher_verified,
                consent_to_preview=self.consent.isChecked(),
                acknowledge_shared_grant=self.shared_ack.isChecked(),
            )
        except (ValueError, PermissionError):
            self._preview = None
            self.output.clear()
            self.copy_preview.setEnabled(False)
            self.status.setText("Фрагмент не подготовлен. Проверьте штатный запускатель и выбранный режим.")
            return
        self.output.setPlainText(self._preview.text)
        self.status.setText("Фрагмент подготовлен. Настройки клиента и разрешения программы не изменены.")
        self.output.setToolTip(self._preview.notice)
        self.output.setAccessibleDescription(self._preview.notice)
        self.copy_preview.setEnabled(True)

    def _copy_preview(self):
        if self._preview is None or not self._ready():
            return
        QApplication.clipboard().setText(self._preview.text)
        self.status.setText("Фрагмент скопирован по вашему запросу. Разрешение программы не изменено.")
