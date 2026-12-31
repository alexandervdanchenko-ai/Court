def populate_case_toolbar(toolbar, entries, *, make_action, finish_action=None):
    for text, slot, icon in entries:
        if text is None:
            toolbar.addSeparator()
            continue
        a, brand_primary = make_action(text, icon)
        a.setToolTip(text)
        a.triggered.connect(slot)
        toolbar.addAction(a)
        if finish_action is not None:
            finish_action(toolbar, a, icon, brand_primary)
