"""Layers above the pages: approval panel, command palette, welcome, tour, drop hint."""
import math
import re

from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import (QColor, QFont, QPainter, QPainterPath, QTextBlockFormat, QTextCharFormat,
                         QTextFrameFormat)
from PyQt5.QtWidgets import (QFrame, QLineEdit, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate,
                             QTextEdit, QWidget)

from Backend.Assistant import decide
from Backend.Config import get_settings
from Backend.Demo import DEMO_LABEL
from Frontend import theme
from Frontend.horizon import SKIES, Horizon
from Frontend.orb import Orb
from Frontend.theme import T, color, draw_icon
from Frontend.widgets import animate, button, column, frame, label, later, row

# Only the closing line. The same words inside a message are part of what will be sent.
_REPLY_HINT = re.compile(r"\n*(?:Not done yet\. )?Reply \"(?:approve|allow)\"[^\n]*\Z")
_SIMULATED = re.compile(r"\A" + re.escape(DEMO_LABEL) + r" Simulated: nothing will really happen\.\n")
_FIELD = re.compile(r"(To|Path|Program|Size|Content): (.+)")


class Glyph(QWidget):
    def __init__(self, name, tint, size=20):
        super().__init__()
        self._name, self._tint, self._size = name, tint, size
        self.setFixedSize(size + 4, size + 4)

    def paintEvent(self, _):
        draw_icon(QPainter(self), self._name, QRectF(self.rect()), self._tint, self._size)


class ApprovalPanel(QFrame):
    """Shows exactly what will happen. Visible on every page until the user decides.

    The buttons never take keyboard focus, so Enter or Space can't approve by accident.
    Typing "approve" or "reject" in the chat works as well.
    """

    def __init__(self, bridge):
        super().__init__()
        self.setObjectName("approval")
        self.approval_id, self.info = "", None
        self.title = label("", "section", wrap=True)
        self.demo = label("Simulated, nothing will really happen", "demo")
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        self.details.document().setDocumentMargin(0)
        self.details.setAccessibleName("Exact details")
        self.more = label("Scroll to read all of it before you decide.", "small")
        box = QFrame()
        box.setObjectName("detailbox")
        box.setLayout(column(self.details, margins=(14, 11, 4, 11)))
        self.box = box
        self.hint = label("", "small", wrap=True)
        self.buttons = {}
        for decision, text, kind in (("cancel", "Cancel task", "quiet"), ("reject", "Reject", ""),
                                     ("allow for this session", "Allow for this session", ""), ("approve", "Approve", "primary")):
            b = button(text, lambda d=decision: self.send(d), kind)
            b.setFocusPolicy(Qt.NoFocus)
            self.buttons[decision] = b
        self.setLayout(column(row(Glyph("shield", T.warn), self.title, self.demo, spacing=8), box, self.more,
                              row(self.hint, *self.buttons.values()), spacing=9, margins=(16, 13, 14, 13)))
        self.layout().itemAt(0).layout().setStretch(1, 1)
        self.layout().itemAt(3).layout().setStretch(0, 1)
        self.details.document().documentLayout().documentSizeChanged.connect(lambda *_: self.fit())
        bridge.approval.connect(self.show_info)
        self.hide()

    def show_info(self, info):
        self.info, self.approval_id = info, info["id"] if info else ""
        if not info:
            self.hide()
            return
        task = info.get("task")
        self.title.setText(info["title"])
        self.demo.setVisible(bool(info.get("simulated")))
        self._write(_SIMULATED.sub("", _REPLY_HINT.sub("", info["text"].rstrip())).strip())
        self.buttons["cancel"].setVisible(bool(task))
        self.buttons["allow for this session"].setVisible(bool(info.get("documents")))
        self.buttons["approve"].setText("Approve" if task else "Allow once")
        self.buttons["reject"].setText("Reject" if task else "Don't send")
        editable = "Message:" in info["text"] or "Content:" in info["text"]
        self.hint.setText("To edit first, type “change the message to ...” in the chat." if "Message:" in info["text"] else
                          "To rename first, type “change the file name to ...” in the chat." if editable else "")
        self.show()
        self.fit()

    def _write(self, text):
        """Every word of the request, with field names set apart and the exact content in its own box.

        The text is inserted as plain characters. The box ends at the last marker, so a message
        can't end it early and imitate another field.
        """
        head, mark, body = text.partition("\n---\n")
        end = body.rfind("\n---")
        if not mark or end < 0:
            head, body, tail = text, None, ""
        else:
            body, tail = body[:end], body[end + 4:].strip()
        self.details.clear()
        cursor = self.details.textCursor()
        plain, name, strong = QTextCharFormat(), QTextCharFormat(), QTextCharFormat()
        plain.setForeground(QColor(T.soft))
        name.setForeground(QColor(T.muted))
        strong.setForeground(QColor(T.text))
        strong.setFontWeight(QFont.DemiBold)
        block = QTextBlockFormat()
        block.setLineHeight(130, QTextBlockFormat.ProportionalHeight)
        cursor.setBlockFormat(block)

        def lines(part, first=True):
            for i, line in enumerate(part.split("\n")):
                if i or not first:
                    cursor.insertBlock(block)
                field = _FIELD.fullmatch(line)
                if field:
                    cursor.insertText(f"{field[1]}: ", name)
                    cursor.insertText(field[2], strong)
                else:
                    cursor.insertText(line, name if line == "Message:" else plain)
        lines(head)
        if body is not None:
            box = QTextFrameFormat()
            box.setBackground(QColor(T.raised))
            box.setPadding(10)
            box.setTopMargin(6)
            box.setRightMargin(8)
            outer = cursor.currentFrame()
            cursor.insertFrame(box)
            strong.setFontWeight(QFont.Normal)
            inner = QTextBlockFormat()
            inner.setLineHeight(118, QTextBlockFormat.ProportionalHeight)
            cursor.setBlockFormat(inner)
            cursor.insertText(body, strong)
            cursor = outer.lastCursorPosition()
            if tail:
                lines(tail)
            else:  # the empty line Qt keeps after a frame
                tiny = QTextBlockFormat()
                tiny.setLineHeight(1, QTextBlockFormat.FixedHeight)
                cursor.setBlockFormat(tiny)
        self.details.verticalScrollBar().setValue(0)

    def fit(self):
        """Show all details if they fit, and never push the buttons off a small window."""
        if not self.info or not self.window():
            return
        wanted = max(24, math.ceil(self.details.document().size().height()) + 2)
        limit = max(110, int(self.window().height() * .33))
        self.details.setFixedHeight(min(wanted, limit))
        self.more.setVisible(wanted > limit)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        later(self, self.fit)  # not while Qt is arranging widgets

    def send(self, decision):
        approval_id, self.approval_id = self.approval_id, ""
        self.info = None
        self.hide()
        if approval_id:
            decide(approval_id, decision)


class Overlay(QWidget):
    """Covers its parent window and dims it."""
    dim = .62

    def __init__(self, parent):
        super().__init__(parent)
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, _, event):
        if event.type() == QEvent.Resize and self.isVisible():
            self.setGeometry(self.parentWidget().rect())
            self.place()
        return False

    def place(self):
        pass

    def open(self):
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.place()

    def close_(self):
        self.hide()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), color("#05060A", self.dim))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close_()
        event.accept()


class CommandRow(QStyledItemDelegate):
    """Icon, name, and the shortcut as keycaps on the right."""

    def sizeHint(self, option, index):
        return QSize(100, 38 if index.data(Qt.UserRole + 1) else 30)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r, detail = QRectF(option.rect), index.data(Qt.UserRole + 1)
        if not detail:
            p.setFont(theme.font(12))
            p.setPen(QColor(T.muted))
            p.drawText(r.adjusted(11, 6, 0, 0), Qt.AlignVCenter, index.data())
            p.restore()
            return
        selected = option.state & QStyle.State_Selected
        if selected or option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.hover if selected else T.raised))
            p.drawRoundedRect(r.adjusted(0, 1, -4, -1), 8, 8)
        icon, note = detail
        draw_icon(p, icon, QRectF(r.x() + 8, r.y(), 22, r.height()), T.text if selected else T.muted, 17)
        right = r.right() - 14
        p.setFont(theme.font(12))
        for key in reversed(note.split("+") if note else []):
            width = p.fontMetrics().horizontalAdvance(key) + 13
            cap = QRectF(right - width, r.center().y() - 10, width, 20)
            p.setPen(QColor(T.line))
            p.setBrush(QColor(T.raised))
            p.drawRoundedRect(cap, 5, 5)
            p.setPen(QColor(T.soft))
            p.drawText(cap, Qt.AlignCenter, key)
            right -= width + 4
        p.setFont(theme.font(14))
        p.setPen(QColor(T.text if selected else T.soft))
        room = int(right - r.x() - 50)
        p.drawText(QRectF(r.x() + 40, r.y(), room, r.height()), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(index.data(), Qt.ElideRight, room))
        p.restore()


class Palette(Overlay):
    """Ctrl+K: every page, action and recent conversation."""

    def __init__(self, parent, commands):
        super().__init__(parent)
        self._commands = commands
        self.input = QLineEdit()
        self.input.setPlaceholderText("Search commands, or type a request")
        self.input.setStyleSheet("QLineEdit{border:none;background:transparent;font-size:16px;padding:6px 2px;}")
        self.input.textChanged.connect(self._filter)
        self.input.installEventFilter(self)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self._run)
        self.list.setItemDelegate(CommandRow(self.list))
        self.list.setUniformItemSizes(False)
        self.card = frame(column(row(Glyph("search", T.muted, 18), self.input, label("Esc", "key"), spacing=10, margins=(6, 2, 6, 0)),
                                 self.list, spacing=8, margins=(12, 10, 12, 10)), "overlay")
        self.card.setParent(self)

    def open(self):
        self._items = self._commands()
        self.input.clear()
        self._filter("")
        super().open()
        self.input.setFocus()

    def place(self):
        width = min(620, self.width() - 60)
        top = max(50, self.height() // 7)
        room, used = min(470, self.height() - top - 40) - 74, 0
        for i in range(self.list.count()):  # whole rows only, so nothing looks cut off
            step = self.list.sizeHintForRow(i)
            if used + step > room:
                break
            used += step
        if i and not self.list.item(i - 1).flags() & Qt.ItemIsSelectable and used + step > room:
            used -= self.list.sizeHintForRow(i - 1)  # a heading without its rows
        self.list.setFixedHeight(used + 2)
        self.card.setGeometry((self.width() - width) // 2, top, width, used + 74)

    def _filter(self, text):
        self.list.clear()
        words = text.lower().split()
        found = [c for c in self._items if all(w in f"{self._section(c)} {c[1]} {c[2]}".lower() for w in words)]
        found.sort(key=lambda c: bool(words) and not c[1].lower().startswith(words[0]))
        if text.strip():
            ask = ("send", f"Ask David: {text.strip()}", "", ("ask", text.strip()))
            found = [*found[:12], ask]
        section = ""
        for command in found[:40]:
            icon, title, note, action = command
            if not words and self._section(command) != section:
                section = self._section(command)
                heading = QListWidgetItem(section)
                heading.setFlags(Qt.NoItemFlags)
                self.list.addItem(heading)
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, action)
            item.setData(Qt.UserRole + 1, (icon, note))
            item.setData(Qt.AccessibleTextRole, f"{title}, {note}" if note else title)
            self.list.addItem(item)
        self._step(0)
        if self.isVisible():
            self.place()

    @staticmethod
    def _section(command):
        return {"go": "Go to", "chat": "Recent chats"}.get(command[3][0], "Actions")

    def _step(self, by):
        """Move the selection, passing over headings."""
        count, at = self.list.count(), self.list.currentRow() + by if by else 0
        for _ in range(count):
            at %= count
            if self.list.item(at).flags() & Qt.ItemIsSelectable:
                self.list.setCurrentRow(at)
                if at <= 1:
                    self.list.scrollToTop()  # keep the first heading in view
                return
            at += by or 1

    def eventFilter(self, watched, event):
        if watched is getattr(self, "input", None) and event.type() == QEvent.KeyPress:
            step = {Qt.Key_Down: 1, Qt.Key_Up: -1}.get(event.key())
            if step and self.list.count():
                self._step(step)
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._run(self.list.currentItem())
                return True
            return False
        return super().eventFilter(watched, event)

    def _run(self, item):
        if item and not item.flags() & Qt.ItemIsSelectable:
            return
        self.close_()
        if item:
            action = item.data(Qt.UserRole)
            self.parentWidget().run_action(action)

    def mousePressEvent(self, event):
        if not self.card.geometry().contains(event.pos()):
            self.close_()


class WelcomeOverlay(Overlay):
    dim = 1.0
    finished = pyqtSignal(bool)  # True = start the tour

    STEPS = (
        ("Hello, I'm {name}.", "A personal assistant that talks, reads your documents and gets things done on this computer.", "idle"),
        ("Talk or type.", "Hold F8 to speak, or just write. The microphone stays off until you turn it on.", "listening"),
        ("You stay in control.", "Before I send, save, open or delete anything, I show you exactly what will happen and wait "
                                 "for your answer.", "working"),
        ("Your data, your call.", "Chats, memories and documents are stored on this computer. Questions go to the AI providers you "
                                  "set up, and document text only after you allow it.", "thinking"),
    )

    def __init__(self, parent):
        super().__init__(parent)
        self.sky = Horizon(self)
        self.orb = Orb(230)
        self.orb.setFixedSize(230, 230)
        self.title, self.text, self.count = label("", "hero"), label("", "muted", wrap=True), label("", "small")
        self.title.setAlignment(Qt.AlignCenter)
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setFixedSize(460, 64)
        self.demo = label("Demo mode: everything is simulated with sample data", "demo")
        self.demo.setVisible(get_settings().demo_mode)
        self.next_btn = button("Next", self._next, "primary")
        self.skip_btn = button("Skip", lambda: self._finish(False), "quiet")
        box = column(None, self.orb, self.title, 4, self.text, self.demo, 8, row(None, self.skip_btn, self.next_btn, None), self.count, None, spacing=8)
        for w in (self.orb, self.text, self.demo, self.count):
            box.setAlignment(w, Qt.AlignHCenter)
        self.setLayout(box)
        self.step = 0

    def place(self):
        """The world stands on the horizon, and the sun comes up a little more with every step."""
        self.sky.setGeometry(self.rect())
        self.sky.lower()
        later(self, lambda: self.sky.move_to(self.orb.geometry().center().y() + 82, .55 + .15 * self.step), 30)

    def paintEvent(self, _):
        pass  # the horizon covers everything

    def open(self):
        self._show(0)
        super().open()
        self.next_btn.setFocus()

    def _show(self, step):
        self.step = step
        title, text, state = self.STEPS[step]
        self.title.setText(title.format(name=get_settings().assistant_name))
        self.text.setText(text)
        self.orb.simulated = True
        self.orb.set_state(state)
        self.sky.set_colors(SKIES[("night", "day", "dusk", "dawn")[step]])
        if self.isVisible():
            self.place()
        self.count.setText(f"{step + 1} of {len(self.STEPS)}")
        last = step == len(self.STEPS) - 1
        self.next_btn.setText("Show me around" if last else "Next")
        self.skip_btn.setText("Start using David" if last else "Skip")

    def _next(self):
        self._show(self.step + 1) if self.step < len(self.STEPS) - 1 else self._finish(True)

    def _finish(self, tour):
        theme.set_pref("welcomed", True)
        self.hide()
        self.finished.emit(tour)

    def close_(self):
        self._finish(False)


class Tour(Overlay):
    """Points at real parts of the window, one at a time."""

    def __init__(self, parent):
        super().__init__(parent)
        self.steps, self.at = [], 0
        self.title, self.text = label("", "section"), label("", "muted", wrap=True)
        self.count = label("", "small")
        self.next_btn = button("Next", lambda: self._go(self.at + 1), "primary")
        self.back_btn = button("Back", lambda: self._go(self.at - 1))
        self.card = frame(column(self.title, self.text, row(self.count, None, button("End", self.close_, "quiet"), self.back_btn,
                                                            self.next_btn), spacing=8, margins=(18, 15, 14, 13)), "overlay")
        self.card.setParent(self)
        self.card.setFixedWidth(370)

    def start(self, steps):
        self.steps = steps
        self.at = 0
        self.open()
        self._go(0)

    def _go(self, at):
        if at >= len(self.steps):
            self.close_()
            return
        self.at = max(0, at)
        target, title, text = self.steps[self.at]
        self.title.setText(title)
        self.text.setText(text)
        self.count.setText(f"{self.at + 1} of {len(self.steps)}")
        self.back_btn.setVisible(self.at > 0)
        self.next_btn.setText("Done" if self.at == len(self.steps) - 1 else "Next")
        self.place()
        self.next_btn.setFocus()

    def _hole(self):
        target = self.steps[self.at][0]
        return QRect(target.mapTo(self.parentWidget(), QPoint(0, 0)), target.size()).adjusted(-5, -5, 5, 5)

    def place(self):
        if not self.steps:
            return
        self.card.layout().activate()
        self.card.setFixedHeight(self.card.layout().totalHeightForWidth(self.card.width()) if self.card.layout().hasHeightForWidth()
                                 else self.card.sizeHint().height())
        hole, size = self._hole(), self.card.size()
        x = hole.right() + 16
        y = hole.top()
        if x + size.width() > self.width() - 16:  # no room beside it, so above or below
            x = hole.center().x() - size.width() // 2
            y = hole.top() - size.height() - 16 if hole.top() > size.height() + 30 else hole.bottom() + 16
        self.card.move(max(16, min(x, self.width() - size.width() - 16)), max(56, min(y, self.height() - size.height() - 16)))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        hole = QPainterPath()
        if self.steps:
            hole.addRoundedRect(QRectF(self._hole()), 10, 10)
        p.fillPath(path.subtracted(hole), color("#05060A", .72))
        p.setPen(QColor(T.accent))
        p.drawPath(hole)


class DropHint(Overlay):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = theme.font(20, 63)
        p.setFont(f)
        p.setPen(QColor(T.text))
        p.drawText(self.rect().adjusted(0, 40, 0, 40), Qt.AlignCenter, "Drop to add to Knowledge")
        draw_icon(p, "book", QRectF(self.rect()).adjusted(0, -30, 0, -30), T.cyan, 40)
