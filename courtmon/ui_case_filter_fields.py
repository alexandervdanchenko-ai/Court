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
