"""Preferences, providers, permissions and help."""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QFrame, QLineEdit, QStackedWidget, QWidget

from Backend.Agent import Tools
from Backend.Config import API_KEYS, get_settings, save_api_key, save_preferences, set_outside_env_file
from Backend.Providers import PROVIDERS
from Frontend import theme
from Frontend.pages.voice import VoicePreferences
from Frontend.theme import T
from Frontend.widgets import (
    Confirm, IconButton, Page, Segmented, Toggle, button, column, label, prose, ruled, row, set_role,
)

SHORTCUTS = (("Ctrl+K", "Command palette"), ("Ctrl+N", "New conversation"), ("Ctrl+B", "Show or hide the sidebar"),
             ("Ctrl+1 to 7", "Go to a section"), ("Ctrl+,", "Settings"), ("Ctrl+Shift+P", "Start or end a private chat"),
             ("Ctrl+Shift+Space", "Compact window"), ("F8", "Hold to talk"), ("Esc", "Stop the answer and speech"),
             ("Enter", "Send"), ("Shift+Enter", "New line"), ("F1", "Help"))
FEATURES = (
    ("Chat", "Ask questions, write text, or describe a task. Answers can include tables and code you can copy.",
     "Write a Python function that groups files"),
    ("Voice", "Turn the microphone on for a hands-free conversation, or hold F8 for one sentence. The microphone is off "
              "until you turn it on. Speech is recognized online by Google.", ""),
    ("Knowledge", "Add documents and ask about them. Answers cite the page, slide or section. Text is sent to an AI "
                  "provider only after you allow it.", "Summarize this document"),
    ("Tasks", "David can save files, open apps, and prepare WhatsApp messages and calls. You see the exact action and "
              "approve it first. There is no timer, and saying nothing never counts as yes.", "Draft a message to Alex about dinner"),
    ("Images", "Create pictures from a description with pollinations.ai.", "Generate an image of a lighthouse at dawn"),
    ("Memory", "Say “remember that ...” to keep a preference. Private chat keeps nothing.", "Remember that I prefer short answers"),
    ("Performance", "See which models answered, how fast, and how many tokens they used.", ""),
)
FAQ = (
    ("Which data leaves my computer?", "Your questions, recent messages of the chat and a few relevant memories go to Groq or "
     "Gemini. Document text goes there only after you allow it. Web questions may go to SerpApi, image descriptions to "
     "pollinations.ai, microphone audio to Google, and spoken replies to Microsoft."),
    ("Can David act without asking?", "Reading, searching and writing drafts need no approval by default. Saving a new file asks, "
     "unless you change it under Permissions. Messages, calls, overwriting, deleting and opening always ask."),
    ("Why does an answer say it could not confirm a source?", "David checks every reference against the indexed text. "
     "If none matches, it tells you. The check compares words, so please read important sources yourself."),
    ("What does demo mode do?", "It simulates replies and actions with sample data in a separate folder. It uses no provider, "
     "microphone or speech service."),
    ("Where are my files?", "Saved text is in the “Content AI” folder and images are in “Generated_Images”, next to the app. "
     "Chats, memories and the document index are in “Data”."),
)


class Question(QFrame):
    def __init__(self, title, text):
        super().__init__()
        self.answer = label(text, "muted", wrap=True)
        self.answer.hide()
        self.toggle_btn = IconButton("right", title, self.toggle, 28, 14)
        self.setCursor(Qt.PointingHandCursor)
        self.setLayout(column(row(self.toggle_btn, label(title), None, spacing=6), row(34, self.answer, spacing=0),
                              spacing=2, margins=(0, 4, 0, 4)))

    def toggle(self):
        show = self.answer.isHidden()
        self.answer.setVisible(show)
        self.toggle_btn.set_icon("down" if show else "right")

    def mousePressEvent(self, _):
        self.toggle()


class KeyRow(QWidget):
    """An API key: shown only as its last characters, replaced but never revealed."""

    def __init__(self, name, title, note):
        super().__init__()
        self.name = name
        self.state = label("", "muted")
        self.input = QLineEdit()
        self.input.setEchoMode(QLineEdit.Password)
        self.input.setPlaceholderText("Paste a new key")
        self.input.setAccessibleName(f"{title} key")
        self.input.returnPressed.connect(self.save)
        self.save_btn = button("Save", self.save)
        self.remove_btn = Confirm("Remove", "Remove key?")
        self.remove_btn.confirmed.connect(lambda: self._store(""))
        self.message = label("", "small", wrap=True)
        self.message.hide()
        self.setLayout(column(row(label(title), self.state, None), label(note, "small", wrap=True),
                              row(self.input, self.save_btn, self.remove_btn), self.message, spacing=5))
        self.reload()

    def reload(self):
        key = getattr(get_settings(), API_KEYS[self.name])
        demo, outside = get_settings().demo_mode, set_outside_env_file(self.name)
        self.state.setText("Not used in demo mode" if demo else
                           f"•••• {key[-4:]}" if len(key) > 12 else "Set" if key else "Not set")
        for widget in (self.input, self.save_btn):
            widget.setEnabled(not demo and not outside)
        self.remove_btn.setVisible(bool(key) and not demo and not outside)
        if outside and not demo:
            self._say("This key comes from a Windows environment variable, so it can only be changed there.")

    def _say(self, text, role="small"):
        self.message.setText(text)
        self.message.show()
        set_role(self.message, role)

    def save(self):
        if self.input.text().strip():
            self._store(self.input.text())

    def _store(self, value):
        try:
            save_api_key(self.name, value)
            self.input.clear()
            self.reload()
            self._say("Saved in the .env file. It has not been tested yet; your next question uses it." if value
                      else "Removed from the .env file.")
        except ValueError as e:
            self._say(str(e), "warn")
        except OSError:
            self._say("The .env file could not be written.", "warn")


class SettingsPage(Page):
    try_example = pyqtSignal(str)
    start_tour = pyqtSignal()
    show_welcome = pyqtSignal()

    def __init__(self, bridge):
        super().__init__("Settings", "")
        self.tabs = Segmented([("look", "Appearance"), ("providers", "Providers"), ("voice", "Voice"),
                               ("permissions", "Permissions"), ("keys", "Shortcuts"), ("help", "Help")])
        self.pages = {"look": self._look(), "providers": self._providers(), "voice": self._voice(),
                      "permissions": self._permissions(), "keys": self._keys(), "help": self._help()}
        self.tabs.changed.connect(self.open_tab)
        self.body.addWidget(self.tabs)
        for page in self.pages.values():
            self.body.addWidget(page)
        self.open_tab("look")

    def open_tab(self, name):
        self.tabs.select(name)
        for key, page in self.pages.items():
            page.setVisible(key == name)
        self.scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _tab(*items, spacing=16):
        page = QWidget()
        page.setLayout(column(*items, spacing=spacing, margins=(0, 6, 0, 0)))
        return page

    @staticmethod
    def _line(title, note, control):
        return row(column(label(title), label(note, "small", wrap=True), spacing=1), control, spacing=24)

    def _look(self):
        palette = Segmented([("midnight", "Midnight"), ("graphite", "Graphite")], theme.pref("theme"))
        palette.changed.connect(theme.apply_theme)
        sky = Segmented([("auto", "Time of day"), ("dawn", "Dawn"), ("day", "Day"), ("dusk", "Dusk"), ("night", "Night")],
                        theme.pref("sky"))
        sky.changed.connect(lambda v: self._redraw("sky", v))
        motion = Segmented([("system", "Follow Windows"), ("full", "Full"), ("less", "Reduced")],
                           {None: "system", True: "less", False: "full"}[theme.pref("reduce_motion")])
        motion.changed.connect(lambda v: self._redraw("reduce_motion", {"system": None, "less": True, "full": False}[v]))
        orb = Segmented([("orb", "Orb"), ("gif", "Classic")], theme.pref("orb"))
        orb.changed.connect(lambda v: self._redraw("orb", v))
        return self._tab(self._line("Theme", "Midnight is darker. Graphite is softer in a bright room.", palette),
                         self._line("Horizon", "The light behind the window.", sky),
                         self._line("Motion", "Reduced motion keeps the orb still and removes transitions.", motion),
                         self._line("Assistant visual", "Classic is the original David animation.", orb),
                         label("Colors have a meaning: cyan while David listens, violet while it thinks, sunrise orange while it "
                               "speaks or acts.", "small", wrap=True))

    @staticmethod
    def _redraw(name, value):
        theme.set_pref(name, value)
        theme.apply_theme()

    def _providers(self):
        s = get_settings()
        order = ", then ".join(PROVIDERS[n].label for n in s.ai_providers) or "none"
        self.keys = [KeyRow("GROQ_API_KEY", "Groq", "Quick answers. Create a key at console.groq.com."),
                     KeyRow("GEMINI_API_KEY", "Gemini", "Long documents and backup. Create a key at aistudio.google.com."),
                     KeyRow("SERP_API_KEY", "SerpApi", "Optional, for current web results. Create a key at serpapi.com.")]
        return self._tab(label(f"Order: {order}. Change it with AI_PROVIDERS in the .env file.", "muted", wrap=True), *self.keys,
                         label("Keys are stored as plain text in the .env file on this computer, which Git ignores. David never "
                               "shows a full key.", "small", wrap=True), spacing=22)

    def _voice(self):
        self.voice = VoicePreferences()
        return self._tab(self.voice)

    def _permissions(self):
        self.permission_boxes, lines = {}, []
        for tool in Tools.REGISTRY.values():
            box = QComboBox()
            box.setAccessibleName(tool.label)
            for text, value in (("Allow", "allow"), ("Ask first", "confirm"), ("Off", "disabled")):
                if value != "allow" or not tool.locked({}):
                    box.addItem(text, value)
            box.setCurrentIndex(box.findData(Tools.level(tool.name)))
            box.setMinimumWidth(130)
            box.currentIndexChanged.connect(self.save_permissions)
            box.wheelEvent = lambda e: e.ignore()  # scrolling the page must not change a permission
            self.permission_boxes[tool.name] = box
            fixed = [label("Always asks", "small")] if tool.locked({}) else []
            lines.append(row(label(tool.label), None, *fixed, box, spacing=14))
        return self._tab(prose("“Ask first” shows every detail before anything happens. Actions that affect other people, "
                               "programs or existing files can never run without asking."), 6, *ruled(lines), spacing=7)

    def save_permissions(self, *_):
        save_preferences(permissions={n: b.currentData() for n, b in self.permission_boxes.items()})

    def _keys(self):
        lines = []
        for keys, text in SHORTCUTS:
            lines.append(row(label(text), None, label(keys, "key"), spacing=12))
        return self._tab(*ruled(lines), spacing=8)

    def _help(self):
        lines = [row(button("Take the tour", self.start_tour.emit, "primary"), button("Show the welcome screen", self.show_welcome.emit), None),
                 label("What David can do", "section")]
        for name, text, example in FEATURES:
            block = column(label(name), prose(text), spacing=2)
            if example:
                block.addLayout(row(button(f"Try: {example}", lambda e=example: self.try_example.emit(e), "quiet", "right"), None))
            lines.append(block)
        lines.append(label("Questions", "section"))
        lines.append(column(*(Question(*q) for q in FAQ), spacing=0))
        return self._tab(*lines)
