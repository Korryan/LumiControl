"""Per-user start with Windows.

A Task Scheduler logon task is preferred because Windows 11 delays programs
from the Run key. If the task cannot be registered without elevation, the Run
key is used. Neither variant needs administrator rights.

Windows remembers the full path, so ``repair`` runs at every start and
corrects it after the application folder was moved.
"""
from __future__ import annotations

import getpass
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

TASK_NAME = "LumiControl"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command() -> tuple[str, str]:
    """Return (program, arguments) used for the automatic start."""
    if getattr(sys, "frozen", False):
        return sys.executable, "--startup"
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    main = Path(__file__).resolve().parents[3] / "main.py"
    return str(pythonw), f'"{main}" --startup'


def task_xml(user: str, program: str, arguments: str) -> str:
    """Task definition: this user's logon, least privilege, normal priority."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId>
    <LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>4</Priority></Settings>
  <Actions Context="Author"><Exec><Command>{escape(program)}</Command>
    <Arguments>{escape(arguments)}</Arguments></Exec></Actions>
</Task>"""


def _schtasks(*args: str) -> bool:
    result = subprocess.run(["schtasks", *args], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                            timeout=20, check=False)
    return result.returncode == 0


def enable() -> str:
    """Enable the automatic start; returns ``"task"`` or ``"run"``."""
    program, arguments = launch_command()
    user = f"{os.environ.get('USERDOMAIN', '.')}\\{getpass.getuser()}"
    handle, name = tempfile.mkstemp(suffix=".xml")
    os.close(handle)
    try:
        Path(name).write_text(task_xml(user, program, arguments), encoding="utf-16")
        if _schtasks("/Create", "/TN", TASK_NAME, "/XML", name, "/F"):
            _delete_run_value()
            return "task"
    finally:
        os.unlink(name)
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, TASK_NAME, 0, winreg.REG_SZ, f'"{program}" {arguments}')
    return "run"


def registered() -> tuple[str, str] | None:
    """(program, arguments) Windows will really start, or None."""
    result = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/XML"], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=20, check=False)
    if result.returncode == 0:
        return parse_task(result.stdout.decode("oem", "replace"))
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value = str(winreg.QueryValueEx(key, TASK_NAME)[0])
    except OSError:
        return None
    program, _, arguments = value.removeprefix('"').partition('" ')
    return program, arguments


def parse_task(xml: str) -> tuple[str, str] | None:
    try:
        root = ElementTree.fromstring(xml[xml.index("<Task"):])
    except (ValueError, ElementTree.ParseError):
        return None
    texts = {e.tag.rpartition("}")[2]: e.text or "" for e in root.iter()}
    return texts.get("Command", ""), texts.get("Arguments", "")


def repair() -> bool:
    """Register again if the entry is missing or points elsewhere. Call only when the user wants the start."""
    if registered() == launch_command():
        return False
    enable()
    return True


def disable() -> None:
    if _schtasks("/Query", "/TN", TASK_NAME):
        _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    _delete_run_value()


def _delete_run_value() -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, TASK_NAME)
    except FileNotFoundError:
        pass
