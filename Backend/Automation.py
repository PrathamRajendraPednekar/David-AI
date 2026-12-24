"""External desktop actions. Each one demands a matching approval from Backend.Safety."""
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from Backend.Config import CALL_TEMPLATES_DIR, get_settings
from Backend.Safety import require_permission

BUILT_IN_APPS = {"notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe",
                 "file explorer": "explorer.exe"}


def apps() -> Dict[str, str]:
    """The only programs that can be started."""
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    built_in = {name: str((system if exe == "explorer.exe" else system / "System32") / exe)
                for name, exe in BUILT_IN_APPS.items()}
    return {**built_in, **get_settings().apps}


def find_contact(query: str) -> Optional[Tuple[str, str]]:
    """Resolve (name, number) locally, so contacts are never sent to an AI provider."""
    for name, number in get_settings().contacts.items():
        if re.search(rf"\b{re.escape(name)}\b", query, re.IGNORECASE):
            return name, number
    match = re.search(r"\+\d[\d\s\-]{6,18}\d", query)
    number = re.sub(r"[\s\-]", "", match.group()) if match else ""
    return (number, number) if number else None


def extract_message(query: str) -> str:
    match = re.search(r"\b(?:that|saying)\b:?\s*(.+)", query, re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else ""


def open_path(path: str) -> None:
    require_permission("open_file", path=path)
    os.startfile(path)


def launch_app(name: str) -> int:
    """Start a listed program without arguments or a shell. Returns its process id."""
    require_permission("launch_app", name=name)
    process = subprocess.Popen([apps()[name]])
    time.sleep(0.5)
    if process.poll() not in (None, 0):
        raise RuntimeError("the program closed with an error")
    return process.pid


def send_whatsapp(number: str, message: str) -> None:
    require_permission("send_message", number=number, message=message)
    import pywhatkit
    pywhatkit.sendwhatmsg_instantly(number, message, wait_time=15, tab_close=True, close_time=3)


def start_whatsapp_call(number: str, video: bool, cancel: threading.Event) -> None:
    require_permission("start_call", number=number, video=video)
    import webbrowser
    import pyautogui

    def pause(seconds):
        if cancel.wait(seconds):
            raise RuntimeError("stopped before the call button was pressed")

    webbrowser.open(f"whatsapp://send?phone={number}")
    pause(6)  # let WhatsApp Desktop open the chat
    call = pyautogui.locateCenterOnScreen(str(CALL_TEMPLATES_DIR / "Call.png"), confidence=0.85)
    if not call:
        raise RuntimeError("the call button was not found on screen")
    pyautogui.moveTo(call.x, call.y, duration=0.3)
    pyautogui.click()
    pause(2)  # dropdown animation

    template = "Video_call.png" if video else "Voice_call.png"
    target = pyautogui.locateCenterOnScreen(str(CALL_TEMPLATES_DIR / template), confidence=0.9)
    # A match on top of the first button is that same button, not the menu entry.
    if not target or (abs(target.x - call.x) < 10 and abs(target.y - call.y) < 10):
        raise RuntimeError("the call menu option was not found on screen")
    pyautogui.moveTo(target.x, target.y, duration=0.5)
    pyautogui.click()
