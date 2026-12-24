"""Threads, WebSocket server, Qt interface and process startup."""
import json
import os
import socket
import subprocess
import sys
import threading
import time

import pytest

from Backend import Assistant, TextToSpeech
from Backend.Config import PROJECT_ROOT, configure
from Backend.EventBus import bus


def wait_for(condition, timeout=5, step=lambda: time.sleep(0.02)):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        step()
    return False


@pytest.fixture
def service():
    s = Assistant.AssistantService()
    s.start()
    yield s
    s.stop()


@pytest.fixture
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Worker and listener
def test_submit_does_not_block_and_worker_survives_errors(service, monkeypatch, replies):
    release = threading.Event()

    def slow(query, **_):
        release.wait(5)
        raise RuntimeError("provider exploded")
    monkeypatch.setattr(Assistant, "RealtimeSearchEngine", slow)
    start = time.time()
    Assistant.submit("one")
    Assistant.submit("two")
    assert time.time() - start < 0.2
    release.set()
    assert wait_for(lambda: len(replies()) == 2)
    assert all("something went wrong" in r for r in replies())
    assert wait_for(lambda: bus.status == "Available ...")


def test_missing_voice_support_turns_mic_off(service, notices):
    bus.set_mic(True)  # speech_recognition import is blocked by conftest
    assert wait_for(lambda: notices())
    assert "Voice input needs" in notices()[-1]
    assert not bus.mic_on.is_set() and bus.status == "Available ..."


def test_missing_microphone_is_reported(service, monkeypatch, notices):
    class FakeSR:
        Recognizer = object

        @staticmethod
        def Microphone():
            raise OSError("No Default Input Device Available")
    monkeypatch.setitem(sys.modules, "speech_recognition", FakeSR)
    bus.set_mic(True)
    assert wait_for(lambda: notices())
    assert "No microphone was found" in notices()[-1]


def test_threads_stop():
    s = Assistant.AssistantService()
    s.start()
    threads = list(s._threads)
    s.stop()
    assert not any(t.is_alive() for t in threads)


# Speech
def test_speech_runs_off_thread_and_can_be_replaced(monkeypatch):
    async def fake_synth(text, path):
        pass
    monkeypatch.setattr(TextToSpeech, "_synthesize", fake_synth)
    monkeypatch.setattr(TextToSpeech, "_play", lambda path, cancelled: cancelled.wait(0.5))
    done = []
    start = time.time()
    TextToSpeech.TextToSpeech("first", lambda: done.append("first"))
    TextToSpeech.TextToSpeech("second", lambda: done.append("second"))
    assert time.time() - start < 0.2 and TextToSpeech.IsSpeaking()
    assert wait_for(lambda: done) and done == ["second"]
    assert not TextToSpeech.IsSpeaking()


def test_speech_failure_still_calls_on_done(monkeypatch):
    async def fail(text, path):
        raise OSError("offline")
    monkeypatch.setattr(TextToSpeech, "_synthesize", fail)
    done = threading.Event()
    TextToSpeech.TextToSpeech("hello", done.set)
    assert done.wait(3)


# WebSocket
@pytest.fixture
def server(free_port):
    from Backend.Server import WebSocketServer
    configure(ws_port=free_port, demo_mode=True)
    s = WebSocketServer()
    assert s.start()
    yield s
    s.stop()
    assert not s._thread.is_alive()


def connect(port, **kwargs):
    from websockets.sync.client import connect as ws_connect
    return ws_connect(f"ws://localhost:{port}", **kwargs)


def read_until(ws, kind):
    while True:
        data = json.loads(ws.recv(timeout=5))
        if data["type"] == kind:
            return data


def test_websocket_round_trip(server, service, free_port):
    with connect(free_port, origin="http://tauri.localhost") as ws:
        read_until(ws, "history")
        ws.send(json.dumps({"type": "query", "text": "hello"}))
        assert read_until(ws, "message")["text"].startswith("[DEMO]")
        ws.send(json.dumps({"type": "new_chat"}))
        read_until(ws, "chat_cleared")
        assert len(read_until(ws, "conversations_list")["conversations"]) == 1


def test_websocket_survives_bad_input(server, free_port):
    with connect(free_port) as ws:
        for bad in ("not json", "[]", '{"type":"delete_conversation","id":"../x"}',
                    '{"type":"query","text":"x","attachedFile":"C:/private.png"}'):
            ws.send(bad)
            assert read_until(ws, "error")["message"] == "Invalid request"


def test_websocket_rejects_other_websites(server, free_port):
    from websockets.exceptions import InvalidStatus
    with pytest.raises(InvalidStatus):
        connect(free_port, origin="https://evil.example")


def test_busy_port_does_not_crash(server):
    from Backend.Server import WebSocketServer
    assert WebSocketServer().start() is False


# The PyQt5 interface is tested in test_interface.py.


# Real process startup, from another folder and without any keys
@pytest.mark.parametrize("args", [["--demo"], []])
def test_application_starts_and_exits_cleanly(args, tmp_path, free_port):
    code = (
        "import sys, dataclasses; from pathlib import Path\n"
        f"sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
        "from Backend import Config\n"
        f"Config.configure(Config.Settings(base_data_dir=Path('Data'), ws_port={free_port}))\n"
        "import threading; from PyQt5.QtWidgets import QApplication\n"
        "timer = threading.Timer(3, QApplication.quit); timer.daemon = True; timer.start()\n"
        "reached = []\n"
        "def watch(event, details):\n"
        "    if event == 'socket.getaddrinfo' and details[0] not in ('localhost', '127.0.0.1', None):\n"
        "        reached.append(details[0])\n"
        "    if event == 'socket.connect' and details[1][0] not in ('127.0.0.1', '::1'):\n"
        "        reached.append(details[1])\n"
        "sys.addaudithook(watch)\n"
        "from Backend.Main import main\n"
        f"code = main({args!r})\n"
        "loaded = {'groq', 'google.genai', 'pygame', 'speech_recognition', 'easyocr',\n"
        "          'pyautogui', 'pywhatkit', 'fastembed', 'pypdf', 'PyQt5.QtNetwork'} & set(sys.modules)\n"
        "assert not loaded, loaded\n"
        "assert not reached, reached\n"
        "sys.exit(code)\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=25,
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert result.returncode == 0, result.stderr
    assert "WebSocket server listening" in result.stderr
    assert "Traceback" not in result.stderr
    assert ("DEMO MODE" in result.stderr) == bool(args)
