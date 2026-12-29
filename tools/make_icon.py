"""Create assets/lumicontrol.ico from the vector icon."""
import struct
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from lumicontrol.ui.icons import app_pixmap  # noqa: E402

app = QGuiApplication([])
images = []
for size in (16, 24, 32, 48, 64, 128, 256):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    app_pixmap(size).save(buffer, "PNG")
    images.append((size, bytes(buffer.data())))
offset = 6 + 16 * len(images)
header = struct.pack("<HHH", 0, 1, len(images))
for size, data in images:
    header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
    offset += len(data)
target = root / "assets" / "lumicontrol.ico"
target.parent.mkdir(exist_ok=True)
target.write_bytes(header + b"".join(d for _s, d in images))
