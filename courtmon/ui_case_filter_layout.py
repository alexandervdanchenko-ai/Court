def build_case_filter_bar(filter_edit, cat, state_f, sort_f, group_f):
    sort_f.setMinimumWidth(max(
        sort_f.fontMetrics().horizontalAdvance(sort_f.itemText(i))
        for i in range(sort_f.count())
    ) + 36)
    from .ui_responsive_filters import ResponsiveFilterBar
    fl = ResponsiveFilterBar((("Найти:", filter_edit), ("Категория:", cat),
                              ("Показать:", state_f), ("Порядок:", sort_f),
                              ("Группировать:", group_f)))
    return fl
