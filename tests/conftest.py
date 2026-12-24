"""Every test runs offline: no network, microphone, audio or desktop actions."""
import os
import socket
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest

from Backend import Assistant, Automation, ChatStore, Config, Metrics, ModelRouter, TextToSpeech
from Backend.EventBus import bus


def _no_programs(real):
    class Guarded(real):  # tests start Python and Git themselves; anything else is a mistake
        def __init__(self, args, *rest, **options):
            program = os.path.basename(str(args[0])).lower()
            assert program.startswith(("python", "git")), f"Test tried to start {program}"
            super().__init__(args, *rest, **options)
    return Guarded


@pytest.fixture(autouse=True)
def isolated(tmp_path):
    real_connect = socket.socket.connect

    # Its own patcher: monkeypatch.undo() in a test must never switch the network back on.
    monkeypatch = pytest.MonkeyPatch()

    def local_only(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"Test tried to reach the network: {address}")
        return real_connect(self, address)

    def no_sound(text, on_done=None):
        if on_done:
            on_done()

    monkeypatch.setattr(socket.socket, "connect", local_only)
    monkeypatch.setattr(Assistant, "TextToSpeech", no_sound)
    monkeypatch.setattr(os, "startfile", lambda *a: pytest.fail("opened a file"), raising=False)
    for name in ("pyautogui", "pywhatkit", "speech_recognition"):
        monkeypatch.setitem(sys.modules, name, None)  # importing these raises ImportError

    # Fresh settings: the developer's real .env is never read.
    Config.configure(Config.Settings(
        base_data_dir=tmp_path / "Data", content_dir=tmp_path / "Content AI",
        images_dir=tmp_path / "Images", embeddings_enabled=False))
    monkeypatch.setattr(Config, "ENV_FILE", tmp_path / ".env")
    Assistant._selected.clear()
    Assistant._session_grants.clear()
    Assistant._indexing.clear()
    monkeypatch.setattr(ChatStore, "_active_id", None)
    monkeypatch.setattr(Assistant, "_last_submission", ("", float("-inf")))
    monkeypatch.setattr(Assistant, "_awaiting_permission", None)
    monkeypatch.setattr(ModelRouter, "RETRY_DELAY", 0)
    monkeypatch.setattr(TextToSpeech, "_last_active", float("-inf"))
    monkeypatch.setattr(Assistant, "_failed_task", None)
    monkeypatch.setattr(ChatStore, "_private", None)
    monkeypatch.setattr(Automation.subprocess, "Popen", _no_programs(Automation.subprocess.Popen))
    ModelRouter.reset()
    Metrics.reset()
    Assistant._cancel.clear()
    bus.set_mic(False)
    bus.set_ptt(False)
    bus.busy.clear()
    bus._status = "Available ..."
    while bus.next_command(timeout=0):
        pass
    yield
    monkeypatch.undo()
    TextToSpeech.StopSpeech()


@pytest.fixture
def events():
    seen = []
    unsubscribe = bus.subscribe(lambda *event: seen.append(event))
    yield seen
    unsubscribe()


@pytest.fixture
def replies(events):
    return lambda: [e[2] for e in events if e[:2] == ("message", "assistant")]


@pytest.fixture
def notices(events):
    return lambda: [e[1] for e in events if e[0] == "notice"]
