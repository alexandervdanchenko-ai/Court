"""Правообладатель и разработчик программы: единый источник для окна «О программе», фирменной полосы,
свойств файла CourtMonitor.exe, установщика, Telegram-бота, веб-версии и выгрузок в Excel.

Программа распространяется под именем разработчика: где бы ни оказалась копия, по ней видно, чья это разработка
и как связаться для приобретения или поддержки."""

AUTHOR = "Александр Васильевич Данченко"
AUTHOR_SHORT = "А.В. Данченко"
COMPANY = "Агентство «Данченко и Партнеры»"
PHONE = ""  # No approved public support phone yet.
EMAIL = ""  # Legacy alias; no private address in distributable code.
SUPPORT_EMAIL = ""
COOPERATION_EMAIL = ""
YEAR = "2026"
PRODUCT = "CourtMonitor - Мониторинг судебных дел"

CREDIT = f"Разработка: {AUTHOR_SHORT}, {COMPANY}"
COPYRIGHT = f"© {YEAR} {AUTHOR}, {COMPANY}. Все права защищены."
CONTACTS = "Адрес поддержки будет добавлен"


def about_html(version="", link_color=""):
    """Текст окна «О программе» (Qt rich text); link_color - цвет ссылки под оформление."""
    ver = f"Версия {version}<br>" if version else ""
    # link_color retained for backward-compatible callers; no unapproved links.
    from .product_scope import commercial, display_name
    title = f"<b>{display_name()}</b>" if commercial() else "<b>Мониторинг судебных дел</b> (CourtMonitor)"
    return (f"<p style='font-size:15px'>{title}</p>"
            f"<p>{ver}Программа для юристов: реестр судебных дел, автоматическая проверка сайтов судов, "
            "судебные акты в папках дел, заседания, сроки и уведомления в Telegram.</p>"
            f"<p><b>Разработчик и правообладатель</b><br>{AUTHOR}<br>{COMPANY}</p>"
            "<p><b>Поддержка и сотрудничество</b><br>Адрес поддержки будет добавлен.<br>"
            "Адрес для сотрудничества будет добавлен.</p>"
            f"<p style='font-size:12px'>{COPYRIGHT}<br>Копирование, распространение и изменение программы "
            "без письменного согласия правообладателя не допускаются.</p>")


def version_info(version, build=0):
    """Файл свойств исполняемого файла для PyInstaller (--version-file): в Windows «Свойства» → «Подробно»
    показывают производителя, авторские права и название продукта."""
    parts = [int(x) for x in (version.split(".") + ["0", "0", "0"])[:3]] + [int(build or 0)]
    t = tuple(parts)
    from .product_scope import commercial, display_name
    fields = {
        "CompanyName": COMPANY, "FileDescription": display_name(), "FileVersion": version,
        "InternalName": "CourtMonitor", "LegalCopyright": COPYRIGHT, "OriginalFilename": "CourtMonitor.exe",
        "ProductName": display_name() if commercial() else PRODUCT, "ProductVersion": version,
        "Comments": f"Разработчик: {AUTHOR}.",
    }
    strings = ",\n".join(f"            StringStruct({k!r}, {v!r})" for k, v in fields.items())
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
                    date=(0, 0)),
  kids=[
    StringFileInfo([
        StringTable('041904B0', [
{strings}
        ])
    ]),
    VarFileInfo([VarStruct('Translation', [0x0419, 1200])])
  ]
)
"""


if __name__ == "__main__":      # python -m courtmon.author <номер сборки> - файл свойств для сборки .exe
    import sys
    from pathlib import Path
    from . import __version__
    Path("version_info.txt").write_text(version_info(__version__, sys.argv[1] if len(sys.argv) > 1 else 0),
                                        encoding="utf-8")
