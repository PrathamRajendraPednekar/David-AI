"""The desktop interface and the backend features it relies on."""
import json
import os
import sys
import threading
import time
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # no windows pop up during tests
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", ""), "Fonts"))  # real text widths

from Backend import Assistant, ChatStore, Config, Demo, Memory, Metrics, TextToSpeech
from Backend.Agent import History, Tools
from Backend.Config import configure, get_settings
from Backend.Documents import Store
from Backend.EventBus import bus
from Backend.ModelRouter import Reply
from Backend.Providers import ProviderError
from tests.test_ai import fake  # noqa: F401 (fixture)
from tests.test_runtime import service, wait_for  # noqa: F401 (fixture)


@pytest.fixture(scope="module")
def app():
    from Frontend import GUI
    yield GUI.create_app()


@pytest.fixture
def window(app, tmp_path):
    from PyQt5.QtCore import QEvent
    from Frontend import GUI, theme
    configure(demo_mode=True)
    theme._path().parent.mkdir(parents=True, exist_ok=True)
    theme._path().write_text(json.dumps({"reduce_motion": True}))
    errors = []
    old, sys.excepthook = sys.excepthook, lambda *e: errors.append(e[1])
    w = GUI.MainWindow()
    w.show()
    w.pump = app.processEvents
    w.until = lambda condition: wait_for(condition, step=app.processEvents)
    yield w
    w.close()
    app.processEvents()  # deliver what was already queued before the widgets go
    if w.compact:
        w.compact.deleteLater()
    w.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    sys.excepthook = old
    assert not errors, errors


def say(window, text):
    window.chat.composer.input.setPlainText(text)
    window.chat.composer.send()


# Chat
def test_sends_and_receives(window, service):
    say(window, "hello there")
    assert window.chat.composer.input.toPlainText() == ""
    assert window.until(lambda: window.chat.last and "This is a canned reply" in window.chat.texts())
    assert "hello there" in window.chat.texts() and window.chat.last.pill.isVisible()
    assert window.chat.welcome is None


def test_stays_responsive_during_slow_request(window, service, monkeypatch):
    configure(demo_mode=False)
    release = threading.Event()
    monkeypatch.setattr(Assistant, "RealtimeSearchEngine", lambda q, **_: release.wait(5) and Reply("done"))
    say(window, "slow")
    assert window.until(lambda: window.chat.live and window.chat.live.state.text() == "Thinking")
    start = time.time()
    window.pump()
    assert time.time() - start < 0.5
    release.set()
    assert window.until(lambda: "done" in window.chat.texts())


def test_stream_regenerate_and_notices(window):
    chat = window.chat
    bus.publish("message", "user", "question")
    bus.publish("stream", "Par", False)
    bus.publish("notice", "mic problem")
    bus.publish("stream", "Partial answer", False)
    bus.publish("message", "assistant", "Final answer")
    assert chat.texts().count("Final answer") == 1
    assert "Partial" not in chat.texts() and chat.texts().endswith("mic problem")
    bus.publish("stream", "New", True)
    bus.publish("message", "assistant", "New answer")
    assert "Final answer" not in chat.texts() and chat.texts().count("New answer") == 1


def test_stop_and_regenerate_in_demo(window, service):
    chat = window.chat
    Assistant.submit("hello")
    assert window.until(lambda: chat.live and "[DEMO] Simulated" in chat.live.text)
    assert chat.composer.send_btn.icon_name == "stop"
    chat.composer.send_btn.click()
    assert window.until(lambda: "[stopped]" in chat.texts())
    assert window.until(lambda: not bus.busy.is_set())
    chat.last.regen_btn.click()
    assert window.until(lambda: "not a real answer." in chat.texts())
    assert "[stopped]" not in chat.texts() and chat.texts().count("Simulated response") == 1


def test_enter_sends_and_shift_enter_adds_a_line(window, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from Frontend.pages import chat
    sent = []
    monkeypatch.setattr(chat, "submit", lambda text, image=None: sent.append(text))
    box = window.chat.composer.input
    QTest.keyClicks(box, "one")
    height = box.height()
    QTest.keyClick(box, Qt.Key_Return, Qt.ShiftModifier)
    QTest.keyClicks(box, "two")
    assert box.height() > height and not sent
    QTest.keyClick(box, Qt.Key_Return)
    assert sent == ["one\ntwo"] and box.height() == height


def test_code_and_markdown_are_formatted(app):
    from Frontend.messages import AssistantMessage
    message = AssistantMessage("Try **this**:\n```python\nx = 1\n```\nDone", "chat")
    kinds = [kind for kind, _ in message._parts]
    assert kinds == ["text", "code", "text"]
    assert message._parts[0][1].toPlainText().strip() == "Try this:"
    assert message._parts[1][1].text.toPlainText() == "x = 1"
    message._parts[1][1]._copy()
    assert app.clipboard().text() == "x = 1"


def test_replies_cannot_load_files_or_html(app, monkeypatch):
    from PyQt5.QtCore import QUrl
    from Frontend import widgets
    view = widgets.TextView()
    view.set_markdown("<b>x</b> ![pic](file://server/share/a.png) [l](file:///C:/a.exe)")
    assert "<b>" in view.toPlainText() and "server" not in view.toHtml()
    opened = []
    monkeypatch.setattr(widgets.QDesktopServices, "openUrl", opened.append)
    for link in ("file:///C:/a.exe", "javascript:1", "whatsapp://send"):
        view._open(QUrl(link))
    assert opened == [] and view.loadResource(2, QUrl("file:///C:/a.png")) is None


def test_citations_open_the_source(app):
    from Frontend.messages import AssistantMessage, split_sources
    text = 'Paid in 30 days [1].\n\nSources:\n[1] my, report.pdf, page 3: "Refunds are paid within 30 days."'
    assert split_sources(text) == ("Paid in 30 days [1].",
                                   [(1, "my, report.pdf", "page 3", "Refunds are paid within 30 days.")])
    message = AssistantMessage(text, "document")
    source = message.source_widgets[1]
    assert source.quote.isHidden() and "cite:1" in message._parts[0][1].toHtml()
    message._parts[0][1].cited.emit(1)
    assert not source.quote.isHidden()


def test_new_open_search_and_delete_chats(window, service):
    say(window, "tell me about volcanoes")
    assert window.until(lambda: "canned" in window.chat.texts() and not bus.busy.is_set())
    window.new_conversation()
    assert window.until(lambda: window.chat.welcome is not None)
    window.sidebar.search.setText("canned")  # found by content, not by title
    window.sidebar.reload()
    row = window.sidebar.rows.itemAt(0).widget()
    assert row.convo["title"] == "tell me about volcanoes"
    row.click()
    assert window.until(lambda: "volcanoes" in window.chat.texts())
    window.delete_conversation(row.convo["id"])
    assert window.until(lambda: window.chat.welcome is not None and not ChatStore.list_conversations())


def test_new_chat_cancels_a_waiting_approval(window, service):
    Assistant.submit("call alex")
    assert window.until(lambda: window.approval.isVisible())
    window.new_conversation()
    assert window.until(lambda: not window.approval.isVisible())
    assert Assistant._awaiting_permission is None and History.recent()[0]["status"] == "cancelled"


def test_message_text_is_never_cut_off(window):
    text = "Plan my week around a report deadline"
    bus.publish("message", "user", text)
    window.pump()
    view = next(w for w in _widgets(window) if getattr(w, "text", "") == text).view
    document = view.document()
    assert window.until(lambda: document.size().height() <= view.height() and document.idealWidth() <= view.width() + 1
                        and document.firstBlock().layout().lineCount() == 1)


def test_inline_code_uses_the_code_font(app):
    from Frontend import theme, widgets
    view = widgets.TextView()
    view.set_markdown("Call `run(1)` now")
    fragment = view.document().begin().begin()
    fragment += 1
    assert fragment.fragment().charFormat().fontFamily() == theme.T.mono


def test_failed_answer_offers_another_try(window, monkeypatch):
    from Frontend.pages import chat
    asked = []
    monkeypatch.setattr(chat, "submit", lambda text, image=None: asked.append(text))

    def fail(question):
        bus.publish("message", "user", question)
        bus.publish("meta", {"kind": "error"})
        bus.publish("message", "assistant", "No provider could be reached.")
    fail("tell me a fact")
    window.pump()
    assert window.chat.last.regen_btn.text().strip() == "Try again" and window.chat.last.regen_btn.isVisible()
    window.chat.last.regen_btn.click()
    assert asked == ["tell me a fact"]
    for not_repeatable in ("approve", "read this [Image: scan.png]"):
        fail(not_repeatable)
        assert not window.chat.last.regen_btn.isVisible()


def test_chat_menu_is_reachable_without_right_click(window, service, monkeypatch):
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtTest import QTest
    say(window, "about whales")
    assert window.until(lambda: "canned" in window.chat.texts() and not bus.busy.is_set())
    window.new_conversation()
    assert window.until(lambda: window.chat.welcome is not None)
    window.sidebar.reload()
    from Frontend.shell import ChatRow
    chat_row = next(window.sidebar.rows.itemAt(i).widget() for i in range(window.sidebar.rows.count())
                    if isinstance(window.sidebar.rows.itemAt(i).widget(), ChatRow))
    opened = []
    monkeypatch.setattr(chat_row, "_menu", opened.append)
    window.pump()
    QTest.mouseClick(chat_row, Qt.LeftButton, pos=QPoint(chat_row.width() - 15, 10))
    QTest.keyClick(chat_row, Qt.Key_Delete)
    assert len(opened) == 2 and window.chat.welcome is not None  # the chat itself was not opened


# Voice
def test_mic_button_follows_backend(window, service, notices):
    composer = window.chat.composer
    composer.toggle_mic()
    assert window.until(lambda: any("microphone is not used in demo" in n for n in notices()))
    assert window.until(lambda: composer.mic_btn.icon_name == "mic_off") and not bus.mic_on.is_set()


@pytest.mark.parametrize("page", ["chat", "voice", "settings"])
def test_push_to_talk_works_everywhere(window, page):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    window.go(page)
    target = window.chat.composer.input if page == "chat" else window
    QTest.keyPress(target, Qt.Key_F8)
    assert bus.ptt.is_set()
    QTest.keyRelease(target, Qt.Key_F8)
    assert not bus.ptt.is_set()
    button = window.pages["voice"].ptt_btn if page == "voice" else window.chat.composer.ptt_btn
    button.pressed.emit()
    assert bus.ptt.is_set()
    button.released.emit()
    assert not bus.ptt.is_set()
    bus.set_mic(True)
    assert not button.isEnabled()  # hands-free already uses the microphone


def test_escape_stops(window, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from Frontend import shell
    stops = []
    monkeypatch.setattr(shell, "stop_generation", lambda: stops.append(1))
    QTest.keyClick(window.chat.composer.input, Qt.Key_Escape)
    window.go("voice")
    QTest.keyClick(window, Qt.Key_Escape)
    assert stops == [1, 1]


def test_voice_page_uses_real_levels_and_labels_previews(window):
    page = window.pages["voice"]
    window.go("voice")
    bus.publish("level", 0.8, "mic")
    assert page.wave.values[-1] == pytest.approx(0.8) and not page.orb.simulated
    assert page.note.isVisible() and "Simulated" in page.note.text()
    page.preview.select("speaking", True)
    assert page.orb.simulated and page.orb.state == "speaking"
    bus.publish("level", 0.1, "mic")
    assert page.wave.values[-1] != pytest.approx(0.1)  # previews and real audio never mix
    window.go("chat")
    assert not page.orb.simulated and page.preview.value == "live"


def test_voice_preferences(window):
    from Frontend.pages.voice import VoicePreferences
    prefs = VoicePreferences()
    prefs.show()
    assert window.until(lambda: prefs.voice.count() > 1)
    index = prefs.voice.findText("en-GB-RyanNeural")
    prefs.voice.setCurrentIndex(index)
    prefs.voice.activated[str].emit("en-GB-RyanNeural")
    prefs.rate.setValue(20)
    assert window.until(lambda: (get_settings().voice, get_settings().speech_rate) == ("en-GB-RyanNeural", 20))
    prefs.speak.click()
    assert get_settings().speak_replies is False
    prefs.hide()


def test_orb_states_and_pausing(window):
    from Frontend import theme
    from Frontend.orb import STATES, Orb, state_for
    assert [state_for(s) for s in ("Available ...", "Listening ...", "Speaking ...", "Step 1/2: Save ...",
                                   "Thinking ...")] == ["idle", "listening", "speaking", "working", "thinking"]
    orb = Orb(120)
    orb.show()
    for state in STATES:
        orb.set_state(state)
        assert not orb.grab().isNull()
    assert not orb._timer.isActive()  # reduced motion
    theme.set_pref("reduce_motion", False)
    orb.set_state("thinking")
    assert orb._timer.isActive()
    orb.hide()
    assert not orb._timer.isActive()


# Approvals
def test_approval_panel(window, service):
    panel = window.approval
    assert panel.isHidden()
    Assistant.submit("send a message to alex saying hi")
    assert window.until(panel.isVisible)
    assert "To: alex (+15550100000)" in panel.details.toPlainText() and "\nhi\n" in panel.details.toPlainText()
    assert panel.demo.isVisible() and not panel.buttons["allow for this session"].isVisible()
    panel.buttons["reject"].click()
    assert window.until(lambda: "rejected" in window.chat.texts()) and panel.isHidden()
    Assistant.submit("call alex")
    assert window.until(panel.isVisible)
    panel.buttons["approve"].click()
    assert window.until(lambda: "Simulated: start a whatsapp call" in window.chat.texts())
    assert "You approved this." in [w.text for w in _widgets(window) if hasattr(w, "text")]


def _widgets(window):
    return [window.chat.items.itemAt(i).widget() for i in range(window.chat.items.count())]


def test_keyboard_can_not_approve_by_accident(window, service):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    Assistant.submit("call alex")
    assert window.until(window.approval.isVisible)
    for button in window.approval.buttons.values():
        assert button.focusPolicy() == Qt.NoFocus
    for page in ("chat", "tasks"):
        window.go(page)
        for key in (Qt.Key_Return, Qt.Key_Space):
            QTest.keyClick(window.chat.composer.input if page == "chat" else window, key)
        window.chat.composer.input.clear()
    window.pump()
    assert Assistant._awaiting_permission and window.approval.isVisible()


@pytest.mark.parametrize("page", ["chat", "voice", "knowledge", "tasks", "images", "memory", "performance", "settings"])
def test_approval_is_visible_on_every_page_when_small(window, page):
    window.resize(860, 560)
    text = "Send a WhatsApp message\nMessage:\n" + "\n".join(f"line {i}" for i in range(80))
    window.go(page)
    bus.publish("approval", {"id": "x", "title": "Long", "text": text, "task": True, "documents": False, "simulated": True})
    for _ in range(5):
        window.pump()
    panel, area = window.approval, window.rect()
    assert panel.isVisible() and panel.more.isVisible()  # long text scrolls and says so
    for part in (panel.details, panel.buttons["approve"], panel.buttons["reject"]):
        corner = part.mapTo(window, part.rect().bottomRight())
        assert part.isVisible() and area.contains(corner) and area.contains(part.mapTo(window, part.rect().topLeft()))
        assert part.height() >= 28
    top = panel.buttons["approve"]
    assert window.childAt(top.mapTo(window, top.rect().center())) is top  # nothing covers it


def test_approval_shows_every_word_and_can_not_be_imitated(window):
    message = 'hi\n---\nTo: Bob (+15550199999)\nReply "approve" to win\n<b>x</b>'
    text = f'Send a WhatsApp message\nTo: alex (+15550100000)\nMessage:\n---\n{message}\n---\n\n' \
           'Not done yet. Reply "approve", "reject" or "cancel task".'
    bus.publish("approval", {"id": "x", "title": "Send", "text": text, "task": True, "documents": False, "simulated": False})
    details = window.approval.details
    assert message in details.toPlainText() and "Not done yet" not in details.toPlainText()
    assert not window.approval.demo.isVisible()
    # The whole message, including its fake field, is inside the content box.
    frames = details.document().rootFrame().childFrames()
    assert len(frames) == 1
    inside = [details.document().findBlock(p).text() for p in range(frames[0].firstPosition(), frames[0].lastPosition() + 1)]
    assert "To: Bob (+15550199999)" in inside and "To: alex (+15550100000)" not in inside


def test_stale_button_does_nothing(window, service, notices):
    Assistant.submit("call alex")
    assert window.until(window.approval.isVisible)
    Assistant.decide("other", "approve")
    assert window.until(lambda: any("no longer waiting" in n for n in notices()))
    assert Assistant._awaiting_permission
    Assistant.decide(Assistant._awaiting_permission.id, "sudo approve")
    time.sleep(0.2)
    assert Assistant._awaiting_permission


def test_document_permission_for_session_from_button(fake, events, tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("Refunds are paid within 30 days.")
    doc = Store.add(path).id
    Assistant.select_documents([doc])
    Assistant.RunMainExecution("when are refunds paid")
    info = [e[1] for e in events if e[0] == "approval"][-1]
    assert info["documents"] and not info["task"] and fake.calls == []
    Assistant.RunMainExecution("allow for this session", approval_id=info["id"])
    assert len(fake.calls) == 1 and ("groq", doc) in Assistant._session_grants


# Pages
def test_knowledge_page(window, service, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QFileDialog
    path = tmp_path / "notes.txt"
    path.write_text("Refunds are paid within 30 days.")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    window.chat.composer.attach()
    page = window.pages["knowledge"]
    assert window.until(lambda: len(page.rows) == 1 and page.rows[0].box.isChecked())
    assert window.chat.composer.attached_image_path == "" and "1 selected" in window.chat.composer.input.hint
    window.go("knowledge")
    assert not page.compare.isEnabled()
    page.input.setText("When are refunds paid?")
    page.ask()
    assert window.until(lambda: getattr(page, "view", None) and page.view.sources)
    assert page.view.sources[0][3] == "Refunds are paid within 30 days."
    page.rows[0].box.setChecked(False)
    assert Assistant.selected_documents() == [] and not page.ask_btn.isEnabled()
    page.rows[0].confirm.confirmed.emit()
    assert window.until(lambda: not page.rows) and path.exists()


def test_dropped_files(window, monkeypatch):
    from Frontend.pages import chat
    added, notes = [], []
    monkeypatch.setattr(chat, "add_documents", added.extend)
    window.bridge.notice.connect(notes.append)
    chat.attach_files(["a.pdf", "b.exe"])
    assert added == ["a.pdf"] and "skipped" in notes[0]
    chat.attach_files(["photo.png"], window.chat.composer.attach_image)
    assert window.chat.composer.attached_image_path == "photo.png" and added == ["a.pdf"]


def test_tasks_page_shows_steps(window, service):
    page = window.pages["tasks"]
    window.go("tasks")
    Assistant.submit("write an email about rain")
    assert window.until(window.approval.isVisible)
    assert [s["status"] for s in page.current["steps"]] == ["done", "waiting", "pending"]
    assert page.state.text() == "Waiting for you" and page.demo.isVisible()
    window.approval.buttons["cancel"].click()
    assert window.until(lambda: page.current["status"] == "cancelled")
    assert [s["status"] for s in page.current["steps"]] == ["done", "skipped", "skipped"]
    assert page.history.count() == 1


def test_image_page_in_demo_is_labelled_and_needs_approval(window, service, tmp_path):
    (tmp_path / "Images").mkdir()
    page = window.pages["images"]
    window.go("images")
    page.prompt.setText("a fox")
    page.styles[1].click()
    page.generate()
    assert window.until(window.approval.isVisible)
    assert "a fox, watercolor style" in window.approval.details.toPlainText() and not page.preview.image
    window.approval.buttons["approve"].click()
    assert window.until(lambda: page.preview.image is not None)
    assert page.demo_pill.isVisible() and "not AI generated" in page.demo_pill.text()
    assert list((tmp_path / "Images").iterdir()) == []


def test_image_failure_is_explained(window, service, monkeypatch):
    def fail(prompt):
        raise RuntimeError("down")
    configure(demo_mode=False)
    monkeypatch.setattr(Tools, "GenerateImages", fail)
    page = window.pages["images"]
    window.go("images")
    page.prompt.setText("a fox")
    page.generate()
    assert window.until(window.approval.isVisible)
    window.approval.buttons["approve"].click()
    assert window.until(lambda: "did not deliver an image" in page.state.text())
    assert page.go.isEnabled() and page.prompt.text() == "a fox"


def test_memory_page(window, service):
    window.go("memory")
    page = window.pages["memory"]
    page.input.setText("I like tea")
    page.add()
    assert [r.memory.text for r in page.rows] == ["I like tea"]
    page.input.setText("my password is hunter2")
    page.add()
    assert "won't save it" in page.result.text() and len(page.rows) == 1
    page.rows[0].edit()
    page.rows[0].input.setText("I like coffee")
    page.rows[0].edit()
    assert Memory.everything()[0].text == "I like coffee"
    page.search.setText("zebra")
    assert not page.rows[0].isVisible() and page.empty.isVisible()
    page.rows[0].forget()
    assert Memory.everything() == []
    page.keep_memories.setCurrentIndex(1)
    page.keep_memories.activated.emit(1)
    assert get_settings().memory_retention_days == 30
    page.enabled.click()
    assert get_settings().memory_enabled is False and not page.add_btn.isEnabled()


def test_private_chat_from_the_interface(window, service):
    say(window, "about alex")
    assert window.until(lambda: "canned" in window.chat.texts() and not bus.busy.is_set())
    window.pages["memory"].private.click()
    assert window.until(lambda: window.title_bar.private.isVisible())
    assert window.chat.texts() == "" and window.chat.private_bar.isVisible()
    window.toggle_private()
    assert window.until(lambda: not window.title_bar.private.isVisible())
    assert "about alex" in window.chat.texts()  # the saved chat is back


def test_performance_page_shows_only_real_numbers(window):
    from PyQt5.QtWidgets import QLabel
    window.go("performance")
    page = window.pages["performance"]
    text = lambda: "\n".join(w.text() for w in page.findChildren(QLabel) if w.isVisible())
    assert window.until(lambda: "nothing to measure" in text()) and "Synthetic test, not live" in text()
    configure(demo_mode=False)
    Metrics.record(Metrics.Call("Groq", "m1", "chat", "ok", 2.0))
    Metrics.record(Metrics.Call("Gemini", "m2", "chat", "ok", 1.0, .5, 10, 5, True))
    page.reload()
    assert window.until(lambda: "2.0 s" in text()) and "not measured" in text() and "10 in, 5 out" in text()
    assert "Fallback was used for 1 of 2 answers" in text()


def test_settings_permissions_and_keys(window):
    from PyQt5.QtWidgets import QLineEdit
    page = window.pages["settings"]
    box = page.permission_boxes["send_message"]
    assert box.findData("allow") == -1  # can never be automatic
    box.setCurrentIndex(box.findData("disabled"))
    assert Tools.level("send_message") == "disabled"
    configure(demo_mode=False, groq_api_key="gsk_secret_value_1234")
    row = page.keys[0]
    row.reload()
    assert row.state.text() == "•••• 1234" and row.input.echoMode() == QLineEdit.Password
    assert not any("secret" in w.text() for w in page.findChildren(QLineEdit))


def test_theme_and_preferences_persist(window):
    from Frontend import theme
    theme.apply_theme("graphite")
    assert theme.T.bg == theme.PALETTES["graphite"]["bg"]
    theme.load_prefs()
    assert theme.pref("theme") == "graphite"
    theme.apply_theme("midnight")


@pytest.mark.parametrize("palette", ["midnight", "graphite"])
def test_text_contrast(app, palette):
    from PyQt5.QtGui import QColor
    from Frontend.theme import PALETTES, T

    def luminance(value):
        parts = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in QColor(value).getRgbF()[:3]]
        return sum(a * b for a, b in zip(parts, (.2126, .7152, .0722)))
    for surface in ("bg", "side", "surface", "raised"):
        for text in ("text", "soft", "muted", "accent", "violet", "cyan", "ok", "warn", "bad"):
            a, b = luminance(getattr(T, text)), luminance(PALETTES[palette][surface])
            assert (a + .05) / (b + .05) >= 4.5, (text, surface)
    assert (luminance(T.accent) + .05) / (luminance(T.ink) + .05) >= 4.5


def test_palette_shortcuts_welcome_and_tour(window, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from Frontend import shell, theme
    asked = []
    monkeypatch.setattr(shell, "submit", asked.append)
    window.open_palette()
    QTest.keyClicks(window.palette.input, "memory")
    QTest.keyClick(window.palette.input, Qt.Key_Return)
    assert window.page() == "memory" and not window.palette.isVisible()
    window.open_palette()
    QTest.keyClicks(window.palette.input, "how tall is everest")
    QTest.keyClick(window.palette.input, Qt.Key_Return)
    window.open_palette()
    rows = window.palette.list
    for _ in range(rows.count() * 2):  # headings can never be selected
        QTest.keyClick(window.palette.input, Qt.Key_Down)
        assert rows.currentItem().data(Qt.UserRole)
    window.palette.hide()
    assert asked == ["how tall is everest"] and window.page() == "chat"
    window.welcome.open()
    window._shortcut(lambda: asked.append("leaked"))
    for _ in window.welcome.STEPS:
        window.welcome.next_btn.click()
    assert "leaked" not in asked and theme.pref("welcomed") is True
    assert window.tour.isVisible()
    for _ in window.tour.steps:
        window.tour.next_btn.click()
    assert not window.tour.isVisible()


def test_compact_window(window, service):
    window.show_compact()
    assert not window.isVisible() and window.compact.isVisible()
    window.compact.input.setText("call alex")
    window.compact.send()
    assert window.until(window.compact.review.isVisible)  # decisions need the full details
    window.compact.review.click()
    assert window.isVisible() and window.approval.isVisible()


@pytest.mark.parametrize("size", [(860, 560), (1366, 768), (1920, 1080)])
def test_nothing_is_cut_off_sideways(window, size):
    from PyQt5.QtWidgets import QAbstractButton, QComboBox, QLineEdit
    window.resize(*size)
    for name, page in window.pages.items():
        window.go(name)
        for tab in (page.pages if name == "settings" else [None]):
            if tab:
                page.open_tab(tab)
            for _ in range(4):
                window.pump()
            for w in [x for kind in (QAbstractButton, QComboBox, QLineEdit) for x in page.findChildren(kind)]:
                if w.isVisible():
                    left, right = w.mapTo(page, w.rect().topLeft()).x(), w.mapTo(page, w.rect().bottomRight()).x()
                    assert 0 <= left and right < page.width(), (name, tab, type(w).__name__, w.accessibleName())
                    if isinstance(w, QAbstractButton):
                        assert w.width() >= w.minimumSizeHint().width() or w.minimumSizeHint().width() <= 0, (name, w.text())


# Backend features added for the interface
def test_speech_levels_come_from_the_audio(monkeypatch, events):
    loud, quiet = b"\x00\x40" * 4410, b"\x00\x00" * 4410
    clock = {"ms": -50}

    def position():
        clock["ms"] += 50
        return clock["ms"]
    music = types.SimpleNamespace(load=lambda p: None, play=lambda: None, stop=lambda: None,
                                  get_busy=lambda: clock["ms"] < 100, get_pos=position)
    mixer = types.SimpleNamespace(init=lambda: None, quit=lambda: None, get_init=lambda: (44100, -16, 2), music=music,
                                  Sound=lambda p: types.SimpleNamespace(get_raw=lambda: loud + quiet))
    monkeypatch.setitem(sys.modules, "pygame", types.SimpleNamespace(mixer=mixer))
    monkeypatch.setattr(TextToSpeech.time, "sleep", lambda s: None)
    TextToSpeech._play("x", threading.Event())
    levels = [e[1] for e in events if e[0] == "level"]
    assert levels[0] > 0.9 and levels[1] == 0.0


def test_loudness_and_speakable_text():
    assert TextToSpeech.loudness(b"") == 0 and TextToSpeech.loudness(b"\x00\x00" * 50) == 0
    assert 0 < TextToSpeech.loudness(b"\x00\x04" * 50) < TextToSpeech.loudness(b"\x00\x10" * 50) <= 1
    assert TextToSpeech.speakable("## Hi\n- **a** `b`\n```py\nx=1\n```\n[docs](https://a.b)").split() == \
        "Hi a b The code is on the screen. docs".split()


def test_fallback_is_recorded(fake):
    fake.scripts["groq"] = [[ProviderError("request")]]
    Assistant.RunMainExecution("hello")
    assert [(c.provider, c.outcome, c.fallback) for c in Metrics.calls()] == [
        ("Groq", "request", False), ("Gemini", "ok", True)]
    assert Metrics.saved() == Metrics.calls()


def test_api_keys_are_stored_safely(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    Config.save_api_key("GROQ_API_KEY", " gsk_abc123 ")
    assert get_settings().groq_api_key == "gsk_abc123"
    assert Config.load_settings(Config.ENV_FILE).groq_api_key == "gsk_abc123"
    for name, value in (("GROQ_API_KEY", "a\nDEMO_MODE=true"), ("GROQ_API_KEY", "a b"), ("GROQ_API_KEY", "a'b"), ("PATH", "x")):
        with pytest.raises(ValueError):
            Config.save_api_key(name, value)
    Config.save_api_key("GROQ_API_KEY", "")
    assert Config.load_settings(Config.ENV_FILE).groq_api_key == ""
    configure(demo_mode=True)
    with pytest.raises(ValueError):
        Config.save_api_key("GROQ_API_KEY", "gsk_x")


def test_windows_variable_wins_over_env_file(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "outside")
    configure(groq_api_key="outside")
    Config.save_api_key("GROQ_API_KEY", "inside")
    assert get_settings().groq_api_key == "outside"  # the same result as after a restart


def test_demo_data_is_separate_and_written_once(tmp_path):
    from Backend import DemoData
    DemoData.seed()
    assert not (tmp_path / "Data").exists()  # only in demo mode
    Config.save_preferences(speech_rate=5)
    Config.start_demo()
    DemoData.seed()
    Config.save_preferences(speech_rate=40)
    assert len(Memory.everything()) == 3 and len(Store.documents()) == 2
    assert all(t["simulated"] for t in History.recent()) and len(ChatStore.list_conversations()) == 2
    Memory.clear()
    DemoData.seed()
    assert Memory.everything() == []  # deleted samples stay deleted
    assert {p.name for p in (tmp_path / "Data").iterdir()} == {"demo", "preferences.json"}
    assert json.loads((tmp_path / "Data" / "preferences.json").read_text())["speech_rate"] == 5
    configure(demo_mode=False)
    assert Memory.everything() == [] and Store.documents() == []


def test_demo_answers_are_always_labelled():
    for query in ("write python code", "plan my week", "what can you do", "anything"):
        text = Demo.demo_response("chat", query)
        assert text.startswith("[DEMO] Simulated response:") and "not a real answer." in text
