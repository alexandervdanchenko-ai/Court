from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget


def create_case_table(labels):
    return QTableWidget(0, len(labels))


def configure_case_header(table, labels, *, get_header_menu, is_branded):
    table.setHorizontalHeaderLabels(labels)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setSortingEnabled(True)
    hdr = table.horizontalHeader()
    hdr.setSectionsMovable(True)
    hdr.setSectionResizeMode(QHeaderView.Interactive)
    hdr.setContextMenuPolicy(Qt.CustomContextMenu)
    hdr.customContextMenuRequested.connect(get_header_menu())
    hdr.setToolTip("Щелчок — сортировка; перетаскивание — порядок столбцов; правая кнопка — выбор столбцов")
    table.verticalHeader().setVisible(False)
    if is_branded():
        table.verticalHeader().setDefaultSectionSize(32)
        hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return hdr


def configure_case_columns(table, columns, *, get_edit_case, get_cell_clicked, get_table_menu):
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    table.horizontalHeader().setStretchLastSection(True)
    table.doubleClicked.connect(get_edit_case())
    table.cellClicked.connect(get_cell_clicked())
    table.setContextMenuPolicy(Qt.CustomContextMenu)
    table.customContextMenuRequested.connect(get_table_menu())
    for i, col in enumerate(columns):
        table.setColumnWidth(i, col[3])
        table.setColumnHidden(i, not col[2])
