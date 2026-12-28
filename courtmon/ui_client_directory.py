"""Standalone native Qt client-card prototype; not imported by main or migrations."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QVBoxLayout, QWidget,
)
from .client_directory import FIELDS

LABELS = {
    "last_name": "Фамилия", "first_name": "Имя", "middle_name": "Отчество",
    "birth_date": "Дата рождения", "birth_place": "Место рождения",
    "passport_series": "Серия", "passport_number": "Номер",
    "passport_issuer": "Кем выдан", "passport_issue_date": "Дата выдачи",
    "subdivision_code": "Код подразделения", "registered_address": "Адрес регистрации",
    "actual_address": "Фактический адрес", "telephone": "Телефон", "email": "Эл. почта",
}
PASSPORT = frozenset(("passport_series", "passport_number", "passport_issuer",
                      "passport_issue_date", "subdivision_code"))
_SECTIONS = (
    ("Личные данные", ("last_name", "first_name", "middle_name", "birth_date", "birth_place")),
    ("Паспорт", tuple(key for key in FIELDS if key in PASSPORT)),
    ("Адреса", ("registered_address", "actual_address")),
    ("Контакты", ("telephone", "email")),
)
_STYLE = """
QWidget { background: #FFFFFF; color: #243442; }
QLineEdit, QListWidget, QPlainTextEdit {
  background: #F7F9FB; border: 1px solid #68747F; padding: 5px;
  border-radius: 5px; selection-background-color: #38556E; selection-color: white;
}
QPushButton { border: 1px solid #68747F; border-radius: 5px; padding: 7px 10px; }
QPushButton:hover { background: #E6EEF3; }
QPushButton:focus, QLineEdit:focus, QListWidget:focus, QCheckBox:focus {
  border: 1px solid #38556E;
}
QPushButton[primary="true"] { background: #38556E; color: white; }
QPushButton:disabled { color: #7A8994; background: #F4F6F7; }
QLabel[heading="true"] { font-weight: bold; color: #243442; }
QLabel[hint="true"] { color: #60737F; }
QListWidget::item { padding: 8px; }
QListWidget::item:selected { background: #E1EBF0; color: #243442; }
"""


def _label(text="", *, heading=False, hint=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if heading:
        label.setProperty("heading", True)
    if hint:
        label.setProperty("hint", True)
    return label


def _button(text, primary=False):
    button = QPushButton(text)
    if primary:
        button.setProperty("primary", True)
    return button


class DraftPreview(QDialog):
    """Read-only local preview only; no document action, destination or network."""
    def __init__(self, service, cid, revision, case_id, parent=None):
        super().__init__(parent)
        self.service, self.cid, self.revision, self.case_id = service, cid, revision, case_id
        self.setWindowTitle("Выбор реквизитов для локального черновика")
        self.setMinimumWidth(550)
        self.setStyleSheet(_STYLE)
        layout = QVBoxLayout(self)
        layout.addWidget(_label("Выберите только нужные реквизиты", heading=True))
        layout.addWidget(_label("Это локальный предпросмотр. ГАС и Мосгорсуд не подключены.", hint=True))
        split = QSplitter()
        choices = QWidget()
        choice_layout = QVBoxLayout(choices)
        self.checks = {}
        for key in FIELDS:
            checkbox = QCheckBox(LABELS[key])
            checkbox.toggled.connect(self.refresh)
            choice_layout.addWidget(checkbox)
            self.checks[key] = checkbox
        choice_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(choices)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setAccessibleName("Предпросмотр выбранных реквизитов")
        split.addWidget(scroll)
        split.addWidget(self.output)
        split.setSizes([250, 380])
        layout.addWidget(split, 1)
        close = _button("Закрыть")
        close.clicked.connect(self.reject)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 690, 590)
        self.refresh()

    def refresh(self):
        selected = tuple(k for k, check in self.checks.items() if check.isChecked())
        try:
            values = self.service.preview(self.cid, self.revision, self.case_id, selected)
            result = "\n".join(f"{LABELS[key]}: {value or '[не указано]'}" for key, value in values)
            self.output.setPlainText(result)
        except Exception:
            self.output.clear()
            for check in self.checks.values():
                check.setEnabled(False)
            self.output.setPlainText("Предпросмотр недоступен. Откройте его заново.")
            try:
                self.service.check_access()
            except Exception:
                host = self.parentWidget()
                if host is not None and callable(getattr(host, "lock", None)):
                    host.lock()
                self.reject()

    def done(self, result):
        self.output.clear()
        super().done(result)


class ClientDirectoryWidget(QWidget):
    """Future mountable local widget. The host must enforce admission/revocation."""
    def __init__(self, service, case_id=None, parent=None):
        super().__init__(parent)
        self.service, self.case_id = service, case_id
        self._general_search = case_id is None
        self._selected = None
        self._revision = None
        self._editing = False
        self._reveal = False
        self._archived = False
        self._linked = False
        self._preview = None
        self.setStyleSheet(_STYLE)
        self.setMinimumSize(650, 440)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        top = _label("Клиенты", heading=True)
        outer.addWidget(top)
        try:
            info = ("Контекст: " + service.label(case_id) if case_id is not None
                    else "Локальный справочник")
        except Exception:
            info = "Контекст дела недоступен"
        self.context = _label(info, hint=True)
        self.context.setMaximumHeight(self.context.fontMetrics().lineSpacing() * 2 + 8)
        outer.addWidget(self.context)
        split = QSplitter()
        outer.addWidget(split, 1)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Поиск по имени")
        self.search_box.setAccessibleName("Поиск клиентов по имени")
        self.search_box.setMaxLength(160)
        # Search is explicit, rather than decrypting the whole list on each keystroke.
        search_button = _button("Найти")
        search_button.clicked.connect(self.search_all)
        self.search_box.returnPressed.connect(self.search_all)
        row = QHBoxLayout()
        row.addWidget(self.search_box, 1)
        row.addWidget(search_button)
        left_layout.addLayout(row)
        self.new_button = _button("+ Новый клиент", True)
        left_layout.addWidget(self.new_button)
        self.list = QListWidget()
        self.list.setAccessibleName("Список клиентов")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_layout.addWidget(self.list, 1)
        split.addWidget(left)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        head = QHBoxLayout()
        self.title = _label("Выберите клиента", heading=True)
        self.title.setMaximumHeight(self.title.fontMetrics().lineSpacing() * 2 + 8)
        head.addWidget(self.title, 1)
        self.reveal_button = _button("Показать паспорт")
        self.edit_button = _button("Редактировать")
        head.addWidget(self.reveal_button)
        head.addWidget(self.edit_button)
        right_layout.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAccessibleName("Реквизиты клиента")
        body = QWidget()
        body_layout = QVBoxLayout(body)
        self.fields = {}
        for section, keys in _SECTIONS:
            body_layout.addWidget(_label(section, heading=True))
            section_body = QWidget()
            form = QFormLayout(section_body)
            form.setContentsMargins(0, 0, 0, 0)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            for key in keys:
                editor = QLineEdit()
                editor.setReadOnly(True)
                editor.setMaxLength(4096)
                editor.setAccessibleName(LABELS[key])
                if key in ("birth_date", "passport_issue_date"):
                    editor.setPlaceholderText("ГГГГ-ММ-ДД")
                form.addRow(LABELS[key], editor)
                self.fields[key] = editor
            if section == "Паспорт":
                self.passport_body = section_body
                self.passport_summary = _label("Сведения скрыты", hint=True)
                body_layout.addWidget(self.passport_summary)
            body_layout.addWidget(section_body)
        body_layout.addWidget(_label("Связанные дела", heading=True))
        self.links_label = _label("", hint=True)
        body_layout.addWidget(self.links_label)
        body_layout.addStretch()
        scroll.setWidget(body)
        right_layout.addWidget(scroll, 1)
        self.scroll = scroll
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([255, 650])
        self.save_button = _button("Сохранить", True)
        self.cancel_button = _button("Отмена")
        self.link_button = _button("Привязать к делу", True)
        self.unlink_button = _button("Отвязать от дела")
        self.preview_button = _button("Выбрать реквизиты для черновика")
        actions = QHBoxLayout()
        actions.addWidget(self.link_button)
        actions.addWidget(self.unlink_button)
        actions.addStretch()
        actions.addWidget(self.preview_button)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.save_button)
        right_layout.addLayout(actions)
        self.status = _label("", hint=True)
        outer.addWidget(self.status)
        self.list.itemSelectionChanged.connect(self._selection)
        self.new_button.clicked.connect(self.new_client)
        self.edit_button.clicked.connect(self.edit_client)
        self.cancel_button.clicked.connect(self.cancel_edit)
        self.save_button.clicked.connect(self.save_client)
        self.reveal_button.clicked.connect(self.toggle_reveal)
        self.link_button.clicked.connect(self.link_client)
        self.unlink_button.clicked.connect(self.unlink_client)
        self.preview_button.clicked.connect(self.open_preview)
        self.refresh_list()

    def _mode(self):
        active = self._selected is not None
        self.list.setEnabled(not self._editing)
        self.search_box.setEnabled(not self._editing)
        self.new_button.setEnabled(not self._editing)
        self.edit_button.setVisible(not self._editing)
        self.edit_button.setEnabled(active and not self._archived)
        self.reveal_button.setVisible(not self._editing)
        self.reveal_button.setEnabled(active)
        self.save_button.setVisible(self._editing)
        self.cancel_button.setVisible(self._editing)
        self.link_button.setVisible(not self._editing and self.case_id is not None and not self._linked)
        self.unlink_button.setVisible(not self._editing and self.case_id is not None and self._linked)
        self.link_button.setEnabled(active and not self._archived)
        self.unlink_button.setEnabled(active)
        self.preview_button.setVisible(not self._editing and self.case_id is not None)
        self.preview_button.setEnabled(active and self._linked and not self._archived)
        self.passport_body.setVisible(self._editing or self._reveal)
        self.passport_summary.setVisible(not (self._editing or self._reveal))
        for editor in self.fields.values():
            editor.setReadOnly(not self._editing)

    def _clear(self):
        self._selected = self._revision = None
        self._editing = self._reveal = self._archived = self._linked = False
        self.title.setText("Выберите клиента")
        self.reveal_button.setText("Показать паспорт")
        for editor in self.fields.values():
            editor.clear()
        self.links_label.clear()
        self._mode()

    def invalidate(self):
        """Host signal on record/link/context change. Clear without opening data.

        If the case context changes, the host must construct a new widget for
        that case. No polling, automatic refresh or retained preview.
        """
        if self._preview is not None:
            self._preview.reject()
            self._preview = None
        self._clear()
        self.list.clear()
        self.search_box.clear()
        self._general_search = self.case_id is None
        self.context.setText("Данные изменились. Обновите список.")
        self.status.clear()

    def lock(self):
        """Host calls on admission revocation; no retained visible record."""
        self.invalidate()
        self.context.setText("Доступ закрыт")
        self.setEnabled(False)

    def search_all(self, *_):
        """Search across the directory only after an explicit user action."""
        self._general_search = True
        self.refresh_list()

    def refresh_list(self, *_, include_selected=False):
        if self._editing or not self._ensure_access():
            return
        wanted = self._selected
        self._reveal = False
        self.reveal_button.setText("Показать паспорт")
        try:
            if self._general_search:
                records, limited = self.service.search(self.search_box.text())
            else:
                records, limited = self.service.linked_search(self.case_id, self.search_box.text())
            if include_selected and wanted and not any(row[0] == wanted for row in records):
                records.append(self.service.reference(wanted))
            info = ("Контекст: " + self.service.label(self.case_id) if self.case_id is not None
                    else "Локальный справочник")
        except Exception:
            self.invalidate()
            self.context.setText("Контекст дела недоступен")
            self.status.setText("Справочник недоступен.")
            return
        self.context.setText(info)
        self.list.blockSignals(True)
        self.list.clear()
        target = None
        for cid, name, _rev, archived in records:
            text = name + "  ·  " + cid[:8]
            if archived:
                text += "  [архив]"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, cid)
            self.list.addItem(item)
            if cid == wanted:
                target = item
        if target is not None:
            self.list.setCurrentItem(target)
        self.list.blockSignals(False)
        self.status.setText("Часть записей недоступна или поиск ограничен 1000 записями." if limited else "")
        if target is not None:
            self._load(wanted)
        else:
            self._clear()

    def _selection(self):
        if self._editing:
            return
        item = self.list.currentItem()
        self._reveal = False
        self.reveal_button.setText("Показать паспорт")
        if item is None:
            self._clear()
        else:
            self._load(item.data(Qt.ItemDataRole.UserRole))

    def _load(self, cid, editing=False):
        try:
            revision, archived, f = self.service.read(cid)
            links = self.service.links(cid)
            labels = [self.service.label(case_id) for case_id in links]
        except Exception:
            self.invalidate()
            self.status.setText("Карточка недоступна.")
            return
        self._selected, self._revision, self._archived = cid, revision, archived
        self._editing, self._linked = editing, self.case_id in links
        name = " ".join(f[k] for k in ("last_name", "first_name", "middle_name") if f[k])
        self.title.setText(name + (" [архив]" if archived else ""))
        for key, value in f.items():
            shown = value if key not in PASSPORT or self._reveal or editing else ("••••" if value else "")
            self.fields[key].setText(shown)
        self.links_label.setText("\n".join(labels) if labels else "Нет связанных дел")
        self._mode()

    def _ensure_access(self):
        try:
            self.service.check_access()
        except Exception:
            self.lock()
            return False
        return True

    def new_client(self):
        if not self._ensure_access():
            return
        self._clear()
        self._editing = True
        self.title.setText("Новый клиент")
        self._mode()
        self.fields["last_name"].setFocus()

    def edit_client(self):
        if not self._ensure_access():
            return
        if self._selected is not None and not self._archived:
            self._load(self._selected, editing=True)

    def cancel_edit(self):
        selected = self._selected
        self._clear()
        if selected is not None:
            self._load(selected)

    def save_client(self):
        if not self._ensure_access():
            return
        try:
            cid = self.service.save(self._selected, self._revision,
                                    {key: editor.text() for key, editor in self.fields.items()})
        except Exception:
            if self._ensure_access():
                self.status.setText("Не удалось сохранить. Проверьте поля и доступ.")
            return
        self._clear()
        self._selected = cid
        self.search_box.clear()
        self.refresh_list(include_selected=True)
        warning = self.status.text()
        self.status.setText("Карточка сохранена." + (" " + warning if warning else ""))

    def toggle_reveal(self):
        if not self._ensure_access():
            return
        if self._selected is not None and not self._editing:
            self._reveal = not self._reveal
            self.reveal_button.setText("Скрыть паспорт" if self._reveal else "Показать паспорт")
            self._load(self._selected)

    def link_client(self):
        if not self._ensure_access():
            return
        if self.case_id is None or self._selected is None or self._editing:
            return
        try:
            self.service.link(self.case_id, self._selected)
            self._load(self._selected)
            self.status.setText("Клиент связан с делом.")
        except Exception:
            if self._ensure_access():
                self.status.setText("Не удалось связать клиента с делом.")

    def unlink_client(self):
        if not self._ensure_access():
            return
        if self.case_id is None or self._selected is None or self._editing:
            return
        try:
            self.service.unlink(self.case_id, self._selected)
            self._load(self._selected)
            self.status.setText("Связь снята; карточка клиента сохранена.")
        except Exception:
            if self._ensure_access():
                self.status.setText("Не удалось снять связь.")

    def open_preview(self):
        if not self._ensure_access():
            return
        if not self._linked or self._selected is None or self._editing:
            return
        if self._preview is not None:
            self._preview.reject()
        self._preview = DraftPreview(self.service, self._selected, self._revision, self.case_id, self)
        if self._ensure_access():
            self._preview.open()
