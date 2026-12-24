"""Hands-free conversation around the orb."""
import threading

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QTextOption
from PyQt5.QtWidgets import QComboBox, QSlider, QWidget

from Backend.Assistant import set_push_to_talk, stop_generation
from Backend.Config import get_settings, save_preferences
from Backend.EventBus import bus
from Backend.TextToSpeech import ListVoices, StopSpeech, TextToSpeech
from Frontend.orb import LABELS, Orb, state_for
from Frontend.theme import T
from Frontend.widgets import (
    IconButton, Segmented, TextView, Toggle, Waveform, button, column, frame, label, row,
)
from Frontend.messages import split_sources, without_label
from Frontend.pages.chat import DECISIONS

HINTS = {"idle": "Turn the microphone on, or hold F8 and speak.", "muted": "Turn the microphone on, or hold F8 and speak.",
         "listening": "Speak naturally. I answer when you pause.", "thinking": "One moment.", "speaking": "Press Esc to interrupt.",
         "working": "Your approval is needed before anything changes.", "error": "You can try again or type instead."}


class VoicePreferences(QWidget):
    """Voice, speed and spoken replies. Also used in Settings."""
    loaded = pyqtSignal(list)

    def __init__(self):
        super().__init__()
        s = get_settings()
        self.voice = QComboBox()
        self.voice.setMinimumWidth(240)
        self.voice.addItem(s.voice)
        self.voice.setAccessibleName("Voice")
        self.rate = QSlider(Qt.Horizontal)
        self.rate.setRange(-50, 100)
        self.rate.setValue(s.speech_rate)
        self.rate.setFixedWidth(180)
        self.rate.setAccessibleName("Speech speed")
        self.rate_text = label("", "small")
        self.rate_text.setFixedWidth(44)
        self.speak = Toggle(s.speak_replies, lambda on: save_preferences(speak_replies=on), "Read replies aloud")
        self.speak_docs = Toggle(s.speak_document_text, lambda on: save_preferences(speak_document_text=on),
                                 "Read document and image text aloud")
        self.test_btn = button("Play a sample", self.sample, icon="voice")
        self.test_btn.setEnabled(not s.demo_mode)
        self.setLayout(column(
            row(label("Voice"), None, self.voice), row(label("Speed"), None, self.rate, self.rate_text),
            row(label("Read replies aloud"), None, self.speak),
            row(label("Read document and image text aloud"), None, self.speak_docs),
            label("Speech is created online by Microsoft, so spoken text leaves this computer.", "small", wrap=True),
            row(self.test_btn, None), spacing=12))
        self._show_rate(s.speech_rate)
        self.rate.valueChanged.connect(self._show_rate)
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.timeout.connect(lambda: save_preferences(speech_rate=self.rate.value()))
        self.rate.valueChanged.connect(lambda _: self._save.start(300))
        self.loaded.connect(self._fill)
        self.voice.activated[str].connect(lambda name: save_preferences(voice=name))
        self._requested = False

    def showEvent(self, event):
        super().showEvent(event)
        s = get_settings()
        self.speak.show_value(s.speak_replies)
        self.speak_docs.show_value(s.speak_document_text)
        if not self._requested:  # the list comes from the network, so only when it is needed
            self._requested = True
            threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        voices = ListVoices()
        try:
            self.loaded.emit(voices)
        except RuntimeError:
            pass  # closed in the meantime

    def _fill(self, voices):
        current = get_settings().voice
        self.voice.clear()
        self.voice.addItems(dict.fromkeys([current, *voices]))
        self.voice.setCurrentText(current)

    def _show_rate(self, value):
        self.rate_text.setText(f"{value:+d}%")

    def sample(self):
        save_preferences(speech_rate=self.rate.value())
        TextToSpeech("Hello, this is how I sound.")


class VoicePage(QWidget):
    leave = pyqtSignal()
    shown = pyqtSignal(str)  # the state, for the horizon

    def __init__(self, bridge):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.demo = get_settings().demo_mode
        self.orb = Orb(360)
        self.title = label("", "hero")
        self.hint = label("", "muted")
        self.wave = Waveform()  # recent loudness; the horizon shows it as rays of light
        self.wave.setParent(self)
        self.wave.hide()
        self.you = TextView(tint=T.muted)
        self.david = TextView()
        for view in (self.you, self.david):
            view.document().setDefaultTextOption(QTextOption(Qt.AlignHCenter))
        self.transcript = QWidget()
        self.transcript.setMaximumWidth(560)
        self.transcript.setLayout(column(self.you, self.david, spacing=6))
        self.mic_btn = IconButton("mic_off", "Turn the microphone on", self.toggle_mic, 60, 25)
        self.ptt_btn = IconButton("voice", "Hold to talk (F8)", size=46, glyph=20)
        self.ptt_btn.setFocusPolicy(Qt.NoFocus)
        self.ptt_btn.pressed.connect(lambda: set_push_to_talk(True))
        self.ptt_btn.released.connect(lambda: set_push_to_talk(False))
        self.stop_btn = IconButton("stop", "Interrupt (Esc)", stop_generation, 46, 20)
        self.prefs_btn = IconButton("settings", "Voice and speed", self.toggle_prefs, 46, 20)
        self.prefs = frame(column(VoicePreferences(), margins=(18, 16, 18, 16)))
        self.prefs.setFixedWidth(460)
        self.prefs.hide()
        self.preview = Segmented([("live", "Live"), *((s, t) for s, t in (
            ("idle", "Idle"), ("listening", "Listening"), ("thinking", "Thinking"), ("speaking", "Speaking"),
            ("working", "Working"), ("error", "Error"), ("muted", "Muted")))])
        self.preview.changed.connect(self.show_preview)
        self.note = label("Simulated animation. No audio is recorded or played.", "demo")
        self.mic_name = label("", "small")
        balance = QWidget()  # as wide as the last control, so the microphone is centered
        balance.setFixedWidth(84)
        controls = row(None, balance, self._named(self.ptt_btn, "Hold to talk"), self._named(self.mic_btn, self.mic_name),
                       self._named(self.stop_btn, "Interrupt"), self._named(self.prefs_btn, "Voice"), None, spacing=4)
        box = column(spacing=8, margins=(24, 8, 24, 20))
        box.addWidget(self.orb, 5)
        for item in (self.title, self.hint, self.transcript, self.prefs):
            box.addWidget(item, 0, Qt.AlignHCenter if item is not self.transcript else Qt.Alignment())
        box.setAlignment(self.transcript, Qt.Alignment())
        box.addStretch(1)
        box.addLayout(controls)
        if self.demo:
            box.addSpacing(10)
            box.addWidget(self.note, 0, Qt.AlignHCenter)
            box.addWidget(self.preview, 0, Qt.AlignHCenter)
        self.setLayout(box)
        # Centered blocks that may also shrink
        for widget in (self.transcript,):
            index = box.indexOf(widget)
            box.removeWidget(widget)
            holder = row(margins=(0, 0, 0, 0))
            holder.addStretch(1)
            holder.addWidget(widget, 1000)
            holder.addStretch(1)
            box.insertLayout(index, holder)
        self._fake = QTimer(self)
        self._fake.timeout.connect(lambda: self.wave.push(self.orb.shown_level))
        self.transcript.hide()
        self._error = False
        bridge.status.connect(self.show_status)
        bridge.mic.connect(self.show_mic)
        bridge.ptt.connect(lambda _: self.show_status(bus.status))
        bridge.level.connect(self.show_level)
        bridge.message.connect(self.show_message)
        bridge.stream.connect(lambda text, _: self._david(text))
        bridge.meta.connect(self._meta)
        bridge.conversation.connect(self.forget)
        bridge.private.connect(lambda _: self.forget())
        self.show_mic(bus.mic_on.is_set())

    @staticmethod
    def _named(button, name):
        """A control with its name underneath, so nobody has to guess an icon."""
        holder = QWidget()
        holder.setFixedWidth(84)
        name = label(name, "small") if isinstance(name, str) else name
        box = column(spacing=5)
        box.addStretch(1)
        box.addWidget(button, 0, Qt.AlignHCenter)
        box.addWidget(name, 0, Qt.AlignHCenter)
        holder.setLayout(box)
        return holder

    def _state(self, status):
        state = state_for(status)
        if state == "idle":
            state = "error" if self._error else "idle" if bus.voice.is_set() else "muted"
        return state

    def show_status(self, status):
        if self.preview.value != "live":
            return
        self._show(self._state(status), status)

    def _show(self, state, status=""):
        self.orb.set_state(state)
        self.title.setText(LABELS[state])
        detail = status.replace(" ...", "") if state in ("thinking", "working") and status else ""
        self.hint.setText(detail if detail and detail != "Thinking" else HINTS[state])
        self.wave.tint = T.accent if state == "speaking" else T.cyan
        if state not in ("listening", "speaking"):
            self.wave.reset()
        self.shown.emit(state)

    def sound(self):
        return self.wave.values, self.wave.tint

    def show_preview(self, state):
        live = state == "live"
        self.orb.simulated = not live
        if live:
            self._fake.stop()
            self.wave.reset()
            self.show_status(bus.status)
        else:
            self._show(state)
            self._fake.start(60) if state in ("listening", "speaking") else self._fake.stop()

    def show_mic(self, on):
        self.mic_btn.set_icon("mic" if on else "mic_off", "Turn the microphone off" if on else "Turn the microphone on",
                              T.ink if on else T.text, T.cyan if on else T.raised)
        self.mic_name.setText("Listening on" if on else "Turn on")
        self.ptt_btn.setEnabled(not on)
        self._error = False
        self.show_status(bus.status)

    def show_level(self, value, source):
        if self.isVisible() and self.preview.value == "live":
            self.orb.set_level(value)
            self.wave.push(value)

    def _meta(self, meta):
        self._error = meta.get("kind") == "error"

    def _david(self, text):
        text = without_label(split_sources(text)[0])
        self.david.set_markdown(text if len(text) < 420 else text[:400].rsplit(" ", 1)[0] + " ... (full answer in Chat)")
        self.transcript.show()

    def show_message(self, sender, text):
        if text in DECISIONS:
            return
        if sender == "user":
            self._error = False
            self.you.set_plain(text[:300])
            self.david.set_plain("")
            self.transcript.show()
        else:
            self._david(text)

    def forget(self):
        self.transcript.hide()
        self.you.set_plain("")
        self.david.set_plain("")

    def toggle_mic(self):
        StopSpeech()
        bus.set_mic(not bus.mic_on.is_set())

    def toggle_prefs(self):
        show = self.prefs.isHidden()
        self.prefs.setVisible(show)
        self.orb.setVisible(not show or self.height() > 760)
        self.shown.emit(self.orb.state)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._fake.stop()
        if self.preview.value != "live":
            self.preview.select("live", True)
