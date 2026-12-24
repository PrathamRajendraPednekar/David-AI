"""The conversation."""
from datetime import datetime
import os
from pathlib import Path

from PyQt5.QtCore import QEvent, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPixmap
from PyQt5.QtWidgets import QApplication, QFileDialog, QFrame, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QWidget

from Backend import ChatStore, Metrics
from Backend.Assistant import (
    add_documents, regenerate, select_documents, selected_documents, set_push_to_talk, stop_generation, submit,
)
from Backend.Config import get_settings
from Backend.Documents.Extract import IMAGE_TYPES, SUPPORTED_TYPES
from Backend.EventBus import STATUS_IDLE, STATUS_LISTENING, STATUS_SPEAKING, bus
from Frontend.messages import AssistantMessage, ImageMessage, Notice, UserMessage
from Frontend.orb import Orb, state_for
from Frontend.theme import T, draw_icon
from Frontend.widgets import (
    Elided, IconButton, animate, clear, column, frame, label, later, row,
)

IMAGE_MARK = "[Image: "  # how the backend writes an attached image into the conversation
SHOWN = 120  # messages drawn when a long conversation is opened
STARTERS = (("chat", "Plan my week around a report deadline"),
            ("edit", "Write a Python function that groups files"),
            ("tasks", "Draft a message to Alex about dinner"),
            ("help", "What can you do?"))


DECISIONS = {"approve": ("You approved this.", "check"), "reject": ("You rejected this.", "x"),
             "cancel": ("You cancelled the task.", "x"),
             "allow for this session": ("You allowed this until David closes.", "check")}


def file_filter(text, types):
    return f"{text} ({' '.join('*' + t for t in types)})"


def attach_files(paths, attach_image=None):
    """Documents are indexed. A single image can be read once instead."""
    paths = [str(p) for p in paths]
    if attach_image and len(paths) == 1 and Path(paths[0]).suffix.lower() in (*IMAGE_TYPES, ".bmp"):
        attach_image(paths[0])
        return
    good = [p for p in paths if Path(p).suffix.lower() in SUPPORTED_TYPES]
    if len(good) < len(paths):
        bus.publish("notice", "Some files were skipped. I can read PDF, DOCX, PPTX, TXT, CSV, PNG and JPG.")
    if good:
        add_documents(good)


class Starter(QPushButton):
    def __init__(self, icon, text):
        super().__init__(text)
        self._icon = icon
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(44)
        self.setProperty("kind", "starter")

    def paintEvent(self, event):
        super().paintEvent(event)
        draw_icon(QPainter(self), self._icon, QRectF(8, 0, 30, self.height()), T.muted, 17)


class Input(QPlainTextEdit):
    """Grows with its text. Enter sends, Shift+Enter adds a line."""
    send = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.hint = ""
        self.setAcceptDrops(False)  # the window handles dropped files
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(2)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAccessibleName("Message")
        self.textChanged.connect(self._grow)
        self._grow()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.toPlainText():  # Qt loses its own placeholder color under a stylesheet
            p = QPainter(self.viewport())
            p.setPen(QColor(T.muted))
            p.drawText(QRectF(self.viewport().rect()).adjusted(3, 2, 0, 0), Qt.AlignTop, self.hint)

    def set_hint(self, text):
        self.hint = text
        self.viewport().update()

    def _grow(self):
        lines = 0
        block = self.document().begin()
        while block.isValid():
            lines += max(1, block.layout().lineCount())
            block = block.next()
        self.setFixedHeight(int(min(8, max(1, lines)) * self.fontMetrics().lineSpacing() + 10))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        later(self, self._grow)  # not while Qt is arranging widgets

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.send.emit()
        elif event.key() in (Qt.Key_Escape, Qt.Key_F8):
            event.ignore()  # handled by the window
        else:
            super().keyPressEvent(event)


class Composer(QFrame):
    def __init__(self, bridge):
        super().__init__()
        self.setObjectName("composer")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.attached_image_path = ""
        self.input = Input()
        self.input.send.connect(self.send)
        self.input.installEventFilter(self)
        self.chip = Elided("", "pill", Qt.ElideMiddle)
        self.chip_x = IconButton("x", "Remove", self.remove_chip, 24, 12)
        self.chips = QWidget()
        self.chips.setLayout(row(self.chip, self.chip_x, None, spacing=4))
        self.attach_btn = IconButton("clip", "Attach a document or image", self.attach)
        self.ptt_btn = IconButton("voice", "Hold to talk (F8). Records only while you hold it")
        self.ptt_btn.setFocusPolicy(Qt.NoFocus)
        self.ptt_btn.pressed.connect(lambda: set_push_to_talk(True))
        self.ptt_btn.released.connect(lambda: set_push_to_talk(False))
        self.mic_btn = IconButton("mic_off", "Turn hands-free listening on", self.toggle_mic)
        self.send_btn = IconButton("send", "Send (Enter)", self.send_or_stop, 34, 17)
        self.hint = Elided("", "small")
        self.setLayout(column(self.chips, self.input, row(
            self.attach_btn, self.hint, self.ptt_btn, self.mic_btn, self.send_btn, spacing=4),
            spacing=6, margins=(14, 10, 8, 8)))
        self.layout().setContentsMargins(14, 10, 8, 8)
        self._busy = False
        bridge.status.connect(self.show_status)
        bridge.mic.connect(self.show_mic)
        bridge.ptt.connect(lambda on: self.ptt_btn.set_icon("voice", tint=T.cyan if on else None))
        bridge.documents.connect(self.show_chips)
        bridge.metrics.connect(self.show_metrics)
        self.input.textChanged.connect(self._show_send)
        self.show_status(bus.status)
        self.show_mic(bus.mic_on.is_set())
        self.show_chips()
        self.show_metrics("")

    def eventFilter(self, _, event):
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.setProperty("focus", "true" if event.type() == QEvent.FocusIn else "false")
            self.style().unpolish(self)
            self.style().polish(self)
        return False

    def send_or_stop(self):
        stop_generation() if self._busy else self.send()

    def send(self):
        text = self.input.toPlainText().strip()
        if text or self.attached_image_path:
            submit(text, self.attached_image_path or None)
            self.input.clear()
            self.attached_image_path = ""
            self.show_chips()

    def show_status(self, status):
        self._busy = status not in (STATUS_IDLE, STATUS_LISTENING)
        self._show_send()

    def _show_send(self):
        ready = bool(self.input.toPlainText().strip() or self.attached_image_path)
        if self._busy:
            self.send_btn.set_icon("stop", "Stop (Esc)", T.text, T.hover)
        else:
            self.send_btn.set_icon("send", "Send (Enter)", T.ink if ready else T.muted, T.text if ready else T.raised)

    def show_mic(self, on):
        self.mic_btn.set_icon("mic" if on else "mic_off", "Turn hands-free listening off" if on
                              else "Turn hands-free listening on", T.ink if on else None, T.cyan if on else None)
        self.ptt_btn.setEnabled(not on)  # hands-free already uses the microphone

    def toggle_mic(self):
        bus.set_mic(not bus.mic_on.is_set())

    def attach(self):
        path, _ = QFileDialog.getOpenFileName(self, "Attach a file", "", ";;".join((
            file_filter("Images and documents", dict.fromkeys((*SUPPORTED_TYPES, ".bmp"))),
            file_filter("Images", (*IMAGE_TYPES, ".bmp")))))
        if path:
            attach_files([path], self.attach_image)

    def attach_image(self, path):
        self.attached_image_path = path
        self.show_chips()
        self.input.setFocus()

    def remove_chip(self):
        if self.attached_image_path:
            self.attached_image_path = ""
            self.show_chips()
        else:
            select_documents([])

    def show_chips(self):
        count = len(selected_documents())
        if self.attached_image_path:
            text, hint = f"Image: {os.path.basename(self.attached_image_path)}", "I will read the text in this image"
        elif count:
            text = f"Answering from {count} document{'s' if count > 1 else ''}"
            hint = f"Ask about your {count} selected document{'s' if count > 1 else ''}"
        else:
            text, hint = "", "Ask anything, or describe a task"
        self.chip.set_text(text)
        self.chips.setVisible(bool(text))
        self.input.set_hint(hint)
        self._show_send()

    def show_metrics(self, text):
        self.hint.set_text(text.splitlines()[0] if text and not get_settings().demo_mode else "")
        self.hint.setToolTip(Metrics.session_summary())


class Welcome(QWidget):
    def __init__(self):
        super().__init__()
        self.orb = Orb(200)
        self.orb.setFixedSize(200, 200)
        s = get_settings()
        name = "" if s.username == "User" else f", {s.username}"
        hour = datetime.now().hour
        part = "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening"
        title, lead = label(f"Good {part}{name}", "hero"), label("What's on your mind?", "lead")
        for text in (title, lead):
            text.setAlignment(Qt.AlignCenter)
        box = column(None, self.orb, title, lead, 16, spacing=2)
        box.setAlignment(self.orb, Qt.AlignHCenter)
        self.setLayout(box)

    def fit(self, height):
        """The greeting shrinks before anything needs to scroll."""
        size = max(56, min(220, height - 104))
        self.orb.setFixedSize(size, size)
        self.setMinimumHeight(height)


class Starters(QWidget):
    """Example requests under the message box of an empty conversation."""

    def __init__(self, ask):
        super().__init__()
        self.setMaximumWidth(780)
        box = column(spacing=10)
        for i in (0, 2):
            box.addLayout(row(*(self._starter(*s, ask) for s in STARTERS[i:i + 2]), spacing=10))
        if get_settings().demo_mode:
            box.addSpacing(6)
            box.addWidget(label("Demo mode: replies are simulated and nothing leaves this computer.", "small"), 0, Qt.AlignHCenter)
        box.addStretch(1)
        self.setLayout(box)

    @staticmethod
    def _starter(icon, text, ask):
        b = Starter(icon, text)
        b.clicked.connect(lambda: ask(text))
        return b


class ChatPage(QWidget):
    open_page = pyqtSignal(str)
    arranged = pyqtSignal()  # the message box moved

    def __init__(self, bridge):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.items = column(spacing=6)
        inner = QWidget()
        inner.setMaximumWidth(780)
        self.inner = inner
        inner.setLayout(column(self.items, None, margins=(0, 12, 0, 12)))
        canvas = QWidget()
        canvas.setObjectName("canvas")
        box = row(margins=(24, 0, 24, 0))
        box.addStretch(1)
        box.addWidget(inner, 1000)
        box.addStretch(1)
        canvas.setLayout(box)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(canvas)
        self.composer = Composer(bridge)
        self.private_bar = frame(row(label("Private chat. Messages, memories and task history are not saved.", "muted"),
                                     None, margins=(14, 7, 14, 7)), "inset")
        self.down_btn = IconButton("down", "Jump to the newest message", lambda: self.to_end(True), 34, 16)
        self.down_btn.setParent(self)
        self.down_btn.set_icon("down", fill=T.raised, tint=T.text)
        self.down_btn.hide()
        dock = row(margins=(24, 4, 24, 16))
        dock.addStretch(1)
        holder = QWidget()
        holder.setMaximumWidth(780)
        self.lower = column(self.private_bar, self.composer, spacing=8)
        holder.setLayout(self.lower)
        dock.addWidget(holder, 1000)
        dock.addStretch(1)
        self.starters = Starters(submit)
        below = row(margins=(24, 0, 24, 16))
        below.addStretch(1)
        below.addWidget(self.starters, 1000)
        below.addStretch(1)
        self.below = QWidget()
        self.below.setLayout(below)
        self.setLayout(column(self.scroll, dock, self.below, spacing=0))
        self.bridge, self.welcome, self.live, self.last = bridge, None, None, None
        self._asking = False
        self._notices, self._kind, self._stick, self._asked = [], "", True, ""
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda *_: self._stick and bar.setValue(bar.maximum()))
        bar.valueChanged.connect(self._scrolled)
        for signal, slot in ((bridge.message, self.on_message), (bridge.stream, self.on_stream),
                             (bridge.notice, self.on_notice), (bridge.status, self.on_status),
                             (bridge.image, self.on_image), (bridge.meta, self.on_meta),
                             (bridge.approval, self.on_approval), (bridge.conversation, self.reload),
                             (bridge.private, lambda _: self.reload())):
            signal.connect(slot)
        self.reload()

    # Conversation
    def reload(self):
        clear(self.items)
        self.live = self.last = self.welcome = None
        self._notices, self._stick = [], True
        self.private_bar.setVisible(ChatStore.is_private())
        messages = ChatStore.get_messages()
        if len(messages) > SHOWN:
            self._add(Notice(f"Only the newest {SHOWN} of {len(messages)} messages are shown.", "clock"))
        for m in messages[-SHOWN:]:
            if m.get("role") == "user":
                self._add_user(m.get("content", ""))
            elif m.get("role") == "assistant":
                self._add_answer(m.get("content", ""), m.get("kind", ""))
        if not messages:
            self._welcome()
        else:
            self._arrange()
        self._mark_last()
        later(self, self.to_end)
        if self.isVisible():
            self.composer.input.setFocus()

    def _welcome(self):
        self.welcome = Welcome()
        self.items.addWidget(self.welcome)
        self._arrange()

    def _arrange(self):
        """An empty conversation keeps the message box next to the greeting, otherwise it is at the bottom."""
        empty = self.welcome is not None and not self._asking  # a decision needs the room
        self.below.setVisible(empty)
        self.layout().setStretch(0, 11 if empty else 1)
        self.layout().setStretch(2, 9 if empty else 0)
        if empty:
            free = self.height() - self.lower.sizeHint().height() - 20
            self.below.setMinimumHeight(self.starters.sizeHint().height() + 16)
            top = max(180, min(int(free * .55), free - self.below.minimumHeight()))
            self.scroll.setMinimumHeight(top)
            self.welcome.fit(top - 26)
        else:
            self.scroll.setMinimumHeight(0)
            if self.welcome:
                self.welcome.fit(180)
        self.arranged.emit()

    def is_empty(self):
        return self.welcome is not None and not self._asking

    def set_asking(self, asking):
        self._asking = asking
        self._arrange()

    def _add(self, widget):
        if self.welcome:
            self.items.removeWidget(self.welcome)
            self.welcome.hide()
            self.welcome.deleteLater()
            self.welcome = None
            self._arrange()
        self.items.addWidget(widget)
        return widget

    def _add_user(self, text):
        decision = DECISIONS.get(text)  # pressed in the approval panel
        # A decision or an attached image can't simply be repeated.
        self._asked = "" if decision or IMAGE_MARK in text else text
        self._add(Notice(*decision) if decision else UserMessage(text))

    def _add_answer(self, text, kind):
        self.last = self._add(AssistantMessage(text, kind))
        self.last.regenerate.connect(self.again)
        return self.last

    def _mark_last(self):
        for i in range(self.items.count()):
            widget = self.items.itemAt(i).widget()
            if isinstance(widget, AssistantMessage) and widget is not self.live:
                widget.set_last(widget is self.last and (widget.kind != "error" or bool(self._asked)))

    def texts(self):
        """The visible conversation as plain text."""
        widgets = (self.items.itemAt(i).widget() for i in range(self.items.count()))
        return "\n".join(w.text for w in widgets if hasattr(w, "text") and isinstance(w.text, str))

    # Events
    def on_meta(self, meta):
        self._kind = meta.get("kind", "")

    def _begin(self):
        if not self.live:
            self.live = self._add(AssistantMessage(live=True))
            self.live.regenerate.connect(self.again)
        return self.live

    def again(self):
        """A failed request is asked again from the start, so every permission check runs again."""
        if self.last and self.last.kind == "error":
            if self._asked and not bus.busy.is_set():
                submit(self._asked)
        else:
            regenerate()

    def on_status(self, status):
        if status in (STATUS_IDLE, STATUS_LISTENING, STATUS_SPEAKING):
            if self.live and not self.live.text:
                self._drop(self.live)
                self.live = None
        elif bus.busy.is_set():
            live = self._begin()
            live.waiting(status.replace(" ...", ""))
            if live.orb:
                live.orb.set_state(state_for(status))

    def _drop(self, widget):
        self.items.removeWidget(widget)
        widget.hide()
        widget.deleteLater()

    def on_stream(self, text, replace):
        if replace and self.last and self.last is not self.live:
            if self.live:
                self._drop(self.live)
            self.live = self.last  # the old answer is rewritten in place
        self._begin().set_text(text, "chat", final=False)

    def on_message(self, sender, text):
        if sender == "user":
            if self.live and not self.live.text:
                self._drop(self.live)
                self.live = None
            self._stick = True
            self._add_user(text)
            self._mark_last()
            return
        kind, self._kind = self._kind or "chat", ""
        self._begin().set_text(text, kind)
        self.last, self.live = self.live, None
        self._mark_last()
        later(self, self._settle, 80)
        notices, self._notices = self._notices, []
        for notice in notices:
            self.on_notice(notice)

    def on_notice(self, text):
        if self.live and self.live.text:
            self._notices.append(text)  # shown after the answer, which is still being redrawn
            return
        waiting = self.live
        if self.welcome and not ChatStore.get_messages():
            return  # an empty conversation stays clean; the window shows a short message
        self._add(Notice(text))
        if waiting:  # keep the activity line at the end
            self.items.removeWidget(waiting)
            self.items.addWidget(waiting)

    def on_approval(self, info):
        if info and self.last and self.last.text == info["text"]:
            self.last.collapse()

    def on_image(self, path):
        pixmap = QPixmap(path)
        if not pixmap.isNull():
            self._add(ImageMessage(pixmap.scaledToWidth(340, Qt.SmoothTransformation), lambda: self.open_page.emit("images")))

    def _settle(self):
        """Measure the whole conversation again. Qt can miss a height change while text is streaming."""
        for i in range(self.items.count()):
            widget = self.items.itemAt(i).widget()
            if widget and widget.layout():
                widget.layout().invalidate()
                widget.updateGeometry()
        canvas = self.scroll.widget()
        for box in (self.items, self.inner.layout(), canvas.layout()):
            box.invalidate()
        self.inner.updateGeometry()
        QApplication.postEvent(canvas, QEvent(QEvent.LayoutRequest))

    # Scrolling
    def _scrolled(self, value):
        bar = self.scroll.verticalScrollBar()
        self._stick = bar.maximum() - value < 60
        self.down_btn.setVisible(not self._stick)

    def to_end(self, smooth=False):
        bar = self.scroll.verticalScrollBar()
        self._stick = True
        if smooth:
            animate(self, bar.value(), bar.maximum(), lambda v: bar.setValue(int(v)), ms=260)
        else:
            bar.setValue(bar.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.down_btn.move(self.width() // 2 - 17, self.scroll.height() - 44)
        self.down_btn.raise_()
        if self.welcome:
            self._arrange()

    def showEvent(self, event):
        super().showEvent(event)
        self.composer.input.setFocus()
