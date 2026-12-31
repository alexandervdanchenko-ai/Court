from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget


def create_right_panel():
    right = QWidget()
    rl = QVBoxLayout(right)
    rl.setContentsMargins(0, 0, 0, 0)
    rl.setSpacing(0)
    return right, rl


def configure_money_bar(bar, compact_filters):
    bar.setWordWrap(True)
    if compact_filters:
        bar.setProperty('_courtInfoBounded', True)
    bar.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)


def populate_right_panel(rl, tb, tb2, fl, compact_filters, *, get_money_bar, get_table):
    rl.addWidget(tb)
    rl.addWidget(tb2)
    if compact_filters:
        rl.addWidget(fl)
    else:
        rl.addLayout(fl)
    rl.addWidget(get_money_bar())
    rl.addWidget(get_table(), 1 if compact_filters else 0)
