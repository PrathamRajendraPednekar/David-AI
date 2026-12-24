"""The main window: title bar, sidebar, pages, shortcuts and the compact window."""
import re
from datetime import datetime

from PyQt5.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QGuiApplication, QKeySequence, QPainter
from PyQt5.QtWidgets import (
    QAbstractButton, QApplication, QLabel, QLineEdit, QMenu, QScrollArea, QShortcut, QSizePolicy, QStackedWidget, QWidget,
)

from Backend import ChatStore, Metrics
from Backend.Assistant import delete_chat, new_chat, open_chat, set_private_chat, set_push_to_talk, stop_generation, submit
from Backend.Config import get_settings
from Backend.EventBus import bus
from Frontend import theme
from Frontend.frame import FramelessWindow
from Frontend.horizon import Horizon
from Frontend.messages import split_sources
from Frontend.orb import LABELS, STATES, Orb, state_for
from Frontend.overlays import ApprovalPanel, DropHint, Palette, Tour, WelcomeOverlay
from Frontend.pages.chat import ChatPage, attach_files
from Frontend.pages.images import ImagesPage
from Frontend.pages.knowledge import KnowledgePage
from Frontend.pages.memory import MemoryPage
from Frontend.pages.performance import PerformancePage
from Frontend.pages.settings import SettingsPage
from Frontend.pages.tasks import TasksPage
from Frontend.pages.voice import VoicePage
from Frontend.theme import Logo, T, color, draw_icon, mix
from Frontend.widgets import Elided, IconButton, Toasts, animate, button, clear, column, label, later, row

PAGES = (("chat", "Chat", ChatPage), ("voice", "Voice", VoicePage), ("book", "Knowledge", KnowledgePage),
         ("tasks", "Tasks", TasksPage), ("image", "Images", ImagesPage), ("memory", "Memory", MemoryPage),
         ("chart", "Performance", PerformancePage), ("settings", "Settings", SettingsPage))
NAMES = [name.lower() for _, name, _ in PAGES]
WIDE, NARROW = 236, 60


class NavButton(QAbstractButton):
    def __init__(self, icon, text, slot, checkable=True):
        super().__init__()
        self._icon, self.dot, self.framed = icon, False, False
        self.setText(text)
        self.setCheckable(checkable)
        self.setAccessibleName(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._glow = 0.0
        self.clicked.connect(lambda *_: slot())

    def set_dot(self, on):
        if on != self.dot:
            self.dot = on
            self.update()

    def _fade(self, v):
        self._glow = v
        self.update()

    def enterEvent(self, _):
        animate(self, self._glow, 1, self._fade, ms=110)

    def leaveEvent(self, _):
        animate(self, self._glow, 0, self._fade, ms=150)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        p.setPen(QColor(T.accent) if self.hasFocus() else QColor(T.line) if self.framed else Qt.NoPen)
        p.setBrush(color(T.text, .10) if on else color(T.text, .04 + .06 * self._glow) if self.framed else color(T.text, .055 * self._glow))
        p.drawRoundedRect(r, 11, 11)
        draw_icon(p, self._icon, QRectF(4, 0, 32, self.height()), T.accent if on else T.soft, 18)
        if self.width() > 80:
            p.setPen(QColor(T.text if on else T.soft))
            p.drawText(QRectF(42, 0, self.width() - 60, self.height()), Qt.AlignVCenter, self.text())
        if self.dot:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.warn))
            p.drawEllipse(QRectF(self.width() - 17 if self.width() > 80 else 30, self.height() / 2 - 3 if self.width() > 80 else 6, 7, 7))


def _age(date):
    """The heading a chat is listed under."""
    try:
        days = (datetime.now().date() - datetime.fromisoformat(date).astimezone().date()).days
    except (TypeError, ValueError):
        return "Earlier"
    return "Today" if days <= 0 else "Yesterday" if days == 1 else "This week" if days < 7 else "Earlier"


class ChatRow(QAbstractButton):
    def __init__(self, convo, window, active, note=""):
        super().__init__()
        self.convo, self._window, self._active, self._note = convo, window, active, note
        self.setText(convo["title"])
        self.setToolTip(note or convo["title"])
        self.setAccessibleName(f"Conversation: {convo['title']}")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(44 if note else 32)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.clicked.connect(lambda *_: window.open_conversation(convo["id"]))

    def _on_more(self, point):
        return point.x() > self.width() - 32

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._on_more(event.pos()):
            self._menu(QPoint(self.width() - 32, self.height()))
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F2:
            self.rename()
        elif event.key() == Qt.Key_Delete:
            self._menu(QPoint(self.width() - 32, self.height()))
        else:
            super().keyPressEvent(event)

    def _menu(self, point):
        menu = QMenu(self)
        rename, delete = menu.addAction("Rename"), menu.addAction("Delete")
        chosen = menu.exec_(self.mapToGlobal(point))
        if chosen is rename:
            self.rename()
        elif chosen is delete:
            self._window.delete_conversation(self.convo["id"])

    def rename(self):
        self._edit = QLineEdit(self.convo["title"], self)
        self._edit.setStyleSheet("padding:2px 8px;")
        self._edit.setGeometry(self.rect())
        self._edit.show()
        self._edit.setFocus()
        self._edit.selectAll()
        self._edit.editingFinished.connect(self._rename)

    def _rename(self):
        title = self._edit.text().strip()
        if title:
            ChatStore.rename(self.convo["id"], title[:120])
        self._window.sidebar.reload_later()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._active or self.underMouse() or self.hasFocus():
            p.setPen(QColor(T.accent) if self.hasFocus() else Qt.NoPen)
            p.setBrush(color(T.hover, .9 if self._active else .5))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 7, 7)
        p.setPen(QColor(T.text if self._active else T.soft))
        hot = self.underMouse() or self.hasFocus()
        room = self.width() - (42 if hot else 20)
        if hot:  # opens the menu with Rename and Delete
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.soft))
            for i in range(3):
                p.drawEllipse(QRectF(self.width() - 24 + i * 5, self.height() / 2 - 1.3, 2.6, 2.6))
            p.restore()
        line = QRectF(10, 0, room, 26 if self._note else self.height())
        p.drawText(line, Qt.AlignVCenter, self.fontMetrics().elidedText(self.text(), Qt.ElideRight, room))
        if self._note:
            f = p.font()
            f.setPixelSize(12)
            p.setFont(f)
            p.setPen(QColor(T.muted))
            p.drawText(QRectF(10, 22, room, 18), Qt.AlignVCenter, p.fontMetrics().elidedText(self._note, Qt.ElideRight, room))


class Sidebar(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground)
        self._window = window
        self.nav = [NavButton(icon, text, lambda n=text.lower(): window.go(n)) for icon, text, _ in PAGES]
        self.new_btn = NavButton("plus", "New chat", window.new_conversation, False)
        self.new_btn.framed = True
        self.new_btn.setToolTip("New chat (Ctrl+N)")
        for i, b in enumerate(self.nav):
            b.setToolTip(f"{b.text()} (Ctrl+{i + 1})" if i < 7 else "Settings (Ctrl+,)")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search chats")
        self.search.setStyleSheet("padding:6px 10px;")
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda _: self._timer.start(200))
        self.rows = column(spacing=1)
        canvas = QWidget()
        canvas.setObjectName("rows")
        canvas.setLayout(column(self.rows, None))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea,#rows{background:transparent;border:none;}")
        self.scroll.setWidget(canvas)
        self.history = QWidget()
        self.history.setLayout(column(self.search, self.scroll, spacing=6, margins=(0, 14, 0, 0)))
        self.gap = QWidget()
        self.setLayout(column(self.new_btn, 8, *self.nav[:-1], self.history, self.gap, self.nav[-1],
                              spacing=2, margins=(10, 8, 10, 10)))
        self.layout().setStretchFactor(self.history, 1)
        self.gap.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.wide = True
        self.setFixedWidth(WIDE)
        self.gap.hide()

    def set_wide(self, wide, now=False):
        if wide == self.wide and not now:
            return
        self.wide = wide
        self.history.setVisible(wide)
        self.gap.setVisible(not wide)
        end = WIDE if wide else NARROW
        if now:
            self.setFixedWidth(end)
        else:
            animate(self, self.width(), end, lambda v: self.setFixedWidth(int(v)), ms=200)

    def reload_later(self):
        self._timer.start(50)

    def reload(self):
        clear(self.rows)
        query, active = self.search.text().strip(), ChatStore.active_id()
        chats = ChatStore.list_conversations()
        items = [(c, "") for c in chats]
        if query:
            by_id = {c["id"]: c for c in chats}
            items = [(c, "") for c in chats if query.lower() in c["title"].lower()]
            shown = {c["id"] for c, _ in items}
            for hit in ChatStore.search(query, 20):
                if hit["id"] in by_id and hit["id"] not in shown:
                    shown.add(hit["id"])
                    items.append((by_id[hit["id"]], hit["text"][:90]))
        group = ""
        for convo, note in items[:80]:
            if not query and _age(convo["date"]) != group:
                group = _age(convo["date"])
                heading = label(group, "small")
                heading.setContentsMargins(10, 8, 0, 3)
                self.rows.addWidget(heading)
            self.rows.addWidget(ChatRow(convo, self._window, convo["id"] == active, note))
        if not items:
            self.rows.addWidget(label("Nothing found." if query else "Past chats appear here.", "small", wrap=True))


class TitleBar(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("#sidebar{border-right:none;}")
        self.setFixedHeight(46)
        s = get_settings()
        self.name = label(f"{s.assistant_name} AI", "wordmark")
        self.demo = label("Demo", "demo")
        self.demo.setToolTip("Replies and actions are simulated. Nothing leaves this computer.")
        self.demo.setVisible(s.demo_mode)
        self.private = label("Private", "pill")
        self.model = Elided("", "pill")
        self.model.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.palette_btn = IconButton("search", "Search and commands (Ctrl+K)", window.open_palette, 32, 16, text="Search   Ctrl+K")
        self.compact_btn = IconButton("compact", "Compact window (Ctrl+Shift+Space)", window.show_compact, 32, 16)
        self.max_btn = IconButton("max", "Maximize", window.toggle_maximized, 32, 16)
        self.setLayout(row(IconButton("sidebar", "Show or hide the sidebar (Ctrl+B)", window.toggle_sidebar, 32), 2, Logo(24), self.name,
                           self.demo, self.private, None, self.model, self.palette_btn, self.compact_btn, 6,
                           IconButton("min", "Minimize", window.showMinimized, 32, 16), self.max_btn,
                           IconButton("x", "Close", window.close, 32, 16), spacing=6, margins=(14, 6, 8, 6)))

    def mouseDoubleClickEvent(self, _):  # only reached where Windows does not handle it
        self.window().toggle_maximized()


class CompactWindow(QWidget):
    """A small window that stays on top."""

    def __init__(self, main):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.main, self._drag = main, None
        self.setObjectName("overlay")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(f"#overlay{{border-radius:0;}}")
        self.setWindowTitle(f"{get_settings().assistant_name} AI")
        self.setFixedWidth(400)
        self.orb = Orb(54)
        self.orb.setFixedSize(54, 54)
        self.state, self.text = label("", "section"), label("", "muted", wrap=True)
        self.text.setMaximumHeight(80)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask anything")
        self.input.returnPressed.connect(self.send)
        self.review = button("Review the request", main.leave_compact, "primary")
        self.review.hide()
        self.setLayout(column(
            row(self.orb, column(self.state, self.text, spacing=1), IconButton("open", "Open the full window", main.leave_compact, 30, 15), spacing=10),
            self.review, self.input, spacing=10, margins=(12, 10, 12, 12)))
        self.layout().itemAt(0).layout().setStretch(1, 1)
        b = main.bridge
        b.status.connect(self.show_status)
        b.level.connect(lambda v, _: self.orb.set_level(v))
        b.message.connect(self.show_message)
        b.approval.connect(lambda info: self.review.setVisible(bool(info)))
        self.show_status(bus.status)

    def show_status(self, status):
        state = state_for(status)
        self.orb.set_state(state)
        self.state.setText(LABELS[state])

    def show_message(self, sender, text):
        text = split_sources(text)[0]
        self.text.setText(text if len(text) < 150 else text[:147] + "...")
        later(self, self.adjustSize)

    def send(self):
        submit(self.input.text())
        self.input.clear()

    def mousePressEvent(self, event):
        self._drag = event.globalPos() - self.pos()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag)

    def mouseReleaseEvent(self, _):
        self._drag = None

    def keyPressEvent(self, event):
        self.main.voice_key(event, True) or super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        self.main.voice_key(event, False) or super().keyReleaseEvent(event)

    def changeEvent(self, event):
        self.main.release_ptt(event, self)
        super().changeEvent(event)

    def closeEvent(self, event):
        self.main.close()
        super().closeEvent(event)


class MainWindow(FramelessWindow):
    def __init__(self, bridge_type):
        theme.load_prefs()
        theme.apply_theme()
        super().__init__()
        s = get_settings()
        self.setObjectName("window")
        self.setWindowTitle(f"{s.assistant_name} AI")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumSize(860, 560)
        self.bridge = bridge_type(self)
        self.stack = QStackedWidget()
        self.pages = {}
        for _, name, kind in PAGES:
            self.pages[name.lower()] = page = kind(self.bridge)
            self.stack.addWidget(page)
        self.approval = ApprovalPanel(self.bridge)
        dock = row(margins=(24, 0, 24, 12))
        dock.addStretch(1)
        dock.addWidget(self.approval, 1000)
        dock.addStretch(1)
        self.approval.setMaximumWidth(780)
        self.dock = QWidget()
        self.dock.setObjectName("page")
        self.dock.setAttribute(Qt.WA_StyledBackground)
        self.dock.setLayout(dock)
        self.dock_box = dock
        self.dock.hide()
        self.bridge.approval.connect(self._show_approval)
        self.sidebar = Sidebar(self)
        self.title_bar = TitleBar(self)
        self.horizon = root = Horizon()
        content = QWidget()
        content.setLayout(column(self.stack, self.dock, spacing=0))
        root.setLayout(column(self.title_bar, row(self.sidebar, content, spacing=0), spacing=0))
        self.setCentralWidget(root)
        self.chat = self.pages["chat"]
        self.toasts, self.palette = Toasts(self), Palette(self, self.commands)
        self.welcome, self.tour, self.drop = WelcomeOverlay(self), Tour(self), DropHint(self)
        self.welcome.finished.connect(lambda tour: self.start_tour() if tour else self.go("chat"))
        self.compact = None
        self.setAcceptDrops(True)
        b = self.bridge
        b.message.connect(self._on_message)
        b.notice.connect(self._on_notice)
        b.metrics.connect(lambda _: self._show_model())
        b.conversation.connect(self.sidebar.reload_later)
        b.private.connect(self._show_private)
        settings = self.pages["settings"]
        settings.try_example.connect(self.ask)
        settings.start_tour.connect(self.start_tour)
        settings.show_welcome.connect(self.welcome.open)
        self.chat.open_page.connect(self.go)
        self.chat.arranged.connect(self._aim_later)
        self.pages["voice"].shown.connect(lambda _: self._aim_later())
        self._shortcuts()
        self._aiming = QTimer(self)
        self._aiming.setSingleShot(True)
        self._aiming.timeout.connect(self._aim)
        self.sidebar.set_wide(theme.pref("sidebar"), now=True)
        area = QGuiApplication.primaryScreen().availableGeometry()
        size = QSize(min(1360, int(area.width() * .9)), min(860, int(area.height() * .92)))
        self.resize(size)
        self.move(area.center() - QPoint(size.width() // 2, size.height() // 2))
        self._show_private(ChatStore.is_private())
        self._show_model()
        self.sidebar.reload()
        self.go("chat", now=True)

    def _shortcuts(self):
        pairs = [("Ctrl+K", self.open_palette), ("Ctrl+N", self.new_conversation), ("Ctrl+B", self.toggle_sidebar),
                 ("Ctrl+,", lambda: self.go("settings")), ("F1", self.open_help), ("Ctrl+Shift+Space", self.show_compact),
                 ("Ctrl+Shift+P", self.toggle_private)]
        pairs += [(f"Ctrl+{i}", lambda n=name: self.go(n)) for i, name in enumerate(NAMES[:7], 1)]
        for keys, action in pairs:
            QShortcut(QKeySequence(keys), self, lambda a=action: self._shortcut(a))

    def _shortcut(self, action):
        if not (self.welcome.isVisible() or self.tour.isVisible()):
            self.palette.hide()
            action()

    # Navigation
    def page(self):
        return NAMES[self.stack.currentIndex()]

    def go(self, name, now=False):
        index = NAMES.index(name)
        if index != self.stack.currentIndex() and not now and self.isVisible() and not theme.reduced_motion():
            # The old page fades out over the new one. A snapshot keeps this cheap.
            old = QLabel(self.stack.parentWidget())
            old.setPixmap(self.stack.grab())
            old.setGeometry(self.stack.geometry())
            old.setAttribute(Qt.WA_TransparentForMouseEvents)
            from PyQt5.QtWidgets import QGraphicsOpacityEffect
            effect = QGraphicsOpacityEffect(old)
            old.setGraphicsEffect(effect)
            old.show()
            self.stack.setCurrentIndex(index)
            old.raise_()
            animate(self, 1, 0, effect.setOpacity, old.deleteLater, 150)
        else:
            self.stack.setCurrentIndex(index)
        for i, b in enumerate(self.sidebar.nav):
            b.setChecked(i == index)
        self.sidebar.nav[index].set_dot(name == "tasks" and self.approval.info is not None)
        self._place_approval()
        if name == "chat":
            self.chat.composer.input.setFocus()
        self._fit_sidebar()
        self._aim_later()

    def _aim_later(self):
        self._aiming.start(30)  # after Qt has placed the widgets

    def _aim(self):
        """Put the horizon where the page needs it: high for a greeting or voice, low for reading."""
        sky, page, height = self.horizon, self.page(), self.horizon.height()
        voice = self.pages["voice"]
        state = voice.orb.state if page == "voice" else None
        if state:
            first, second, _ = STATES[state][5]
            sky.set_colors((mix(first, T.text, .6), QColor(first), QColor(second)))
            orb = voice.orb
            side = min(orb.width(), orb.height())
            y = height + 4 if orb.isHidden() else orb.mapTo(sky, orb.rect().center()).y() + side * .40
            sky.move_to(y, .45 if state == "muted" else 1)
        else:
            sky.set_colors(None)
            box = self.chat.composer
            if page == "chat" and self.chat.is_empty():
                sky.move_to(box.mapTo(sky, QPoint(0, box.height() // 3)).y(), 1)
            else:
                sky.move_to(height + (4 if page == "chat" else -8), .55 if page == "chat" else .7)
        heard = state in ("listening", "speaking") and not voice.orb.isHidden()
        sky.listen(voice.sound if heard else None)

    def _fit_sidebar(self):
        """Give the content room in small windows and in voice mode."""
        self.sidebar.set_wide(theme.pref("sidebar") and self.width() >= 1040 and self.page() != "voice")

    def toggle_sidebar(self):
        wide = not self.sidebar.wide
        theme.set_pref("sidebar", wide)
        self.sidebar.set_wide(wide)

    def ask(self, text):
        self.go("chat")
        submit(text)

    def new_conversation(self):
        self.go("chat")
        new_chat()

    def open_conversation(self, convo_id):
        self.go("chat")
        open_chat(convo_id)

    def delete_conversation(self, convo_id):
        delete_chat(convo_id)

    def toggle_private(self):
        set_private_chat(not ChatStore.is_private())

    def open_help(self):
        self.go("settings")
        self.pages["settings"].open_tab("help")

    def open_palette(self):
        self.palette.open()

    def commands(self):
        """(icon, title, note, action) for the palette."""
        items = [("plus", "New chat", "Ctrl+N", ("new",)),
                 ("eye_off", "End private chat" if ChatStore.is_private() else "Start private chat", "Ctrl+Shift+P", ("private",)),
                 ("mic", "Turn the microphone off" if bus.mic_on.is_set() else "Turn the microphone on", "", ("mic",)),
                 ("clip", "Add documents", "", ("add",)), ("compact", "Compact window", "Ctrl+Shift+Space", ("compact",)),
                 ("sidebar", "Show or hide the sidebar", "Ctrl+B", ("sidebar",)), ("help", "Take the tour", "", ("tour",)),
                 ("help", "Help and example commands", "F1", ("help",))]
        items += [(icon, name, f"Ctrl+{i}" if i < 8 else "Ctrl+,", ("go", name.lower()))
                  for i, (icon, name, _) in enumerate(PAGES, 1)]
        items += [("clock", c["title"], "", ("chat", c["id"])) for c in ChatStore.list_conversations()[:30]]
        return items

    def run_action(self, action):
        kind, *value = action
        {"new": self.new_conversation, "private": self.toggle_private, "compact": self.show_compact, "sidebar": self.toggle_sidebar,
         "tour": self.start_tour, "help": self.open_help, "mic": lambda: bus.set_mic(not bus.mic_on.is_set()),
         "add": lambda: (self.go("knowledge"), self.pages["knowledge"].choose()), "go": lambda: self.go(*value),
         "ask": lambda: self.ask(*value), "chat": lambda: self.open_conversation(*value)}[kind]()

    def start_tour(self):
        self.go("chat", now=True)
        self.sidebar.set_wide(self.width() >= 1040, now=True)
        nav = self.sidebar.nav
        self.tour.start([
            (self.chat.composer, "Ask or describe a task", "Enter sends. Attach a file with the clip, or drop it anywhere in the window."),
            (self.chat.composer.mic_btn, "Speak", "Turn on hands-free listening here, or hold F8 for one sentence."),
            (nav[2], "Knowledge", "Add documents and ask about them. Every answer shows its sources."),
            (nav[3], "Tasks", "Follow each step. Anything that changes something waits for your approval."),
            (nav[5], "Memory", "See, edit and delete what David remembers."),
            (self.title_bar.palette_btn, "Find anything", "Press Ctrl+K for every page, action and past chat."),
        ])

    # Events
    def _place_approval(self):
        """Above the message box in the chat, and at the bottom of every other page."""
        in_chat = self.page() == "chat"
        if in_chat:
            self.chat.lower.insertWidget(0, self.approval)
        else:
            self.dock_box.insertWidget(1, self.approval, 1000)
        self.approval.setVisible(self.approval.info is not None)
        self.chat.set_asking(in_chat and self.approval.info is not None)
        self.dock.setVisible(self.approval.info is not None and not in_chat)

    def _show_approval(self, info):
        self._place_approval()
        self.approval.fit()
        self.sidebar.nav[3].set_dot(bool(info))

    def _on_message(self, sender, text):
        self.sidebar.reload_later()
        if sender == "assistant" and self.page() not in ("chat", "voice", "knowledge", "tasks", "images"):
            self.sidebar.nav[0].set_dot(True)

    def _on_notice(self, text):
        if re.match(r"Step \d+ of|Private chat", text) and self.page() in ("chat", "tasks"):
            return  # already visible there
        if self.page() != "chat" or self.chat.welcome:
            self.toasts.show_text(text)

    def _show_private(self, private):
        self.title_bar.private.setVisible(private)
        self.sidebar.reload_later()

    def _show_model(self):
        s, calls = get_settings(), Metrics.calls()
        if s.demo_mode:
            text, tip = "", ""  # the Demo badge already says it
        elif calls:
            text, tip = f"{calls[-1].provider}, {calls[-1].model.split('/')[-1]}", Metrics.session_summary()
        else:
            from Backend.ModelRouter import candidates
            ready = candidates("chat", 0)
            text = f"{ready[0].label}, {ready[0].get_model(s, True).split('/')[-1]}" if ready else "No AI provider set up"
            tip = "This model is tried first." if ready else "Add a key in Settings, Providers."
        self.title_bar.model.set_text(text)
        self.title_bar.model.setToolTip(tip)
        self.title_bar.model.setVisible(bool(text))

    # Compact window
    def show_compact(self):
        if self.compact is None:
            self.compact = CompactWindow(self)
        area = self.screen().availableGeometry() if hasattr(self, "screen") else QApplication.primaryScreen().availableGeometry()
        self.compact.adjustSize()
        self.compact.move(area.right() - self.compact.width() - 20, area.bottom() - self.compact.height() - 60)
        self.compact.show()
        self.compact.activateWindow()
        self.compact.input.setFocus()
        self.hide()

    def leave_compact(self):
        if self.compact:
            self.compact.hide()
        self.show()
        self.activateWindow()

    # Keyboard, focus, files
    def voice_key(self, event, pressed):
        if event.key() == Qt.Key_F8:
            if not event.isAutoRepeat():
                set_push_to_talk(pressed)
            return True
        if event.key() == Qt.Key_Escape and pressed:
            stop_generation()
            return True
        return False

    def keyPressEvent(self, event):
        self.voice_key(event, True) or super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        self.voice_key(event, False) or super().keyReleaseEvent(event)

    def release_ptt(self, event, window):
        # Another window would receive the key release, so end push-to-talk here.
        if event.type() == QEvent.ActivationChange and not window.isActiveWindow() and bus.ptt.is_set():
            set_push_to_talk(False)

    def changeEvent(self, event):
        self.release_ptt(event, self)
        if event.type() == QEvent.WindowStateChange and self.title_bar:
            big = self.isMaximized()
            self.title_bar.max_btn.set_icon("restore" if big else "max", "Restore" if big else "Maximize")
        super().changeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_sidebar()
        self._aim_later()
        self.approval.fit()
        self.title_bar.model.setVisible(self.width() > 980 and bool(self.title_bar.model.text()))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
            self.drop.open()

    def dragLeaveEvent(self, _):
        self.drop.hide()

    def dropEvent(self, event):
        self.drop.hide()
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        attach_files(paths, self.chat.composer.attach_image if self.page() == "chat" else None)

    def closeEvent(self, event):
        self.bridge.close()
        if self.compact:
            compact, self.compact = self.compact, None
            compact.hide()
            compact.deleteLater()
        super().closeEvent(event)
        QApplication.instance().quit()
