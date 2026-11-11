"""Отдельный коннектор Claude Desktop «consultant» - СПС КонсультантПлюс (CourtMonitor.exe --mcp-consultant).

Работает независимо от окна программы и от коннектора «court-monitor»: Claude Desktop запускает его сам. Источники -
КонсультантПлюс на флешке, КонсультантПлюс онлайн через браузер ego (вход пользователя хранится в профиле ego) и API
КонсультантПлюс; инструменты и их обработчики - в consultant_tools.py (те же, что consultant_* в «court-monitor»).
"""
from .consultant_tools import TOOLS
from .mcp_server import Server, main as _main

SERVER_NAME = "consultant"

INSTRUCTIONS = (
    "СПС КонсультантПлюс юриста: поиск норм в действующей редакции, судебной практики с аннотациями, консультаций и "
    "форм (consultant_search, section - раздел), текст документа или отдельной статьи (consultant_open, "
    "consultant_article), оглавление (consultant_contents). Источники: КонсультантПлюс на флешке (без интернета; окно "
    "КонсультантПлюс на несколько секунд выходит на передний план), КонсультантПлюс онлайн через браузер ego (нужен вход "
    "пользователя в ego, окна на экран не выводит), API. Режим source=auto перебирает их по порядку из настроек. "
    "Перед ссылкой на норму в процессуальном документе сверяй её текст и редакцию через эти инструменты; реквизиты "
    "актов и судебных решений бери только из найденных документов.")

CONSULTANT = Server(SERVER_NAME, "КонсультантПлюс", INSTRUCTIONS, TOOLS)


def main():
    return _main(CONSULTANT)
