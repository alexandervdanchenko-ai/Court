"""Local native calendar view. Integration must supply an owner-scoped store.

Visual reference: CourtMonitor B+C slate calendar. Dense flat
grid, light canvas, semantic colors plus textual type/status. No separate app,
timer, network request, main-window integration, or system-calendar writes.
"""
from . import ui_calendar_visual as V
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

from PySide6.QtCore import QDate, QTime, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog,
    QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem,
    QTimeEdit, QVBoxLayout, QWidget, QHeaderView,
)

from . import theme
from .ui_calendar_schedule import CalendarSchedule, simultaneous, place
from .internal_calendar import CalendarConflict, PersonalDraft, project_calendar, PROCEDURAL_LABELS

UTC = timezone.utc
DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
MONTHS = ("январь","февраль","март","апрель","май","июнь","июль",
          "август","сентябрь","октябрь","ноябрь","декабрь")
NAMES = {"hearing":"Заседание","deadline":"Срок","meeting":"Встреча",
         "task":"Задача","note":"Заметка"}
COLORS = V.TYPES
STATUSES = {"open":"Открыто", "completed":"Выполнено", "cancelled":"Отменено",
            "unconfirmed":"Требуется проверка"}
PERSONAL_KINDS = ("meeting","task","note")
# Date editor is explicitly bounded; it is a UI convenience, not DB retention.
MIN_DAY, MAX_DAY = date(1900,1,1), date(9998,12,31)
ROLE = Qt.ItemDataRole.UserRole


def _qday(d):
    return QDate(d.year,d.month,d.day)


def _day(q):
    return date(q.year(),q.month(),q.day())


def _clock(q):
    return time(q.hour(),q.minute())


def _date_edit(d):
    w = QDateEdit(_qday(d))
    w.setDateRange(_qday(MIN_DAY),_qday(MAX_DAY))
    w.setCalendarPopup(True)
    w.setDisplayFormat("dd.MM.yyyy")
    w.setMaximumWidth(160)
    return w


def _time_edit(t):
    w = QTimeEdit(QTime(t.hour,t.minute))
    w.setDisplayFormat("HH:mm")
    # Styled spin boxes need room for the text, inner padding and arrows.
    # A short sizeHint alone clips the last digit at high display scaling.
    width = max(110, w.fontMetrics().horizontalAdvance("88:88") + 52)
    w.setMinimumWidth(width)
    w.setMaximumWidth(width)
    return w


def _valid_instants(wall,zone):
    # A missing civil hour has no valid instant; a repeated DST hour has two.
    values = {}
    for fold in (0,1):
        instant=wall.replace(tzinfo=zone,fold=fold)
        utc=instant.astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None)==wall:
            values[utc]=instant
    return tuple(values.values())


def _wall(d,t,zone,original=None):
    value=datetime.combine(d,t)
    if original is not None:
        local=original.astimezone(zone)
        if local.replace(tzinfo=None,second=0,microsecond=0)==value:
            return local  # preserve an existing resolved fold on a text edit
    valid=_valid_instants(value,zone)
    if not valid:
        raise ValueError("Такого местного времени нет из-за перевода часов.")
    if len(valid)>1:
        raise ValueError("Время неоднозначно из-за перевода часов. Выберите другой час.")
    return valid[0]


def _approved_color(key, legacy):
    return theme.color(key, legacy) if theme.current() == "courtmonitor_light" else legacy


def _color(item):
    return QColor(V.SUB if item.status=="cancelled" or item.time_unknown else V.TYPES.get(item.kind,V.SUB))


def _event_name(item):
    if item.kind == "hearing" and item.source == "court":
        return PROCEDURAL_LABELS.get(item.procedural_type, PROCEDURAL_LABELS["unknown"])
    return NAMES.get(item.kind, item.kind)


def _event_title(item, label):
    # Local projection already includes the type in its plain summary. Avoid
    # showing it twice; never infer a procedural type from a legacy title.
    if item.kind != "hearing" or item.source != "court":
        return item.title
    title = item.title.removeprefix("Суд: ").removeprefix("Ближайшее по карточке: ")
    return title.removeprefix(label + ": ")


def _label(item):
    status="" if item.status=="open" else " ["+STATUSES.get(item.status,item.status)+"]"
    if item.time_unknown:
        when="Время не указано"
    elif item.start:
        when=item.start.strftime("%H:%M")
        if item.end and item.source == "personal":
            when+=" - "+item.end.strftime("%H:%M")
    elif item.first is None:
        when="Без даты"
    elif item.id.endswith(":due") or item.kind=="deadline":
        when="Срок"
    else:
        when="Весь день"
    name = _event_name(item)
    return f"{name} · {when} · {_event_title(item, name)}{status}"


def _count_label(n):
    ending=("событие" if n%10==1 and n%100!=11 else
            "события" if 2<=n%10<=4 and not 12<=n%100<=14 else "событий")
    return f"{n} {ending}"


def _month_label(item):
    name = _event_name(item)
    when="без часа " if item.time_unknown else item.start.strftime("%H:%M ") if item.start else ""
    return when+name+": "+_event_title(item, name)


def _personal_id(item):
    # A distinct due marker is a projection alias, not a second DB record.
    if item is None or item.source!="personal" or not item.id.startswith("personal:"):
        return None
    return item.id[len("personal:"):].removesuffix(":due")


def _add_month(d,delta):
    y,m=divmod(d.year*12+d.month-1+delta,12)
    return date(y,m+1,1)


class PersonalEventDialog(QDialog):
    """Edit a personal event only. Case linkage is passed in, never guessed."""
    def __init__(self,parent,anchor,view_timezone,*,record=None,hour=None,case_ref=None):
        super().__init__(parent)
        self.setWindowTitle("Личная запись календаря")
        self.setModal(True)
        self.record=record
        d=record.draft if record else None
        self.original=d
        self.case_ref=d.case_ref if d else case_ref
        self.tzid=(d.tzid if d and d.tzid else view_timezone)
        self.zone=ZoneInfo(self.tzid)
        self.result_draft=None
        outer=QVBoxLayout(self)
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        self._form_scroll=scroll
        pane=QWidget()
        form=QFormLayout(pane)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        scroll.setWidget(pane); outer.addWidget(scroll,1)
        self.kind=QComboBox()
        for kind in PERSONAL_KINDS:
            self.kind.addItem(NAMES[kind],kind)
        self.kind.setCurrentIndex(self.kind.findData(d.kind if d else "task"))
        form.addRow("Вид",self.kind)
        self.title_edit=QLineEdit(d.title if d else "")
        self.title_edit.setMaxLength(500)
        form.addRow("Название",self.title_edit)
        self.mode=QComboBox()
        for title,mode in (("Без даты","none"),("Весь день","day"),("По часам","time")):
            self.mode.addItem(title,mode)
        mode="time" if (d and d.start) or (not d and hour is not None) else "day" if (d and d.day) or not d else "none"
        self.mode.setCurrentIndex(self.mode.findData(mode))
        form.addRow("Расписание",self.mode)
        start=d.start.astimezone(self.zone) if d and d.start else None
        end=d.end.astimezone(self.zone) if d and d.end else None
        begin_day=d.day if d and d.day else start.date() if start else anchor
        end_day=(d.day_end or d.day) if d and d.day else end.date() if end else begin_day
        begin_time=start.time() if start else time(hour if hour is not None else 9)
        finish=(datetime.combine(begin_day,begin_time)+timedelta(hours=1))
        if not d and mode=="time":
            end_day=finish.date()
        finish_time=end.time() if end else finish.time()
        self.start_day=_date_edit(begin_day)
        self.end_day=_date_edit(end_day)
        self.start_time=_time_edit(begin_time)
        self.end_time=_time_edit(finish_time)
        form.addRow("Начало",self.start_day)
        form.addRow("Время начала",self.start_time)
        form.addRow("Окончание",self.end_day)
        form.addRow("Время окончания",self.end_time)
        self.due_check=QCheckBox("У задачи есть дата исполнения")
        self.due_check.setChecked(bool(d and d.due))
        self.due_day=_date_edit(d.due if d and d.due else anchor)
        form.addRow(self.due_check)
        form.addRow("Исполнить до",self.due_day)
        self.status=QComboBox()
        for key in ("open","completed","cancelled"):
            self.status.addItem(STATUSES[key],key)
        self.status.setCurrentIndex(self.status.findData(d.status if d else "open"))
        form.addRow("Статус",self.status)
        self.category=QLineEdit(d.category if d else "")
        self.category.setMaxLength(100)
        form.addRow("Категория",self.category)
        self.location=QLineEdit(d.location if d else "")
        self.location.setMaxLength(1000)
        form.addRow("Место",self.location)
        self.reminders=QLineEdit(", ".join(map(str,d.reminders)) if d else "")
        self.reminders.setMaxLength(80)
        form.addRow("Напоминания (минуты)",self.reminders)
        hint=QLabel("Через запятую. Параметр сохраняется локально; доставка пока не подключена.")
        hint.setWordWrap(True); form.addRow(hint)
        self.notes=QPlainTextEdit(d.notes if d else "")
        self.notes.setMinimumHeight(78)
        form.addRow("Заметка",self.notes)
        if self.case_ref:
            l=QLabel("Связано с локальной карточкой дела")
            l.setTextFormat(Qt.TextFormat.PlainText); form.addRow(l)
        tz=QLabel("Часовой пояс: "+self.tzid); tz.setWordWrap(True)
        form.addRow(tz)
        self.error=QLabel("")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setStyleSheet("color:"+_approved_color("dangerText","#A02C35"))
        self.error.setWordWrap(True)
        outer.addWidget(self.error)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.kind.currentIndexChanged.connect(self._controls)
        self.mode.currentIndexChanged.connect(self._controls)
        self.due_check.toggled.connect(self._controls)
        self._controls()
        screen=parent.screen().availableGeometry() if parent and parent.screen() else None
        self.resize(min(510,screen.width()-30) if screen else 510,
                    min(620,screen.height()-50) if screen else 620)

    def _controls(self,*_):
        task=self.kind.currentData()=="task"
        mode=self.mode.currentData()
        self.start_day.setEnabled(mode!="none"); self.end_day.setEnabled(mode!="none")
        self.start_time.setEnabled(mode=="time"); self.end_time.setEnabled(mode=="time")
        self.due_check.setEnabled(task); self.due_day.setEnabled(task and self.due_check.isChecked())
        self.status.model().item(self.status.findData("completed")).setEnabled(task)
        if not task and self.status.currentData()=="completed":
            self.status.setCurrentIndex(self.status.findData("open"))

    def draft_value(self):
        mode=self.mode.currentData(); kind=self.kind.currentData()
        kw={}
        if mode=="day":
            kw.update(day=_day(self.start_day.date()),day_end=_day(self.end_day.date()))
        elif mode=="time":
            old=self.original
            kw.update(start=_wall(_day(self.start_day.date()),_clock(self.start_time.time()),self.zone,old.start if old else None),
                      end=_wall(_day(self.end_day.date()),_clock(self.end_time.time()),self.zone,old.end if old else None),
                      tzid=self.tzid)
        text=self.reminders.text().strip()
        try:
            alarms=tuple(int(x.strip()) for x in text.split(",")) if text else ()
        except ValueError as ex:
            raise ValueError("Напоминания задаются целыми минутами через запятую.") from ex
        draft=PersonalDraft(kind,self.title_edit.text().strip(),notes=self.notes.toPlainText(),
              due=_day(self.due_day.date()) if kind=="task" and self.due_check.isChecked() else None,
              case_ref=self.case_ref,status=self.status.currentData(),category=self.category.text(),
              location=self.location.text(),reminders=alarms,**kw)
        return draft.checked()

    def accept(self):
        try:
            self.result_draft=self.draft_value()
        except (ValueError,TypeError) as ex:
            # Validation wording from the model is safe; no document content.
            messages={
                "Invalid calendar text":"Проверьте название и допустимую длину полей.",
                "Invalid or absent event interval":"Для встречи укажите дату или время.",
                "Invalid civil date interval":"Окончание не может быть раньше начала.",
                "End must follow start":"Окончание должно быть позже начала.",
                "Invalid reminder offsets":"До 8 напоминаний, каждое от 0 до 43 200 минут.",
                "Undated record cannot have reminders":"Для напоминания назначьте дату.",
            }
            if str(ex) == "Invalid calendar text" and not self.title_edit.text().strip():
                self.error.setText("Введите название записи.")
                self.title_edit.setFocus(Qt.FocusReason.OtherFocusReason)
                self.title_edit.selectAll()
                self._form_scroll.ensureWidgetVisible(self.title_edit)
                return
            self.error.setText(messages.get(str(ex),str(ex)))
            return
        super().accept()


class _CalendarGrid(QTableWidget):
    sizeChanged=Signal()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.sizeChanged.emit()


def _presentation(item):
    kind = _event_name(item)
    label = kind if item.source == "court" else "Личное · " + kind
    return label, _event_title(item, kind), STATUSES.get(item.status, item.status)


class InternalCalendarView(QWidget):
    """Native month/week/day view with explicit local update entry points.

    A scheduler may pass a fresh local judicial snapshot via set_court_events;
    it is kept only in memory. Navigation does not rescan the court database.
    refresh_court uses the existing local collector on demand, not the web.
    """
    openCaseRequested=Signal(str)
    boardDirectoryRequested=Signal(object)
    recordsChanged=Signal()

    def __init__(self,store,parent=None,*,court_events=(),view_timezone="Europe/Moscow",
                 today=None,case_ref=None,board_directory=False):
        super().__init__(parent)
        self.store=store
        self.view_timezone=view_timezone
        self.zone=ZoneInfo(view_timezone)
        self._fixed_today=today
        self.anchor=max(MIN_DAY,min(MAX_DAY,self.today))
        self.display_anchor=self.anchor
        self.new_case_ref=case_ref
        self._board_directory=bool(board_directory)
        self._court=()
        self._projection=None
        self._pending_projection=None
        self._items={}
        self._day_items={}
        self._conflicts = set()
        self._standalone = parent is None
        self.selected_hour=None
        self._refreshing=False
        self.setObjectName("internalCalendar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(V.visual_style() + """
            QWidget#internalCalendar QTableWidget#scheduleTable::item {padding:3px 9px;}
        """)
        root=QVBoxLayout(self)
        root.setContentsMargins(14,14,14,8)
        root.setSpacing(12)
        top=QHBoxLayout()
        top.setSpacing(7)
        self.prev=QPushButton("‹");self.prev.setAccessibleName("Предыдущий период")
        self.next=QPushButton("›");self.next.setAccessibleName("Следующий период")
        self.prev.setMaximumWidth(34);self.next.setMaximumWidth(34)
        self.now=QPushButton("Сегодня")
        self.period=QLabel();self.period.setObjectName("periodTitle")
        self.period.setTextFormat(Qt.TextFormat.PlainText)
        self.mode=QComboBox()
        for title,mode in (("Месяц","month"),("Неделя","week"),("День","day"),("Список","list")):
            self.mode.addItem(title,mode)
        self.jump=_date_edit(self.anchor)
        self.jump.setAccessibleName("Перейти к дате")

        self.mode.setAccessibleName("Режим календаря")
        self.filter_label = QLineEdit()
        self.filter_label.setPlaceholderText("Поиск в календаре")
        self.filter_label.setAccessibleName("Поиск по событию и месту")
        self.filter_label.setClearButtonEnabled(True)
        self.filter_label.setMinimumWidth(96)
        self.hours = QCheckBox("Часы и задачи")
        self.hours.setToolTip("Показать сетку часов, просроченные записи и события без даты")
        from PySide6.QtWidgets import QSizePolicy
        self.period.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        top.addWidget(self.period,3)
        for w in (self.prev,self.now,self.next):
            top.addWidget(w)
        self.switches = QWidget()
        switch_layout = QHBoxLayout(self.switches)
        self.switches.setObjectName("switches")
        switch_layout.setContentsMargins(3,3,3,3)
        switch_layout.setSpacing(2)
        self.mode_buttons = {}
        for i, key in enumerate(("day", "week", "month", "list"), 1):
            index = self.mode.findData(key)
            button = QPushButton(self.mode.itemText(index))
            button.setObjectName("scheduleDate")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            # The host window owns Alt+1 through Alt+9 for its tabs.
            if self._standalone:
                button.setShortcut(f"Alt+{i}")
                button.setToolTip(f"{button.text()} (Alt+{i})")
            button.clicked.connect(lambda _, j=index: self.mode.setCurrentIndex(j))
            self.mode_buttons[key] = button
            switch_layout.addWidget(button)
        top.addStretch(1)
        top.addWidget(self.switches)
        top.addWidget(self.mode)
        self.panel = QPushButton(V.symbol("filters",V.INK),"Фильтры")
        self.panel.setObjectName("filterPanel")
        self.panel.setCheckable(True)
        self.panel.setShortcut("Ctrl+F")
        self.panel.setStatusTip("Фильтры, поиск и действия с записью")
        self.panel.setToolTip("Поиск, дата, действия и повестка (Ctrl+F)")
        top.addStretch(1)
        top.addWidget(self.panel)
        root.addLayout(top)
        tools = QWidget()
        tools.hide()
        self.panel.toggled.connect(tools.setVisible)
        self.panel.toggled.connect(lambda shown: self.filter_label.setFocus() if shown else None)
        tools_layout = QVBoxLayout(tools)
        tools_layout.setContentsMargins(0,0,0,0)
        controls=QHBoxLayout()
        self.new=QPushButton(V.symbol("add",V.PAPER),"Добавить");self.new.setObjectName("newRecord")
        self.edit=QPushButton("Изменить")
        self.done=QPushButton("Выполнено")
        self.remove=QPushButton("Удалить")
        self.case=QPushButton("Карточка дела")
        self.filter=QComboBox();self.filter.addItem("Все виды",None)
        for k,title in NAMES.items():self.filter.addItem(title,k)
        top.addWidget(self.new);controls.addWidget(self.edit);controls.addWidget(self.done)
        controls.addWidget(self.remove)
        self.details=QPushButton("Подробнее")
        controls.addWidget(self.case)
        controls.addWidget(self.details)
        controls.addStretch(1)
        tools_layout.addLayout(controls)
        filters = QHBoxLayout()
        self.filter.setAccessibleName("Вид события")
        filters.addWidget(self.filter_label, 1)
        filters.addWidget(self.filter)
        filters.addWidget(self.hours)
        filters.addWidget(self.jump)
        self.show_agenda = QCheckBox("Повестка")
        self.show_agenda.toggled.connect(self._layout_mode)
        filters.addWidget(self.show_agenda)
        tools_layout.addLayout(filters)
        root.addWidget(tools)
        self.schedule = CalendarSchedule(self)
        self.schedule.table.setObjectName("scheduleTable")
        self.schedule.selected.connect(self._schedule_selected)
        self.schedule.activated.connect(self._show_details)
        self.schedule.dayRequested.connect(self._date_clicked)
        self.schedule.hide()
        root.addWidget(self.schedule, 1)
        self.grid=_CalendarGrid()
        self.grid.setItemDelegate(V.MonthCell(self.grid))
        self.grid.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.grid.setAccessibleName("Сетка календаря")
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setWordWrap(False)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.agenda=QTabWidget()
        self.lists={}
        for key,title in (("day","День"),("overdue","Просрочено"),("undated","Без даты")):
            w=QListWidget();w.setAlternatingRowColors(True);w.setWordWrap(True)
            w.setAccessibleName(title);self.agenda.addTab(w,title);self.lists[key]=w
            w.itemSelectionChanged.connect(self._buttons)
            w.itemDoubleClicked.connect(lambda _item:self._activate_record())
        side=self.side=QWidget(); side_layout=QVBoxLayout(side);side_layout.setContentsMargins(0,0,0,0)
        side_layout.addWidget(self.agenda,1)
        self.split=QSplitter(Qt.Orientation.Horizontal)
        self.split.addWidget(self.grid);self.split.addWidget(side)
        self.split.setStretchFactor(0,3);self.split.setStretchFactor(1,1)
        self.split.setChildrenCollapsible(False)
        self.split.setMinimumHeight(120)
        root.addWidget(self.split,1)
        self.status=QLabel("Личный календарь · данные суда показываются только после локальной загрузки")
        self.status.setTextFormat(Qt.TextFormat.PlainText);self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setObjectName("calendarStatus")
        root.addWidget(self.status)
        self.prev.clicked.connect(lambda:self.navigate(-1));self.next.clicked.connect(lambda:self.navigate(1))
        self.now.clicked.connect(lambda:self.set_date(self.today))
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.filter.currentIndexChanged.connect(self._refilter)
        self.filter_label.textChanged.connect(self._refilter)
        self.hours.toggled.connect(self._toggle_hours)
        self.jump.dateChanged.connect(lambda q:self.set_date(_day(q)))
        self.grid.sizeChanged.connect(self._fit_grid_rows)
        self.grid.currentCellChanged.connect(self._cell_selected)
        self.grid.cellDoubleClicked.connect(self._cell_opened)
        self.agenda.currentChanged.connect(self._buttons)
        self.new.clicked.connect(self.create_record)
        self.edit.clicked.connect(self.edit_record)
        self.done.clicked.connect(self.complete_record)
        self.remove.clicked.connect(self.delete_record)
        self.case.clicked.connect(self._open_case)
        self.details.clicked.connect(self._show_details)
        self.set_court_events(court_events)

    @property
    def today(self):
        return self._fixed_today or datetime.now(self.zone).date()

    def showEvent(self,event):
        super().showEvent(event)
        if self._pending_projection is not None:
            self._pending_projection=None
            self.refresh()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        wanted=Qt.Orientation.Vertical if self.width()<860 else Qt.Orientation.Horizontal
        if self.split.orientation()!=wanted:
            self.split.setOrientation(wanted)
        width = self.width()
        margin = round(width*.024) if width>850 else 9
        self.layout().setContentsMargins(margin,16,margin,8)
        compact = width < 1000
        self.period.setMaximumWidth(360 if width>=1150 else 180)
        self.switches.setVisible(not compact)
        self.mode.setVisible(compact)
        self.panel.setText("Фильтры" if width>=730 else "")
        self.panel.setAccessibleName("Фильтры и действия")
        self.new.setText("Добавить" if width>=730 else "Запись")
        self.case.setText("Карточка дела" if width>=860 else "Дело")
        self.hours.setText("Часы и задачи" if width>=860 else "Часы")
        if self._standalone and self.mode.currentData()=="day" and event.oldSize().width()>=860 and width<860:
            self.hours.setChecked(True)
        self.period.setStyleSheet("QLabel#periodTitle{font-size:18px;}" if width<1150 else "")
        self.schedule.single = width <= 950
        self.schedule.narrow = width <= 760
        self._refilter()

    def _date_clicked(self, day):
        if self.mode.currentData()=="week" and self.schedule.single:
            self.set_date(day)
        else:
            self._open_day(day)

    def _toggle_hours(self, *_):
        if self._projection is not None and not self._refreshing:
            self._render(self._projection)

    def _layout_mode(self, *_):
        mode = self.mode.currentData()
        self.mode_buttons[mode].setChecked(True)
        self.hours.setVisible(mode in ("day", "week"))
        legacy = mode == "month" or (mode in ("day", "week") and self.hours.isChecked())
        self.schedule.setVisible(not legacy)
        self.side.setVisible(self.show_agenda.isChecked() or mode!="month")
        self.split.setVisible(legacy)
        self.show_agenda.setVisible(mode=="month")
        if not legacy:
            self.selected_hour = None
            self.agenda.setCurrentIndex(0)
            self.schedule.fit()
        self._buttons()

    def _refilter(self, *_):
        if self._projection is not None and not self._refreshing:
            self._render(self._projection)

    def _open_day(self, day):
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData("day"))
        self.mode.blockSignals(False)
        self.set_date(day)

    def _schedule_selected(self, day, event_id):
        if self._refreshing:
            return
        previous = self.anchor
        self.anchor = max(MIN_DAY, min(MAX_DAY, day))
        self.selected_hour = None
        self.jump.blockSignals(True)
        self.jump.setDate(_qday(self.anchor))
        self.jump.blockSignals(False)
        self.agenda.setCurrentIndex(0)
        if self.anchor != previous:
            self._show_day()
        listing = self.lists["day"]
        listing.setCurrentRow(-1)
        for i in range(listing.count()):
            if listing.item(i).data(ROLE) == event_id:
                listing.setCurrentRow(i)
                break
        self._buttons()


    def _range(self):
        mode=self.mode.currentData()
        if mode=="month":
            first=self.display_anchor.replace(day=1)
            first-=timedelta(days=first.weekday())
            return first,first+timedelta(days=41)
        if mode in ("week", "list"):
            first=self.display_anchor-timedelta(days=self.display_anchor.weekday())
            return first,first+timedelta(days=6)
        return self.anchor,self.anchor

    def navigate(self,direction):
        mode=self.mode.currentData()
        d=_add_month(self.display_anchor,direction) if mode=="month" else self.display_anchor+timedelta(days=direction*(7 if mode in ("week", "list") else 1))
        self.set_date(d)

    def set_date(self,d):
        self.anchor=max(MIN_DAY,min(MAX_DAY,d))
        self.display_anchor=self.anchor
        self.selected_hour=None
        self.refresh()

    def _mode_changed(self,*_):
        self.display_anchor=self.anchor
        self.selected_hour=None
        self.refresh()

    def set_court_events(self,events,*,case_numbers=None):
        """Receive a complete local snapshot; retain last good data if invalid."""
        try:
            candidate=tuple(dict(e) for e in events)
            projection=self._project(candidate)
        except (ValueError,KeyError,TypeError,AttributeError,OverflowError,sqlite3.Error):
            self.status.setText("Судебные данные не обновлены: сохранён последний корректный снимок.")
            return False
        self.schedule.numbers=dict(case_numbers or {})
        self._court=candidate
        if self._projection is not None and not self.isVisible():
            self._pending_projection=True
        else:
            self._render(projection)
        self.status.setText("Локальный снимок принят. Автоматическая отправка данных отключена.")
        return True

    def refresh_court(self,db):
        """Explicit entry point for existing app scheduler/manual refresh."""
        from .calendar_sync import collect_internal
        try:
            events=collect_internal(db,past_days=32 if self.view_timezone!="Europe/Moscow" else 30)
        except Exception:
            self.status.setText("Не удалось прочитать судебные события. Сохранён предыдущий снимок.")
            return False
        return self.set_court_events(events)

    def _project(self,court):
        first,last=self._range()
        if self.mode.currentData()=="day":
            first-=timedelta(days=first.weekday())
            last=first+timedelta(days=6)
        return project_calendar(self.store,court,first=first,last=last,today=self.today,
                                view_timezone=self.view_timezone)

    def refresh(self,*_):
        if self._refreshing:
            return
        try:
            result=self._project(self._court)
        except (ValueError,KeyError,TypeError,AttributeError,OverflowError,sqlite3.Error):
            self.status.setText("Не удалось обновить календарь. Предыдущий вид сохранён.")
            return
        self._render(result)

    def _render(self,result):
        self._refreshing=True
        try:
            self._projection=result
            self._pending_projection=None
            keep=self.filter.currentData()
            self._conflicts = simultaneous(result.scheduled)
            query = self.filter_label.text().strip().casefold()
            self.panel.setText(("Фильтры" if self.width()>=730 else "")+
                               (" •" if query or keep else ""))

            def visible(item):
                if keep is not None and item.kind != keep:
                    return False
                if not query:
                    return True
                text = " ".join((*_presentation(item), place(item), _label(item), self.schedule.numbers.get(str(item.case_ref),"")))
                return query in text.casefold()

            scheduled=[e for e in result.scheduled if visible(e)]
            overdue=[e for e in result.overdue if visible(e)]
            undated=[e for e in result.undated if visible(e)]
            self._items={e.id:e for e in scheduled+overdue+undated}
            first,last=self._range()
            self._day_items={}
            monday=self.anchor-timedelta(days=self.anchor.weekday())
            self.schedule.counts={d:sum(e.first<=d<=e.last for e in scheduled)
                                  for d in (monday+timedelta(days=i) for i in range(7))}
            for e in scheduled:
                d=max(first,e.first)
                until=min(last,e.last)
                while d<=until:
                    self._day_items.setdefault(d,[]).append(e)
                    d+=timedelta(days=1)
            self.jump.blockSignals(True)
            self.jump.setDate(_qday(self.anchor))
            self.jump.blockSignals(False)
            self.grid.blockSignals(True)
            self.grid.clear()
            if self.mode.currentData()=="month":
                self._month_grid(first)
                self.period.setText(f"{MONTHS[self.display_anchor.month-1].capitalize()} {self.display_anchor.year}")
            else:
                self._hour_grid(first,last)
                title = (V.date_label(first)+", "+V.RUS.dayName(first.isoweekday()).lower()
                         if first==last else V.date_label(first)+" – "+V.date_label(last))
                self.period.setText(title if self.width()>=1150 and self.period.fontMetrics().horizontalAdvance(title)<=self.period.width() else (first.strftime("%d.%m.%Y") if first==last else first.strftime("%d.%m")+" – "+last.strftime("%d.%m")))
            self.grid.blockSignals(False)
            self._show_day()
            self._fill("overdue",overdue)
            self._fill("undated",undated)
            self.agenda.setTabText(1,f"Просрочено ({len(overdue)})")
            self.agenda.setTabText(2,f"Без даты ({len(undated)})")
            mode = self.mode.currentData()
            if mode != "month":
                current = self.lists["day"].currentItem()
                self.schedule.display(mode, self.anchor, self._day_items, self._conflicts,
                                      _presentation, V.BRAND, V.ALERT,
                                      current.data(ROLE) if current else None)
            self._layout_mode()
            self._buttons()
        finally:
            self._refreshing=False

    def _cell(self,d,items,header="",hour=None):
        total=len(items)
        labels=[_label(x) for x in items[:30]]
        lines=([header] if header else [])+labels[:3 if hour is None else 2]
        limit=3 if hour is None else 2
        if total>limit:
            lines.append(f"ещё {total-limit}")
        cell=QTableWidgetItem("\n".join(lines))
        cell.setData(ROLE,d.isoformat())
        cell.setData(ROLE+1,hour)
        cell.setTextAlignment(Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignLeft)
        if items and len({e.kind for e in items}) == 1:
            # The cell role is the category. The month delegate styles each
            # individual entry by state, including cancelled and unknown times.
            cell.setForeground(QColor(COLORS.get(items[0].kind,V.SUB)) if hour is None else _color(items[0]))
        if d==self.today:
            cell.setBackground(QColor(V.WASH))
        elif self.mode.currentData()=="month" and d.month!=self.display_anchor.month:
            cell.setBackground(QColor(V.BG))
        tooltip="<br>".join(escape(x[:700]) for x in labels[:30])
        if total>30:tooltip+=f"<br>ещё {total-30}"
        if tooltip:cell.setToolTip("<qt>"+tooltip+"</qt>")
        return cell

    def _month_grid(self,first):
        self.grid.setRowCount(6);self.grid.setColumnCount(7)
        self.grid.setHorizontalHeaderLabels(DAYS)
        self.grid.verticalHeader().hide()
        for row in range(6):
            self.grid.setRowHeight(row,88)
            for col in range(7):
                d=first+timedelta(days=row*7+col)
                self.grid.setItem(row,col,self._cell(d,self._day_items.get(d,[]),str(d.day)))
        offset=(self.anchor-first).days
        self.grid.setCurrentCell(offset//7,offset%7)
        self._fit_grid_rows()

    def _fit_grid_rows(self):
        if self.mode.currentData()!="month" or self.grid.rowCount()!=6:
            return
        h=max(28,min(96,self.grid.viewport().height()//6))
        for row in range(6):
            if self.grid.rowHeight(row)!=h:
                self.grid.setRowHeight(row,h)
            for col in range(7):
                cell=self.grid.item(row,col)
                if cell is None:continue
                day=date.fromisoformat(cell.data(ROLE))
                events=self._day_items.get(day,[])
                warning = any(e.id in self._conflicts for e in events)
                entries = [(_month_label(e), _color(e).name()) for e in events]
                cell.setData(V.CELL, (day.day, entries, day.month != self.display_anchor.month,
                                      day == self.today, warning))
                accessible = [day.strftime("%d.%m.%Y"), _count_label(len(events))]
                if warning:
                    accessible.append("Совпадение начала")
                accessible.extend(_label(e) for e in events)
                cell.setData(Qt.ItemDataRole.AccessibleTextRole, "\n".join(accessible))
                lines = [str(day.day) + ("  !" if warning else "")]
                preview = V.month_lines(entries, h - int(self.grid.showGrid()))
                if not preview and events:
                    lines[0] += " · " + str(len(events))
                lines.extend(label for label, _ in preview)
                text="\n".join(lines)
                if cell.text()!=text:cell.setText(text)
        cell=self.grid.currentItem()
        if cell is not None:self.grid.scrollToItem(cell,QAbstractItemView.ScrollHint.EnsureVisible)

    def _hour_grid(self,first,last):
        count=(last-first).days+1
        self.grid.setRowCount(25);self.grid.setColumnCount(count)
        self.grid.setHorizontalHeaderLabels([f"{DAYS[(first+timedelta(days=i)).weekday()]} {(first+timedelta(days=i)):%d.%m}" for i in range(count)])
        self.grid.setVerticalHeaderLabels(["Весь день"]+[f"{h:02d}:00" for h in range(24)])
        self.grid.verticalHeader().show()
        self.grid.setRowHeight(0,64)
        for row in range(1,25):self.grid.setRowHeight(row,36)
        for col in range(count):
            day=first+timedelta(days=col)
            daily=self._day_items.get(day,[])
            self.grid.setItem(0,col,self._cell(day,[e for e in daily if e.start is None]))
            timed=[e for e in daily if e.start is not None and e.end is not None]
            intervals=[(e,e.start.astimezone(UTC),e.end.astimezone(UTC)) for e in timed]
            for hour in range(24):
                starts=[x.astimezone(UTC) for x in _valid_instants(datetime.combine(day,time(hour)),self.zone)]
                matched=[e for e,start,end in intervals if any(start<u+timedelta(hours=1) and end>u for u in starts)]
                cell=self._cell(day,matched,hour=hour)
                if not starts:cell.setText("Нет такого часа")
                self.grid.setItem(hour+1,col,cell)
                if matched:self.grid.setRowHeight(hour+1,52)
        self.grid.setCurrentCell(0,(self.anchor-first).days)

    def _fill(self,key,items):
        w=self.lists[key]
        selected=w.currentItem().data(ROLE) if w.currentItem() else None
        w.blockSignals(True);w.clear()
        for e in items:
            title=_label(e)
            if e.id in self._conflicts:
                title += " · ! Совпадение начала"
            if key=="overdue" and e.due:title=e.due.strftime("%d.%m.%Y")+" · "+title
            row=QListWidgetItem(title)
            row.setData(ROLE,e.id)
            row.setForeground(_color(e))
            w.addItem(row)
            if e.id==selected:w.setCurrentItem(row)
        w.blockSignals(False)

    def _show_day(self):
        self._fill("day",self._day_items.get(self.anchor,[]))
        self.agenda.setTabText(0,self.anchor.strftime("%d.%m"))

    def _cell_selected(self,row,col,*_):
        if self._refreshing or row<0 or col<0:
            return
        cell=self.grid.item(row,col)
        if cell is None:return
        self.anchor=date.fromisoformat(cell.data(ROLE))
        self.selected_hour=cell.data(ROLE+1)
        self.jump.blockSignals(True);self.jump.setDate(_qday(self.anchor));self.jump.blockSignals(False)
        self.agenda.setCurrentIndex(0)
        self._show_day();self._buttons()

    def _cell_opened(self,row,col):
        self._cell_selected(row,col)
        if self.mode.currentData()=="month":
            self.mode.setCurrentIndex(self.mode.findData("day"))
        else:
            self.create_record()

    def _item(self):
        w=self.agenda.currentWidget()
        row=w.currentItem() if w else None
        return self._items.get(row.data(ROLE)) if row else None

    def _record(self):
        item=self._item();rid=_personal_id(item)
        record=self.store.get(rid) if rid else None
        if item and rid and (not record or record.version!=item.version):
            raise CalendarConflict("Личная запись изменилась")
        return record

    def _buttons(self,*_):
        item=self._item()
        personal=bool(_personal_id(item))
        self.edit.setEnabled(personal);self.remove.setEnabled(personal)
        self.done.setEnabled(personal and item.kind=="task" and item.status=="open")
        self.case.setEnabled(bool(item and item.case_ref))
        self.details.setEnabled(bool(item))

    def _saved(self):
        self.refresh()
        self.recordsChanged.emit()
        self.status.setText("Личная запись сохранена локально.")

    def _failed_write(self):
        self.refresh()
        self.status.setText("Запись изменилась или недоступна. Проверьте её и повторите действие.")

    def create_record(self):
        d=PersonalEventDialog(self,self.anchor,self.view_timezone,hour=self.selected_hour,case_ref=self.new_case_ref)
        if d.exec()==QDialog.DialogCode.Accepted:
            try:self.store.create(d.result_draft)
            except Exception:self._failed_write();return
            draft=d.result_draft
            target=draft.start.astimezone(self.zone).date() if draft.start else draft.day or draft.due
            self._reset_filters()
            self.hours.setChecked(False)
            if target:
                self._open_day(target)
            else:
                self.mode.setCurrentIndex(self.mode.findData("month"))
                self.show_agenda.setChecked(True)
                self.agenda.setCurrentIndex(2)
            self._saved()

    def _reset_filters(self):
        self.filter.setCurrentIndex(0)
        self.filter_label.clear()

    def edit_record(self):
        try:r=self._record()
        except (CalendarConflict,sqlite3.Error):self._failed_write();return
        if not r:return
        d=PersonalEventDialog(self,self.anchor,self.view_timezone,record=r)
        if d.exec()==QDialog.DialogCode.Accepted:
            try:self.store.update(r.id,r.version,d.result_draft)
            except Exception:self._failed_write();return
            self._saved()

    def complete_record(self):
        try:
            r=self._record()
            if not r or r.draft.kind!="task" or r.draft.status!="open":return
            self.store.update(r.id,r.version,replace(r.draft,status="completed"))
        except Exception:self._failed_write();return
        self._saved()

    def delete_record(self):
        try:r=self._record()
        except (CalendarConflict,sqlite3.Error):self._failed_write();return
        if not r:return
        if QMessageBox.question(self,"Удаление","Удалить выбранную личную запись?",
                QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:
            return
        try:self.store.delete(r.id,r.version)
        except Exception:self._failed_write();return
        self._saved()

    def _open_case(self):
        item=self._item()
        if item and item.case_ref:
            self.openCaseRequested.emit(item.case_ref)

    def _activate_record(self):
        if _personal_id(self._item()):self.edit_record()
        else:self._show_details()

    def _show_details(self):
        item=self._item()
        while item:
            target=self._detail_dialog(item)
            if not target or not self._projection or not self.isEnabled() or self.isHidden():
                break
            candidate=next((e for e in self._projection.scheduled if e.id==target),None)
            if not candidate or target not in self._conflicts:
                break
            if target not in self._items:
                self._reset_filters()
            self._schedule_selected(candidate.first,target)
            self._refilter()
            item=self._item()
            if not item or item.id!=target:
                break

    def _detail_dialog(self,item):
        chosen=[]
        d=QDialog(self);d.setWindowTitle("Сведения о событии")
        d.setStyleSheet("QDialog{background:white;} QPlainTextEdit{border:1px solid #D4DDE4;border-radius:9px;padding:10px;color:#212C36;background:#F6F8F9;font:15px '"+V.family()+"';}")
        layout=QVBoxLayout(d)
        info=QPlainTextEdit();info.setReadOnly(True)
        kind, title, state = _presentation(item)
        stamp = item.first.strftime("%d.%m.%Y") if item.first else "Без даты"
        if item.last and item.last != item.first and item.source == "personal":
            stamp += " - " + item.last.strftime("%d.%m.%Y")
        if item.start and not item.time_unknown:
            stamp += item.start.strftime(" · %H:%M")
            if item.end and item.source == "personal":
                stamp += item.end.strftime(" - %H:%M")
            stamp += " · " + self.view_timezone
        elif item.time_unknown:
            stamp += " · Время не указано"
        heading = QLabel(kind + " · " + state)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        heading_color=V.SUB if item.status=="cancelled" or item.time_unknown else V.ALERT if item.status=="unconfirmed" else V.BRAND
        heading.setStyleSheet("font:700 18px '"+V.family()+"';color:"+heading_color+";padding:8px;")
        layout.addWidget(heading)
        warning = "! Совпадение начала" if item.id in self._conflicts else ""
        number=self.schedule.numbers.get(str(item.case_ref),"")
        if number and item.source=="court":
            title=title.removeprefix(number+" · ")
        info.setPlainText("\n\n".join(x for x in (stamp, title, number, place(item), warning, item.notes) if x))
        layout.addWidget(info)
        if self._board_directory:
            from .commercial_board_directory_ui import board_directory_action, MSK
            action=board_directory_action(item,datetime.now(MSK))
            if action is not None:
                board=QPushButton(action[0])
                board.setToolTip(action[1])
                board.clicked.connect(lambda:self.boardDirectoryRequested.emit(item))
                layout.addWidget(board)
        if warning:
            instant=item.start.astimezone(UTC).replace(second=0,microsecond=0)
            group=[e.id for e in self._projection.scheduled if e.id in self._conflicts and
                   e.start.astimezone(UTC).replace(second=0,microsecond=0)==instant]
            nav=QHBoxLayout()
            for step,text in ((-1,"Предыдущее совпадение"),(1,"Следующее совпадение")):
                button=QPushButton(text)
                key=group[(group.index(item.id)+step)%len(group)]
                button.clicked.connect(lambda _,k=key:(chosen.append(k),d.accept()))
                nav.addWidget(button)
            layout.addLayout(nav)
        close=QPushButton("Закрыть");close.clicked.connect(d.accept);layout.addWidget(close)
        geometry=self.screen().availableGeometry() if self.screen() else None
        d.resize(min(500,geometry.width()-30) if geometry else 500,
                 min(400,geometry.height()-50) if geometry else 400)
        d.exec()
        d.deleteLater()
        return chosen[0] if chosen else None
