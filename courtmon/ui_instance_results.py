"""Понятные результаты адресного поиска: отсутствие совпадений не равно полной проверке."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox


def show_instance_results(parent, found, errors):
    """Показывает полную диагностику, возвращает True только при согласии добавить найденное."""
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("Поиск в других инстанциях")
    dialog.setTextFormat(Qt.PlainText)
    errors = [str(error) for error in errors]
    entries = [f"• {card.number} — {court['name']} ({card.title})" for court, _url, card in found]
    details = []
    if entries:
        details.append("Все найденные карточки:\n" + "\n".join(entries))
    if errors:
        details.append("Не удалось проверить:\n" + "\n".join(errors))
    if details:
        dialog.setDetailedText("\n\n".join(details))

    if not entries:
        dialog.setIcon(QMessageBox.Warning if errors else QMessageBox.Information)
        if errors:
            dialog.setText("Поиск завершён не полностью.")
            dialog.setInformativeText(
                "В доступных источниках новых карточек не обнаружено. "
                "Отсутствие других инстанций не подтверждено. "
                "Откройте подробности, чтобы увидеть непроверенные источники.")
        else:
            dialog.setText("В проверенных источниках новых карточек не обнаружено.")
        dialog.setStandardButtons(QMessageBox.Ok)
        dialog.exec()
        return False

    dialog.setIcon(QMessageBox.Warning if errors else QMessageBox.Question)
    dialog.setText(f"Найдено карточек: {len(entries)}."
                   + (" Поиск завершён не полностью." if errors else ""))
    preview = "\n".join(entries[:5])
    if len(entries) > 5:
        preview += f"\nЕщё {len(entries) - 5} — в подробностях."
    if errors:
        preview += f"\nНепроверенные источники ({len(errors)}) — в подробностях."
    dialog.setInformativeText(preview + "\n\nДобавить все найденные карточки в мониторинг (в ту же цепочку)?")
    dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    dialog.setDefaultButton(QMessageBox.No)
    return dialog.exec() == QMessageBox.Yes

