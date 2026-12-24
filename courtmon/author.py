"""Legal attribution for settings and distributable product copyright metadata.

Official support and cooperation contacts are intentionally not invented or embedded.
"""

AUTHOR = "Александр Васильевич Данченко"
AUTHOR_SHORT = "А.В. Данченко"
COMPANY = "Агентство «Данченко и Партнеры»"
YEAR = "2026"
BRAND_TITLE = "Судебный мониторинг – календарь юриста"
PRODUCT = f"CourtMonitor - {BRAND_TITLE}"

CREDIT = f"Разработка: {AUTHOR_SHORT}, {COMPANY}"
COPYRIGHT = f"© {YEAR} {AUTHOR}, {COMPANY}. Все права защищены."
SUPPORT_NOTICE = "Официальный адрес технической поддержки пока не опубликован."
COOPERATION_NOTICE = "Официальный адрес для сотрудничества пока не опубликован."


def about_html(version="", link_color=""):
    """Legal information for Settings; retain link_color for source compatibility."""
    ver = f"Версия {version}<br>" if version else ""
    return (f"<p style='font-size:15px'><b>{BRAND_TITLE}</b> (CourtMonitor)</p>"
            f"<p>{ver}Программа для юристов: реестр судебных дел, автоматическая проверка сайтов судов, "
            "судебные акты в папках дел, заседания, сроки и уведомления в Telegram.</p>"
            f"<p><b>Разработчик и правообладатель</b><br>{AUTHOR}<br>{COMPANY}</p>"
            f"<p style='font-size:12px'>{COPYRIGHT}<br>Копирование, распространение и изменение программы "
            "без письменного согласия правообладателя не допускаются.</p>")


def version_info(version, build=0):
    """Файл свойств исполняемого файла для PyInstaller (--version-file): в Windows «Свойства» → «Подробно»
    показывают производителя, авторские права и название продукта."""
    parts = [int(x) for x in (version.split(".") + ["0", "0", "0"])[:3]] + [int(build or 0)]
    t = tuple(parts)
    fields = {
        "CompanyName": COMPANY, "FileDescription": BRAND_TITLE, "FileVersion": version,
        "InternalName": "CourtMonitor", "LegalCopyright": COPYRIGHT, "OriginalFilename": "CourtMonitor.exe",
        "ProductName": PRODUCT, "ProductVersion": version,
        "Comments": BRAND_TITLE,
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
