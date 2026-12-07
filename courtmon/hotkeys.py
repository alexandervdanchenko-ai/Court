"""Горячие клавиши программы — единый справочник.

Клавиши F1–F12 не используются (по просьбе пользователя): только сочетания с Ctrl, Ctrl+Shift и Alt, а также Enter,
Delete и Esc. Сочетания показываются во всплывающих подсказках кнопок (при наведении указателя), в контекстном
меню дела и в окне «Горячие клавиши» (Ctrl+/).
"""
# Qt загружается в функциях: модуль-справочник (таблицы сочетаний) не тянет графическую библиотеку при импорте

# Вкладка «Дела»: (сочетание, метод вкладки, подписи кнопок и пунктов меню с этим действием, описание)
CASES = [
    ("Ctrl+N", "add_case", ["Добавить дело"], "Добавить дело"),
    ("Ctrl+Shift+N", "add_many", ["Добавить несколько…", "Добавить несколько дел"], "Добавить несколько дел"),
    ("Ctrl+E", "edit_case_form", ["Изменить", "Изменить карточку"], "Редактировать карточку выбранного дела"),
    ("Delete", "delete_case", ["Удалить", "Удалить дело"], "Удалить дело"),
    ("Ctrl+R", "check_selected", ["Проверить выбранное"], "Проверить выбранное дело на сайте суда"),
    ("Ctrl+Shift+R", "check_all", ["Проверить все", "Проверить все дела"], "Проверить все дела"),
    ("Ctrl+F", "focus_filter", [], "Найти дело в реестре (номер, доверитель, УИД, суд, стороны)"),
    ("Ctrl+Shift+F", "search_cases", ["Поиск", "Поиск дел по фамилии"], "Поиск дел по фамилии на сайтах судов"),
    ("Ctrl+I", "ai_helper", ["ИИ-помощник"], "ИИ-помощник"),
    ("Ctrl+Shift+I", "ai_document", ["Документ по делу (ИИ)"], "Документ по делу (ИИ)"),
    ("Ctrl+D", "show_events", ["Движение дела"], "Движение дела"),
    ("Ctrl+H", "show_chain", ["Цепочка дела"], "Цепочка дела (все инстанции)"),
    ("Ctrl+Shift+H", "find_appeal", ["Найти во всех инстанциях"], "Найти дело во всех инстанциях"),
    ("Ctrl+Shift+C", "find_card", ["Найти карточку на сайте"], "Найти карточку дела на сайте суда"),
    ("Ctrl+Shift+X", "uid_report", ["Сводный отчёт по УИД"], "Сводный отчёт по УИД"),
    ("Ctrl+T", "phonebook", ["Телефоны суда"], "Телефоны суда, судьи, помощники и секретари"),
    ("Ctrl+K", "link_case", ["Связать с делом…"], "Связать с другим делом"),
    ("Ctrl+Shift+K", "unlink_case", ["Отвязать", "Отвязать от цепочки"], "Отвязать от цепочки"),
    ("Ctrl+G", "group_menu_here", ["Группы дела…", "Добавить в группу…"], "Группы дела"),
    ("Ctrl+Shift+A", "toggle_archive", ["В архив / из архива"], "В архив / из архива"),
    ("Ctrl+O", "open_folder", ["Папка дела"], "Открыть папку дела"),
    ("Ctrl+Shift+O", "match_folders", ["Подобрать папки дел…"], "Подобрать папки для дел без папки"),
    ("Ctrl+U", "open_url", ["На сайте суда", "Открыть на сайте суда"], "Открыть карточку на сайте суда"),
    ("Ctrl+B", "case_brief", ["Анализ дела (Markdown, ИИ)"], "Анализ дела (сводка)"),
    ("Ctrl+J", "hearing_plan", ["План к заседанию"], "План к ближайшему заседанию"),
    ("Ctrl+Shift+P", "case_parties", ["Стороны спора…"], "Стороны спора"),
    ("Ctrl+Shift+M", "send_greeting", ["Суммы в Telegram"],
     "Отправить команде в Telegram суммы: осталось получить, заявлено к взысканию"),
    ("Ctrl+L", "calculators", ["Калькуляторы…", "Калькуляторы (ст. 236, рабочие дни)"],
     "Калькуляторы: компенсация по ст. 236 ТК РФ, рабочие дни по производственному календарю"),
    ("Ctrl+Shift+L", "consultant", ["КонсультантПлюс…", "Поиск в КонсультантПлюс"], "Поиск в СПС КонсультантПлюс"),
    ("Ctrl+Shift+E", "export_excel", ["В Excel", "Выгрузить в Excel"], "Выгрузить реестр в Excel"),
    ("Ctrl+Shift+D", "export_ics", ["В календарь", "Заседания и сроки в календарь (.ics)"],
     "Заседания и сроки в календарь (.ics)"),
]
# Окно карточки дела
CASE_DIALOG = [
    ("Ctrl+S", "Сохранить карточку"),
    ("Esc", "Закрыть без сохранения"),
    ("Ctrl+1", "Вкладка «Сведения по делу» / «Все производства»"),
    ("Ctrl+2", "Вкладка «Карточка (редактирование)» — курсор в первое поле"),
    ("Ctrl+3", "Вкладка «Суммы» (заявлено, взыскано, получено, ст. 236 ТК РФ)"),
    ("Ctrl+4", "Вкладка «Исполнительные листы»"),
    ("Ctrl+L", "Во вкладке «Суммы»: окно калькуляторов (ст. 236 ТК РФ, рабочие дни) с данными выбранной строки"),
    ("Ctrl+Tab", "Следующая вкладка"),
    ("Ctrl+Shift+R", "Заполнить с сайта суда"),
    ("Ctrl+Shift+P", "Стороны спора"),
    ("Ctrl+Shift+X", "Сводный отчёт по УИД (Word)"),
]
# Главное окно
MAIN = [("Alt+1 … Alt+9", "Перейти на вкладку главного окна (Дела, Журнал изменений, Сроки …)"),
        ("Ctrl+/", "Справка: горячие клавиши"),
        ("Ctrl+1 / Ctrl+2 в окне калькуляторов", "Калькулятор ст. 236 ТК РФ / рабочие дни")]
# Реестр дел (таблица)
TABLE = [("Enter", "Открыть карточку выбранного дела"),
         ("Ctrl+E", "Открыть карточку сразу для редактирования"),
         ("Enter в строке «Найти»", "Открыть карточку, если найдено одно дело (иначе — перейти к списку)"),
         ("↓ в строке «Найти»", "Перейти к списку дел")]


def native(key):
    from PySide6.QtGui import QKeySequence
    return QKeySequence(key).toString(QKeySequence.NativeText) if "…" not in key and " " not in key else key


def with_key(tip, key):
    """Подсказка с сочетанием клавиш: «Добавить дело (Ctrl+N)»; повторно не добавляется."""
    tip = (tip or "").strip()
    k = native(key)
    if f"({k})" in tip:
        return tip
    if "\n" in tip or len(tip) > 60:
        return f"{tip}\n\nГорячие клавиши: {k}"
    return f"{tip} ({k})"


def bind(owner, key, slot, context=None):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut
    if context is None:
        context = Qt.WindowShortcut
    sc = QShortcut(QKeySequence(key), owner)
    sc.setContext(context)
    sc.activated.connect(slot)
    return sc


def hint(obj, key):
    """Добавить сочетание к подсказке кнопки или действия (подсказка по умолчанию — текст кнопки)."""
    try:
        text = obj.toolTip() or obj.text().replace("&", "")
    except AttributeError:
        return
    obj.setToolTip(with_key(text, key))


def label_map(spec=CASES):
    out = {}
    for key, _slot, labels, _desc in spec:
        for lab in labels:
            out.setdefault(lab, key)
    return out


def hint_tree(root, mapping):
    """Подсказки с сочетаниями для всех кнопок и действий в окне (по подписи кнопки)."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton, QToolBar
    for b in root.findChildren(QAbstractButton):
        key = mapping.get(b.text().replace("&", "").strip())
        if key:
            hint(b, key)
    for tb in root.findChildren(QToolBar):
        for a in tb.actions():
            key = mapping.get(a.text().replace("&", "").strip())
            if key:
                hint(a, key)
                w = tb.widgetForAction(a)
                if w is not None:
                    w.setToolTip(a.toolTip())
    for a in root.findChildren(QAction):
        key = mapping.get(a.text().replace("&", "").strip())
        if key and key not in (a.toolTip() or ""):
            hint(a, key)


def menu_keys(menu, mapping=None):
    """Сочетания справа от пунктов контекстного меню (только показ: клавиши работают и без меню)."""
    from PySide6.QtGui import QKeySequence
    mapping = mapping or label_map()
    for a in menu.actions():
        key = mapping.get(a.text().replace("&", "").strip())
        if key:
            a.setShortcut(QKeySequence(key))
            a.setShortcutVisibleInContextMenu(True)


def help_html():
    def rows(items):
        return "".join(f"<tr><td style='padding:2px 14px 2px 0'><b>{native(k)}</b></td><td>{d}</td></tr>" for k, d in items)
    return ("<h3>Главное окно</h3><table>" + rows(MAIN) + "</table>"
            "<h3>Реестр дел</h3><table>" + rows(TABLE + [(k, d) for k, _s, _l, d in CASES]) + "</table>"
            "<h3>Карточка дела</h3><table>" + rows(CASE_DIALOG) + "</table>"
            "<p style='color:#666'>Клавиши F1–F12 не используются. Сочетание показывается и во всплывающей подсказке "
            "при наведении указателя на кнопку.</p>")


def show_help(parent=None):
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout
    d = QDialog(parent); d.setWindowTitle("Горячие клавиши")
    t = QTextBrowser(); t.setHtml(help_html())
    bb = QDialogButtonBox(QDialogButtonBox.Close); bb.rejected.connect(d.reject)
    lay = QVBoxLayout(d); lay.addWidget(t); lay.addWidget(bb)
    d.resize(620, 720)
    from .ui_windows import show_window
    show_window(d, key=("hotkeys",))
    return d
