import logging
import re
import subprocess

import pytest

from Backend import Assistant, Automation, ChatStore, Safety
from Backend import RealtimeSearchEngine as ai
from Backend.Config import PROJECT_ROOT, configure, load_settings, parse_contacts
from Backend.Logger import RedactingFormatter


# Configuration
def test_empty_example_env_gives_defaults(monkeypatch):
    for line in (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            assert value == "", f"{name} must be an empty placeholder"
            monkeypatch.delenv(name, raising=False)
    s = load_settings(PROJECT_ROOT / ".env.example")
    assert (s.username, s.assistant_name, s.ws_port, s.demo_mode) == ("User", "David", 8765, False)
    assert s.secrets == []


def test_legacy_names_and_windows_username(tmp_path, monkeypatch):
    for name in ("GROQ_API_KEY", "ASSISTANT_NAME", "DAVID_USERNAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERNAME", "windows-login")
    env = tmp_path / ".env"
    env.write_text("GroqAPIKey=k1\nAssistantname=Jarvis\n")
    s = load_settings(env)
    assert (s.groq_api_key, s.assistant_name, s.username) == ("k1", "Jarvis", "User")
    assert "k1" not in repr(s)


def test_contacts_parser_skips_invalid():
    assert parse_contacts("Mom: +1 555-010-0000, bad:123, :+15550100001") == {"mom": "+15550100000"}


def test_logs_redact_secrets():
    configure(groq_api_key="sekret-key", contacts={"mom": "+15550100000"})
    record = logging.LogRecord("x", 20, "", 0, "k=sekret-key n=+15550100000", (), None)
    text = RedactingFormatter("%(message)s").format(record)
    assert text == "k=[REDACTED] n=[REDACTED]"


def test_no_secrets_or_machine_paths_in_source():
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=PROJECT_ROOT,
                           capture_output=True, text=True, check=True).stdout.splitlines()
    pattern = re.compile(r"AIza[\w-]{30}|gsk_\w{20}|\+91\d{10}|[A-Za-z]:[\\/]+Users[\\/]")
    for name in files:
        path = PROJECT_ROOT / name
        if path.suffix in (".py", ".md", ".txt", ".ts", ".tsx", ".example") and path.exists():
            assert not pattern.search(path.read_text(encoding="utf-8")), name


# Intent routing
@pytest.mark.parametrize("query,intent", [
    ("Generate an image of a cat", "image"),
    ("write a leave application", "content"),
    ("make a video call to Alex", "call"),
    ("Send a message to Alex saying hi", "message"),
    ("typically, birds fly south", "chat"),       # contains "call"
    ("explain recalled products", "chat"),
    ("what is whatsapp", "chat"),
    ("hello", "chat"),
])
def test_classify(query, intent):
    assert Assistant.classify(query) == intent


@pytest.mark.parametrize("query,name", [
    ("write a sick leave application", "leave_application.txt"),
    ("make a diet routine", "diet_routine.txt"),
    ("write an emial to my boss", "email.txt"),
])
def test_content_filename(query, name):
    assert Assistant.content_filename(query) == name


def test_recipient_needs_whole_word_match():
    configure(contacts={"me": "+15550100000"})
    assert Automation.find_contact("send a message to someone") is None
    assert Automation.find_contact("send a note to me") == ("me", "+15550100000")


# Safety
def test_every_automation_function_is_gated():
    import threading
    for action in (lambda: Automation.open_path("x"), lambda: Automation.launch_app("notepad"),
                   lambda: Automation.send_whatsapp("+15550100000", "hi"),
                   lambda: Automation.start_whatsapp_call("+15550100000", False, threading.Event())):
        with pytest.raises(Safety.ActionBlocked):
            action()


# AI providers
def test_missing_keys_give_clear_message(replies):
    Assistant.RunMainExecution("hello")
    assert "No AI provider is configured" in replies()[-1]


def test_search_error_never_leaks_key(monkeypatch, caplog):
    configure(serp_api_key="sekret")

    def fail(*a, **k):
        raise ai.requests.ConnectionError("https://serpapi.com/?api_key=sekret")
    monkeypatch.setattr(ai.requests, "get", fail)
    assert ai.SerpApiSearch("news") == ""
    assert "sekret" not in caplog.text


def test_generated_image_path_is_safe(monkeypatch, tmp_path):
    from Backend import ImageGeneration

    class Response:
        headers, content = {"Content-Type": "image/png"}, b"png"
        def raise_for_status(self): pass
    monkeypatch.setattr(ImageGeneration.requests, "get", lambda *a, **k: Response())
    path = ImageGeneration.GenerateImages("../../evil: a/b?")
    assert path.parent == tmp_path / "Images" and path.read_bytes() == b"png"


# Demo mode
@pytest.mark.parametrize("query,image", [
    ("hello", None), ("call mom", None), ("write an essay", None),
    ("generate an image of a cat", None), ("read this", "photo.png")])
def test_demo_is_labelled_and_isolated(query, image, replies, tmp_path):
    configure(demo_mode=True, groq_api_key="real", contacts={"mom": "+15550100000"})
    Assistant.RunMainExecution(query, image)
    assert replies()[-1].startswith("[DEMO] Simulated")
    assert (tmp_path / "Data" / "demo" / "ChatLog.json").exists()
    assert not (tmp_path / "Data" / "ChatLog.json").exists()
    assert not (tmp_path / "Content AI").exists()


# Uploads and chat storage
def test_only_uploaded_images_are_deleted(tmp_path):
    configure(demo_mode=True)
    from Backend.Config import get_settings
    uploads = get_settings().uploads_dir
    uploads.mkdir(parents=True)
    mine, uploaded = tmp_path / "mine.png", uploads / "a.png"
    mine.touch(), uploaded.touch()
    Assistant.RunMainExecution("x", str(mine))
    Assistant.RunMainExecution("x", str(uploaded))
    assert mine.exists() and not uploaded.exists()


def test_conversation_lifecycle():
    ChatStore.append("user", "first question here")
    ChatStore.archive_current()
    convo = ChatStore.list_conversations()[0]["id"]
    ChatStore.rename(convo, "Renamed")
    ChatStore.append("assistant", "answer")
    ChatStore.archive_current()
    listed = ChatStore.list_conversations()
    assert [(c["title"], c["messageCount"]) for c in listed] == [("Renamed", 2)]
    ChatStore.clear()
    assert ChatStore.get_messages() == []
    assert len(ChatStore.load(convo)) == 2
    assert ChatStore.delete(convo) is True


def test_conversation_id_cannot_escape_folder():
    for bad in ("../ChatLog", "..\\x", "", None, 5):
        with pytest.raises(ValueError):
            ChatStore.delete(bad)


def test_corrupt_chatlog_is_backed_up(tmp_path):
    (tmp_path / "Data").mkdir()
    (tmp_path / "Data" / "ChatLog.json").write_text("{broken")
    ChatStore.append("user", "hi")
    assert len(ChatStore.get_messages()) == 1
    assert list((tmp_path / "Data").glob("ChatLog.corrupt-*.json"))
