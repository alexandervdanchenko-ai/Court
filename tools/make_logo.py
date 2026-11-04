"""Пересоздать файлы значков из эмблемы «Da» (courtmon/icons.py, logo_svg):
assets/app.ico (CourtMonitor.exe и установщик; 16-256 px, до 32 px - упрощённый рисунок),
assets/logo_512.png, assets/bot_avatar.png (аватар Telegram-бота, загружается в BotFather вручную),
ios/.../icon-1024.png (значок iPhone: квадрат без скругления и прозрачности - углы скругляет iOS),
courtmon/web_icon.py (значок веб-версии для экрана «Домой», 180 px).

Запуск из корня репозитория: python tools/make_logo.py"""
import base64
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from courtmon.icons import logo_svg  # noqa: E402


def image(svg, size, opaque=False):
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor("#39404B") if opaque else Qt.transparent)
    p = QPainter(img); p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(p, QRectF(0, 0, size, size)); p.end()
    return img.convertToFormat(QImage.Format_RGB32) if opaque else img


def png_bytes(img):
    b = QBuffer(); b.open(QIODevice.WriteOnly); img.save(b, "PNG")
    return bytes(b.data())


def write_ico(path):
    blobs = [(s, png_bytes(image(logo_svg(small=s <= 32), s))) for s in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)]
    off = 6 + 16 * len(blobs); dirs = b""; data = b""
    for s, d in blobs:
        dirs += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(d), off + len(data)); data += d
    path.write_bytes(struct.pack("<HHH", 0, 1, len(blobs)) + dirs + data)


def write_web_icon(path):
    b64 = base64.b64encode(png_bytes(image(logo_svg(square=True), 180, opaque=True))).decode("ascii")
    lines = "\n".join(f'    "{b64[i:i + 112]}"' for i in range(0, len(b64), 112))
    path.write_text('"""Значок веб-версии для экрана «Домой» iPhone (180×180, PNG; эмблема «Da», создан '
                    'tools/make_logo.py)."""\nimport base64\n\n_PNG = (\n' + lines + '\n)\n\n\ndef png():\n'
                    '    return base64.b64decode(_PNG)\n', encoding="utf-8")


def main():
    app = QApplication.instance() or QApplication([])  # noqa: F841
    write_ico(ROOT / "assets" / "app.ico")
    image(logo_svg(), 512).save(str(ROOT / "assets" / "logo_512.png"))
    image(logo_svg(square=True), 640, opaque=True).save(str(ROOT / "assets" / "bot_avatar.png"))
    image(logo_svg(square=True), 1024, opaque=True).save(
        str(ROOT / "ios" / "CourtMobile" / "Assets.xcassets" / "AppIcon.appiconset" / "icon-1024.png"))
    write_web_icon(ROOT / "courtmon" / "web_icon.py")
    print("значки пересозданы")


if __name__ == "__main__":
    main()
