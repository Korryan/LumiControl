# PyInstaller configuration: one-folder build, no console, no UPX.
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hidden = collect_all("winrt")
datas += [("LICENSE", ".")]        # the GPL has to accompany the program
hidden += collect_submodules("kasa", filter=lambda name: not name.startswith("kasa.cli"))
hidden += ["keyring.backends.Windows", "win32ctypes.core"]

analysis = Analysis(
    ["main.py"], pathex=["src"], datas=datas, binaries=binaries, hiddenimports=hidden,
    excludes=["tkinter", "pytest", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "PySide6.QtOpenGL",
              "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "asyncclick"],
)
UNUSED = ("opengl32sw", "Qt6Qml", "Qt6Quick", "Qt6Pdf", "Qt6VirtualKeyboard", "translations")
analysis.binaries = [b for b in analysis.binaries if not any(u in b[0] for u in UNUSED)]
analysis.datas = [d for d in analysis.datas if "translations" not in d[0]]
exe = EXE(PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name="LumiControl", console=False, upx=False,
          icon="assets/lumicontrol.ico")
COLLECT(exe, analysis.binaries, analysis.datas, name="LumiControl", upx=False)
