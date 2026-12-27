# Карта интерфейса до изменения
583b0b8f478058f699a803657d356a5c0b0867eb
Область изменения: CasesTab, ChangesTab и навигация MainWindow светлой темы courtmonitor_light. A стартует всегда, C использует тот же объект таблицы и точное непустое значение client без догадки по сторонам, пустая группа отдельна. B сохраняет исходный журнал с фильтром видов, переход только через case_id. Не расширять модель. Никакой записи настроек ради компактной раскладки. Стандартный вид доступен для управления всеми столбцами. Существующие условия блоков, проверок и разрешений обязательны.

## Поля A и C по порядку
Ключ, подпись, видимость по умолчанию, ширина, выражение значения в исходнике.
- 0 hearing / Заседание / True / 150 / hearing
- 1 client / Доверитель / True / 150 / c['client']
- 2 sides / Стороны / True / 200 / sides
- 3 instance / Инстанция / True / 115 / inst
- 4 court / Суд / True / 210 / c['court_name']
- 5 number / Номер дела / True / 150 / c['number']
- 6 uid / УИД / True / 190 / c['uid']
- 7 category / Вид / True / 50 / short_category(c['category'])
- 8 status / Статус / True / 90 / c['status']
- 9 state / Состояние / True / 105 / c['state']
- 10 judge / Судья / False / 160 / c['judge']
- 11 parties / Стороны (полностью) / False / 280 / c['parties']
- 12 notes / Примечания / False / 200 / c['notes']
- 13 checked / Проверено / True / 115 / c['last_checked']
- 14 entry / Поступило / True / 80 / c['entry_date']
- 15 decided / Рассмотрено / True / 85 / c['decision_date']
- 16 result / Результат / True / 220 / c['result']
- 17 opponent / Ответчик / False / 160 / short_org(c['opponent'] or defendant(c['parties']))
- 18 check / Проверка / True / 70 / CHECK_MARKS.get(c['check_status'] or '', ('', None))[0]
- 19 deadline / Ближайший срок / True / 130 / f"{DL.fmt(DL.parse_date(near[c['id']]['due_date']))} {near[c['id']]['title'].split()[0].lower()}" if c['id'] in near else ''
- 20 groups / Группы / False / 150 / ', '.join((g for _i, g in groups_of.get(c['id'], [])))
- 21 plan / План / True / 55 / str(plan_open[c['id']]) if plan_open.get(c['id']) else ''
- 22 writ / Исп. лист / True / 120 / WR.short(writ_of[c['id']]) if c['id'] in writ_of else ''
- 23 awarded / Взыскано, ₽ / True / 105 / C236.money(money_of[c['id']]['awarded']) if money_of.get(c['id'], {}).get('awarded') else ''
- 24 planned / Заявлено к взысканию, ₽ / True / 125 / C236.money(money_of[c['id']]['planned']) if money_of.get(c['id'], {}).get('planned') else ''
- 25 received / Получено, ₽ / True / 105 / C236.money(money_of[c['id']]['received']) if money_of.get(c['id'], {}).get('received') else ''
- 26 remaining / Осталось получить, ₽ / True / 125 / C236.money(money_of[c['id']]['remaining']) if money_of.get(c['id'], {}).get('remaining') else ''
## Поля B
Дата выявления detected_at, суд court_name, номер number, доверитель client, вид change_kind(ch), описание description. Ключ case_id. До 2000 записей.
## Команды, фильтры, переходы и условия по строкам ui_main.py
     123 STATE_FILTERS = [
     124 ("active", "Все, кроме архива"),
     125 ("control", "Требуют контроля (без рассмотренных, завершённых, архива)"),
     126 ("В производстве", "В производстве"),
     127 ("Приостановлено", "Приостановлено"),
     128 ("Рассмотрено", "Рассмотрено"),
     129 ("Передано по подсудности", "Передано по подсудности"),
     130 ("Обжалуется", "Обжалуется"),
     131 ("Завершено", "Завершено"),
     132 ("Архив", "Архив"),
     133 ("failed", "Сбои проверки"),
     134 ("all", "Все дела"),
     135 ]
     136 
     137 SORTS = [
     138 ("chain", "По цепочкам и заседаниям", None, None),
     139 ("old", "По дате поступления: сначала старые", "entry", Qt.AscendingOrder),
     140 ("new", "По дате поступления: сначала новые", "entry", Qt.DescendingOrder),
     141 ("dec_old", "По дате рассмотрения: сначала давние", "decided", Qt.AscendingOrder),
     142 ("dec_new", "По дате рассмотрения: сначала недавние", "decided", Qt.DescendingOrder),
     143 ]
     144 
     145 
     211 tb = QToolBar(); _style_toolbar(tb, db)
     212 for text, slot, icon in [("Добавить дело", self.add_case, "add"),
     213 ("Добавить несколько…", self.add_many, "add_many"),
     214 ("Изменить", self.edit_case, "edit"),
     215 ("Удалить", self.delete_case, "delete"), (None, None, None),
     216 ("Проверить все", self.check_all, "refresh"),
     217 ("Поиск", self.search_cases, "search"),
     218 ("Векторный поиск", self.doc_search, "search"),
     219 ("ИИ-помощник", self.ai_helper, "ai"), (None, None, None),
     220 ("Папка дела", self.open_folder, "folder"),
     221 ("На сайте суда", self.open_url, "web"),
     222 ("В Excel", self.export_excel, "excel"),
     223 ("В календарь", self.export_ics, "calendar")]:
     224 if text is None:
     225 tb.addSeparator(); continue
     226 brand_primary = theme.is_branded() and icon == "add"
     244 if theme.current() in ("fluent_light", "courtmonitor_light"):
     245 tb2.setStyleSheet(tb.styleSheet())
     246 for text, slot, icon in [("Проверить все", self.check_all, "refresh"),
     247 ("Проверить выбранное", self.check_selected, "check_one"),
     248 ("Движение дела", self.show_events, "events"),
     249 ("Найти карточку на сайте", self.find_card, "find_card"),
     250 ("Цепочка дела", self.show_chain, "instances"),
     251 ("Сводный отчёт по УИД", self.uid_report, "excel"),
     252 ("Телефоны суда", self.phonebook, "phonebook"),
     253 ("Найти во всех инстанциях", self.find_appeal, "courts"),
     254 ("Связать с делом…", self.link_case, "link"),
     255 ("Отвязать", self.unlink_case, "unlink"),
     256 ("Группы дела…", self.group_menu_here, "add_many"),
     257 (None, None, None), ("В архив / из архива", self.toggle_archive, "archive"),
     258 (None, None, None), ("Калькуляторы…", self.calculators, "excel"),
     259 ("КонсультантПлюс…", self.consultant, "book"),
     260 (None, None, None), ("Поиск дел по фамилии", self.search_cases, "person_search"),
     261 ("Подобрать папки дел…", self.match_folders, "folder_link")]:
     262 if text is None:
     263 tb2.addSeparator(); continue
     264 a = QAction(icons.icon(icon), text, self); a.setToolTip(text)
     265 a.triggered.connect(slot); tb2.addAction(a)
     266 from . import docsearch
     267 if not docsearch.available() and not docsearch.installable():   # компонент недоступен на этой системе
     268 for a in tb.actions():
     269 if a.text() == "Векторный поиск":
     270 a.setVisible(False)
     271 if not blocks.block_enabled(db, "ai"):          # блок «ИИ-помощник» отключён - кнопка скрыта
     272 for a in tb.actions():
     273 if a.text() == "ИИ-помощник":
     274 a.setVisible(False)
     275 if not blocks.block_enabled(db, "consultant"):  # блок «КонсультантПлюс» отключён - кнопка скрыта
     276 for a in tb2.actions():
     277 if a.text() == "КонсультантПлюс…":
     278 a.setVisible(False)
     279 self.svc.checked.connect(self.check_done)
     280 self.svc.mos_done.connect(self.refresh)        # дела, добавленные из личного кабинета mos-gorsud.ru
     366 from . import hotkeys as HK
     367 for key, slot, _labels, _d in HK.CASES:
     368 if key == "Delete":
     369 HK.bind(self.table, key, self.delete_case, context=Qt.WidgetShortcut)
     370 else:
     371 HK.bind(self, key, getattr(self, slot))
     372 QShortcut(QKeySequence(Qt.Key_Return), self.table, self.edit_case, context=Qt.WidgetShortcut)
     373 QShortcut(QKeySequence(Qt.Key_Enter), self.table, self.edit_case, context=Qt.WidgetShortcut)
     374 self.filter.returnPressed.connect(self._filter_enter)
     375 QShortcut(QKeySequence(Qt.Key_Down), self.filter, self._filter_down, context=Qt.WidgetShortcut)
     397 self.money_summary_action = QAction("Суммы к взысканию", self)
     398 self.money_summary_action.setCheckable(True)
     399 self.money_summary_action.setToolTip("Показать или скрыть сводку сумм")
     400 self.money_summary_action.setChecked(self.db.get_setting("registry_money_summary_visible", "0") == "1")
     401 self.money_bar.setVisible(self.money_summary_action.isChecked())
     408 pane.add_group("Работа с делами", [("Добавить дело", self.add_case, "add"),
     409 ("Добавить несколько дел", self.add_many, "add_many"),
     410 ("Изменить карточку", self.edit_case, "edit"),
     411 ("Движение дела", self.show_events, "events"),
     412 ("Цепочка дела", self.show_chain, "instances"),
     413 ("Сводный отчёт по УИД", self.uid_report, "excel"),
     414 ("Телефоны суда", self.phonebook, "phonebook"),
     415 ("ИИ-помощник", self.ai_helper, "ai"),
     416 ("Документ по делу (ИИ)", self.ai_document, "ai"),
     417 ("Удалить дело", self.delete_case, "delete")], main=True)
     418 pane.add_group("Сайты судов", [("Проверить все дела", self.check_all, "refresh"),
     419 ("Проверить выбранное", self.check_selected, "check_one"),
     420 ("Найти во всех инстанциях", self.find_appeal, "courts"),
     421 ("Найти карточку на сайте", self.find_card, "find_card"),
     422 ("Поиск дел по фамилии", self.search_cases, "person_search")])
     423 pane.add_group("Связи", [("Связать с делом…", self.link_case, "link"),
     424 ("Отвязать от цепочки", self.unlink_case, "unlink"),
     425 ("Добавить в группу…", self.group_menu_here, "add_many"),
     426 ("В архив / из архива", self.toggle_archive, "archive")])
     427 pane.add_group("Суммы", [("Калькуляторы (ст. 236, рабочие дни)", self.calculators, "excel")])
     428 pane.add_group("Правовая информация", [("Поиск в КонсультантПлюс", self.consultant, "search")])
     429 pane.add_group("Другие места", [("Папка дела", self.open_folder, "folder"),
     430 ("Подобрать папки дел…", self.match_folders, "folder_link"),
     431 ("Открыть на сайте суда", self.open_url, "web"),
     432 ("Выгрузить в Excel", self.export_excel, "excel"),
     433 ("Заседания и сроки в календарь (.ics)", self.export_ics, "events")])
     434 self.details = pane.add_details()
     829 here = {self._group_key_at(i) for i in range(self.table.rowCount())} - {None}
     830 self._set_collapsed((keys | here) if on else (keys - here))
     831 self.refresh()
     832 
     833 def table_menu(self, pos):
     834 from PySide6.QtWidgets import QMenu
     835 r = self.table.rowAt(pos.y())
     836 key = self._group_key_at(r)
     837 m = QMenu(self)
     838 if key is not None:
     839 if key[0] == "group" and key[1] is not None:
     840 gid = key[1]
     841 m.addAction("Переименовать группу…", lambda: self.rename_group(gid))
     842 m.addAction("Удалить группу (дела останутся в реестре)", lambda: self.delete_group(gid))
     843 m.addSeparator()
     844 m.addAction("Свернуть все группы", lambda: self._set_all_collapsed(True))
     845 m.addAction("Развернуть все группы", lambda: self._set_all_collapsed(False))
     846 else:
     847 if r >= 0:
     848 self.table.selectRow(r)
     849 cid = self.current_id()
     850 if cid is None:
     851 return
     852 self._fill_group_menu(m, cid)
     853 m.addSeparator()
     854 for text, slot in (("Изменить карточку", self.edit_case), ("Движение дела", self.show_events),
     855 ("Цепочка дела", self.show_chain), ("Телефоны суда", self.phonebook),
     856 ("Папка дела", self.open_folder), ("На сайте суда", self.open_url),
     857 ("Анализ дела (Markdown, ИИ)", self.case_brief), ("План к заседанию", self.hearing_plan),
     858 ("Стороны спора…", self.case_parties)):
     859 m.addAction(text, slot)
     860 from . import casebrief as CB
     861 from . import inbox as IB
     862 c = self.db.case(cid)
     863 if c is not None and IB.own_folder(c) is not None:
     864 m.addAction("Разобрать «Входящие» папки дела", self.sort_inbox)
     865 if (IB.own_folder(c) / IB.service_name() / IB.OPIS_MD).exists():
     866 m.addAction("Открыть опись дела", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(
     867 str(IB.own_folder(self.db.case(cid)) / IB.service_name() / IB.OPIS_MD))))
     868 if c is not None and CB.brief_path(c).exists():
     869 m.addAction("Открыть «Анализ дела.md»", lambda: QDesktopServices.openUrl(
     870 QUrl.fromLocalFile(str(CB.brief_path(self.db.case(cid))))))
     871 from . import hotkeys as HK
     872 HK.menu_keys(m)
     873 m.exec(self.table.viewport().mapToGlobal(pos))
     874 
     875 def _fill_group_menu(self, m, cid):
     876 from . import chains as CH
     877 mine = {g for g, _n in self.db.groups_by_case().get(cid, [])}
     878 groups = self.db.case_groups()
     879 add = m.addMenu("Добавить в группу")
     880 for g in groups:
     881 a = add.addAction(g["name"]); a.setCheckable(True); a.setChecked(g["id"] in mine)
     882 a.triggered.connect(lambda on, gid=g["id"]: self._toggle_member(gid, cid, on))
     1017 def header_menu(self, pos):
     1018 from PySide6.QtWidgets import QMenu
     1019 m = QMenu(self)
     1020 m.addSection("Столбцы")
     1021 for i, col in enumerate(COLUMNS):
     1022 a = m.addAction(col[1]); a.setCheckable(True); a.setChecked(not self.table.isColumnHidden(i))
     1023 a.toggled.connect(lambda on, i=i: (self.table.setColumnHidden(i, not on), self._save_header()))
     1024 m.addSeparator()
     1025 m.addAction("Порядок строк по цепочкам дел (сбросить сортировку)", self.reset_sort)
     1026 m.addAction("Восстановить исходный вид столбцов", self.reset_header)
     1027 m.exec(self.table.horizontalHeader().mapToGlobal(pos))
     1028 
     1298 def check_all(self):
     1299 ids = [c["id"] for c in self.db.cases() if c["monitored"]]
     1300 self._check(ids)
     1301 
     1302 def check_selected(self):
     1303 cid = self.current_id()
     1304 if cid is not None:
     1305 self._check([cid])
     1306 
     1307 def _check(self, ids):
     1929 m = QMenu(self)
     1930 m.addAction("Открыть карточку дела", lambda: self._go("card"))
     1931 m.addAction("Показать в реестре дел", lambda: self._go("list"))
     1932 m.addAction("Движение дела", lambda: self._go("events"))
     1933 m.addAction("Цепочка дела", lambda: self._go("chain"))
     1934 m.addAction("Открыть на сайте суда", lambda: self._go("site"))
     1935 m.addAction("Папка дела", lambda: self._go("folder"))
     1936 m.exec(self.table.viewport().mapToGlobal(pos))
     1937 
     1938 # ---- фильтр по видам изменений
     1939 def hidden_kinds(self):
     1940 import json
     1941 raw = self.db.get_setting("journal_hidden_kinds", None)
     1942 if raw is None:
     2291 self.tabs.addTab(self.cases_tab, "Дела")
     2292 self.tabs.addTab(self.changes_tab, "Журнал изменений")
     2293 from .ui_deadlines import DeadlinesTab
     2294 self.deadlines_tab = DeadlinesTab(db)
     2295 self.deadlines_tab.open_case = self.open_case_from_journal
     2296 self.svc.synced.connect(lambda r: (self.cases_tab.refresh(), self.deadlines_tab.refresh()) if r.get("applied") else None)
     2297 self.svc.deadlines_done.connect(self.deadlines_tab.refresh)
     2298 self.svc.deadlines_done.connect(self.cases_tab.refresh)
     2299 self.tabs.addTab(self.deadlines_tab, "Сроки")
     2300 if blocks.block_enabled(db, "portals"):   # блок «Личные кабинеты» отключён - вкладки скрыты
     2301 self._lazy_tabs["gas"] = LazyTab(self._make_gas_tab)
     2302 self.tabs.addTab(self._lazy_tabs["gas"], "ГАС «Правосудие»")
     2303 self._lazy_tabs["mos"] = LazyTab(self._make_mos_tab)
     2304 self.tabs.addTab(self._lazy_tabs["mos"], "Мосгорсуд")
     2305 if blocks.block_enabled(db, "phonebook"):  # блок «Телефонные справочники» отключён - вкладка «Суды» скрыта
     2306 self._lazy_tabs["courts"] = LazyTab(lambda: CourtsTab(db, service=self.svc,
     2307 last_phonebook=self._last_text.get("phonebook", "")))
     2308 self.tabs.addTab(self._lazy_tabs["courts"], "Суды")
     2309 self._lazy_tabs["settings"] = LazyTab(self._make_settings_tab)
     2310 self.tabs.addTab(self._lazy_tabs["settings"], "Настройки")
     2311 from . import license as LIC
     2312 if LIC.COMMERCIAL_BUILD:
     2313 self.b_personal_cabinet = QPushButton("Личный кабинет")
     2314 self.b_personal_cabinet.setToolTip("Открыть личный кабинет CourtMonitor внутри программы")
     2315 self.b_personal_cabinet.clicked.connect(self.open_personal_cabinet)
     2316 if not compact_nav:
     2317 self.tabs.setCornerWidget(self.b_personal_cabinet, Qt.TopRightCorner)
     2318 # Existing Alt+ indexes remain unchanged. No calendar module/DB until opened.
     2319 self._lazy_tabs["calendar"] = LazyTab(self._make_calendar_tab)
     2320 self.tabs.addTab(self._lazy_tabs["calendar"], "Календарь")
     2321 self.svc.checked.connect(self._calendar_dirty)
     2322 self.svc.deadlines_done.connect(self._calendar_dirty)
     2323 self.svc.mos_done.connect(self._calendar_dirty)
     2324 self.svc.gas_done.connect(self._calendar_dirty)
     2325 self.svc.synced.connect(self._calendar_synced)
     2326 self.tabs.currentChanged.connect(self._tab_changed)
     2327 from . import hotkeys as HK
     2328 for i in range(min(self.tabs.count(), 9)):       # Alt+1 … Alt+9 - вкладки главного окна
     2329 HK.bind(self, f"Alt+{i + 1}", lambda i=i: self.tabs.setCurrentIndex(i))
     2330 self.tabs.setTabToolTip(i, HK.native(f"Alt+{i + 1}"))
     2331 HK.bind(self, "Ctrl+/", lambda: HK.show_help(self))
     2332 self.changes_tab.open_case = self.open_case_from_journal
     2557 self._chips = {}
     2558 for key, cls, tip, filt in (("active", "stat", "Показать все дела, кроме архива", "active"),
     2559 ("week", "statWarn", "Заседания в ближайшие 7 дней. Показать дела, требующие контроля", "control"),
     2560 ("failed", "statDanger", "Показать дела со сбоем последней проверки", "failed")):
     2561 b = QPushButton(); b.setProperty("class", cls); b.setCursor(Qt.PointingHandCursor); b.setToolTip(tip)
     2562 b.setFocusPolicy(Qt.TabFocus)
     2563 b.clicked.connect(lambda _=False, f=filt: self._filter_from_chip(f))
     2685 from . import author
     2686 self.tray.setToolTip(f"{display_name()} - {author.CREDIT}")
     2687 m = QMenu()
     2688 m.addAction(icons.icon("open"), "Открыть", self.show_normal)
     2689 self.calendar_widget_action = m.addAction(icons.icon("calendar"), "Виджет календаря")
     2690 self.calendar_widget_action.setCheckable(True)
     2691 self.calendar_widget_action.setChecked(False)
     2692 self.calendar_widget_action.toggled.connect(self._toggle_calendar_widget)
     2693 m.addAction(icons.icon("refresh"), "Проверить все дела", self.cases_tab.check_all)
     2694 m.addAction(icons.icon("update"), "Проверить обновления", self.check_updates)
     2695 m.addSeparator()
     2696 m.addAction("Калькуляторы (ст. 236, рабочие дни)", self.cases_tab.calculators)
     2697 m.addAction("Суммы в Telegram", self.cases_tab.send_greeting)
     2698 self.tray_notify_action = m.addAction("Всплывающие уведомления")
     2699 self.tray_notify_action.setCheckable(True)
     2700 self.tray_notify_action.setChecked(self.tray_notify_on())
     2701 self.tray_notify_action.toggled.connect(self._toggle_tray_notify)
     2702 m.addSeparator()
     2703 m.addAction(icons.icon("exit"), "Выход", self.quit_app)
     2704 self.tray.setContextMenu(m)
     2705 self.tray.activated.connect(lambda r: self.show_normal() if r == QSystemTrayIcon.Trigger else None)
     2706 self.tray.show()
     2707 self._pending_update = None
     2708 self.tray.messageClicked.connect(self._tray_clicked)
     2709 self.svc.update_available.connect(self._update_found)
     2710 self.setWindowIcon(self.tray.icon())
     3203 def open_case_from_journal(self, cid, what="card"):
     3204 """Переход из журнала изменений к делу: карточка, строка реестра, движение, цепочка, сайт, папка."""
     3205 ct = self.cases_tab
     3206 self.tabs.setCurrentWidget(ct)
     3207 ct.select_case(cid)
     3208 if what == "card":
     3209 ct.edit_case()
     3210 elif what == "events":
     3211 ct.show_events()
     3212 elif what == "chain":
     3213 ct.show_chain()
     3214 elif what == "site":
     3215 ct.open_url()
     3216 elif what == "folder":
     3217 ct.open_folder()
     3218 if what != "list":
     3219 self.changes_tab.refresh()
     3220 
     3221 def _tab_changed(self, i):
     3222 w = self.tabs.widget(i)
     3223 if hasattr(w, "refresh"):
## Клавиши
- Ctrl+N add_case Добавить дело
- Ctrl+Shift+N add_many Добавить несколько дел
- Ctrl+E edit_case_form Редактировать карточку выбранного дела
- Delete delete_case Удалить дело
- Ctrl+R check_selected Проверить выбранное дело на сайте суда
- Ctrl+Shift+R check_all Проверить все дела
- Ctrl+F focus_filter Найти дело в реестре (номер, доверитель, УИД, суд, стороны)
- Ctrl+Shift+F search_cases Поиск дел по фамилии на сайтах судов
- Ctrl+I ai_helper ИИ-помощник
- Ctrl+Shift+I ai_document Документ по делу (ИИ)
- Ctrl+D show_events Движение дела
- Ctrl+H show_chain Цепочка дела (все инстанции)
- Ctrl+Shift+H find_appeal Найти дело во всех инстанциях
- Ctrl+Shift+C find_card Найти карточку дела на сайте суда
- Ctrl+Shift+X uid_report Сводный отчёт по УИД
- Ctrl+T phonebook Телефоны суда, судьи, помощники и секретари
- Ctrl+K link_case Связать с другим делом
- Ctrl+Shift+K unlink_case Отвязать от цепочки
- Ctrl+G group_menu_here Группы дела
- Ctrl+Shift+A toggle_archive В архив / из архива
- Ctrl+O open_folder Открыть папку дела
- Ctrl+Shift+O match_folders Подобрать папки для дел без папки
- Ctrl+U open_url Открыть карточку на сайте суда
- Ctrl+B case_brief Анализ дела (сводка)
- Ctrl+J hearing_plan План к ближайшему заседанию
- Ctrl+Shift+P case_parties Стороны спора
- Ctrl+Shift+M send_greeting Отправить команде в Telegram суммы: осталось получить, заявлено к взысканию
- Ctrl+L calculators Калькуляторы: компенсация по ст. 236 ТК РФ, рабочие дни по производственному календарю
- Ctrl+Shift+L consultant Поиск в СПС КонсультантПлюс
- Ctrl+Shift+E export_excel Выгрузить реестр в Excel
- Ctrl+Shift+D export_ics Заседания и сроки в календарь (.ics)
