def init_search(widget):
    widget.setPlaceholderText("доверитель, номер, УИД, суд, стороны…")


def init_category(widget, choices):
    widget.addItem("Все категории")
    widget.addItems(choices)


def init_state(widget, choices):
    for key, label in choices:
        widget.addItem(label, key)
    widget.setToolTip("Какие дела показывать: рассмотренные и завершённые дела можно скрыть, "
                            "а неактуальные — перенести в архив (кнопка «В архив»)")


def init_sort(widget, choices):
    for key, label, _c, _o in choices:
        widget.addItem(label, key)
    widget.setToolTip("Порядок строк; также можно щёлкнуть по заголовку любого столбца")


def init_group(widget, choices):
    for key, label in choices:
        widget.addItem(label, key)
    widget.setToolTip("Группировка строк: по доверителям или по группам дел, созданным вами "
                            "(правая кнопка мыши на деле — «Добавить в группу»). Щелчок по заголовку группы "
                            "сворачивает и разворачивает её.")


def bind_search(widget, get_callback):
    init_search(widget)
    widget.textChanged.connect(get_callback())


def bind_category(widget, choices, get_callback):
    init_category(widget, choices)
    widget.currentIndexChanged.connect(get_callback())


def bind_state(widget, choices, read_setting, get_callback):
    init_state(widget, choices)
    i = widget.findData(read_setting('cases_state_filter') or 'active')
    widget.setCurrentIndex(max(0, i))
    widget.currentIndexChanged.connect(get_callback())


def bind_sort(widget, choices, get_callback):
    init_sort(widget, choices)
    widget.currentIndexChanged.connect(get_callback())


def bind_group(widget, choices, read_setting, get_callback):
    init_group(widget, choices)
    widget.setCurrentIndex(max(0, widget.findData(read_setting('cases_group_mode') or 'none')))
    widget.currentIndexChanged.connect(get_callback())
