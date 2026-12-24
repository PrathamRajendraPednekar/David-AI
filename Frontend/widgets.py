"""Reusable controls shared by every page."""
import math
import re
from collections import deque

from PyQt5.QtCore import (
    QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl, QVariantAnimation, pyqtSignal,
)
from PyQt5.QtGui import (
    QColor, QDesktopServices, QFont, QFontMetrics, QFontMetricsF, QPainter, QPen, QTextBlockFormat, QTextCharFormat,
    QTextCursor, QTextDocument, QTextFormat, QTextFrameFormat, QTextOption,
)
from PyQt5.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
)

from Backend.Config import get_settings
from Frontend import theme
from Frontend.theme import T, color, draw_icon, font, mix


def label(text="", role="", wrap=False, selectable=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    if role:
        w.setProperty("role", role)
    if role in ("pill", "demo", "key"):
        w.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    if wrap:
        w.setWordWrap(True)
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
    if selectable:
        w.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return w


def later(widget, action, ms=0):
    """Run once after ms, unless the widget is gone by then."""
    timer = QTimer(widget)
    timer.setSingleShot(True)
    timer.timeout.connect(action)
    timer.timeout.connect(timer.deleteLater)
    timer.start(ms)


def set_role(widget, role):
    widget.setProperty("role", role)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def button(text, slot=None, kind="", icon=None, tip=""):
    b = QPushButton(f" {text}" if icon else text)
    b.setCursor(Qt.PointingHandCursor)
    if kind:
        b.setProperty("kind", kind)
    if icon:
        b.setIcon(theme.icon(icon, T.ink if kind == "primary" else T.bad if kind == "danger" else T.soft, 16))
    if tip:
        b.setToolTip(tip)
    if slot:
        b.clicked.connect(lambda *_: slot())
    return b


def row(*items, spacing=8, margins=(0, 0, 0, 0)):
    return _fill(QHBoxLayout(), items, spacing, margins)


def column(*items, spacing=8, margins=(0, 0, 0, 0)):
    return _fill(QVBoxLayout(), items, spacing, margins)


def _fill(box, items, spacing, margins):
    """None adds stretch, an int adds space."""
    box.setSpacing(spacing)
    box.setContentsMargins(*margins)
    for item in items:
        if item is None:
            box.addStretch(1)
        elif isinstance(item, int):
            box.addSpacing(item)
        elif isinstance(item, QWidget):
            box.addWidget(item)
        else:
            box.addLayout(item)
    return box


def ruled(lines):
    """Rows with a hairline between them, which guides the eye across a wide page."""
    result = []
    for line in lines:
        if result:
            rule = QFrame()
            rule.setObjectName("rule")
            rule.setFixedHeight(1)
            result.append(rule)
        result.append(line)
    return result


def prose(text, role="muted"):
    """Wrapped text at a comfortable reading width, aligned left."""
    w = label(text, role, wrap=True)
    w.setMaximumWidth(680)
    box = row()
    box.addWidget(w, 1000)
    box.addStretch(1)
    return box


def frame(layout, name="panel"):
    f = QFrame()
    f.setObjectName(name)
    f.setLayout(layout)
    return f


def clear(box):
    while box.count():
        item = box.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())


def animate(owner, start, end, step, done=None, ms=180):
    """Run step(value) from start to end. Jumps to the end when motion is reduced."""
    if theme.reduced_motion() or not owner.isVisible():
        step(end)
        if done:
            done()
        return None
    a = QVariantAnimation(owner)
    a.setStartValue(float(start))
    a.setEndValue(float(end))
    a.setDuration(ms)
    a.setEasingCurve(QEasingCurve.OutQuart)
    a.valueChanged.connect(step)
    if done:
        a.finished.connect(done)
    a.start(QVariantAnimation.DeleteWhenStopped)
    return a


class IconButton(QAbstractButton):
    """An icon with a tooltip, a soft hover fade and a visible focus ring."""

    def __init__(self, icon, tip, slot=None, size=34, glyph=18, tint=None, text=""):
        super().__init__()
        self.icon_name, self.glyph, self.tint, self._glow = icon, glyph, tint, 0.0
        self._fill = None
        self.setText(text)
        self.setToolTip(tip)
        self.setAccessibleName(text or tip)
        self.setCursor(Qt.PointingHandCursor)
        self._height = size
        self.setFixedHeight(size)
        self.setMinimumWidth(size)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if slot:
            self.clicked.connect(lambda *_: slot())

    def set_icon(self, name, tip=None, tint=None, fill=None):
        self.icon_name, self.tint, self._fill = name, tint, fill
        if tip:
            self.setToolTip(tip)
            self.setAccessibleName(tip)
        self.update()

    def sizeHint(self):
        extra = QFontMetrics(self.font()).horizontalAdvance(self.text()) + 14 if self.text() else 0
        return QSize(self._height + extra, self._height)

    def _fade(self, value):
        self._glow = value
        self.update()

    def enterEvent(self, _):
        animate(self, self._glow, 1, self._fade, ms=120)

    def leaveEvent(self, _):
        animate(self, self._glow, 0, self._fade, ms=160)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = r.height() / 2 if self._fill else 8
        p.setPen(QPen(QColor(T.accent), 1.5) if self.hasFocus() else Qt.NoPen)
        if self._fill:
            base = QColor(self._fill if self.isEnabled() else T.raised)
            p.setBrush(base.darker(112) if self.isDown() else mix(base, T.text, .12 * self._glow))
        else:
            p.setBrush(color(T.line if self.isDown() else T.hover, 1 if self.isChecked() or self.isDown() else self._glow))
        p.drawRoundedRect(r, radius, radius)
        tint = self.tint or (T.text if self.isChecked() else mix(T.muted, T.text, self._glow).name())
        if not self.isEnabled():
            tint = mix(T.muted, T.bg, .5).name()
        draw_icon(p, self.icon_name, QRectF(0, 0, self._height, self._height), tint, self.glyph)
        if self.text():
            p.setPen(QColor(tint))
            p.setFont(self.font())
            p.drawText(QRectF(self._height - 2, 0, self.width(), self.height()), Qt.AlignVCenter, self.text())


class Toggle(QAbstractButton):
    def __init__(self, checked=False, slot=None, name=""):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(40, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(name)
        self._at = float(checked)
        self.toggled.connect(lambda on: animate(self, self._at, float(on), self._move))
        if slot:
            self.toggled.connect(slot)

    def _move(self, value):
        self._at = value
        self.update()

    def show_value(self, checked):
        """Reflect a change made elsewhere without announcing it again."""
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self._move(float(checked))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(T.text), 1.5) if self.hasFocus() else QPen(mix(T.muted, T.accent, self._at), 1))
        p.setBrush(mix(T.raised, T.accent, self._at))
        p.drawRoundedRect(QRectF(1, 2, 38, 20), 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(mix(T.soft, T.ink, self._at))
        p.drawEllipse(QPointF(11 + 18 * self._at, 12), 6.5, 6.5)


class Segmented(QWidget):
    """A small group of exclusive choices."""
    changed = pyqtSignal(str)

    def __init__(self, options, current=None):
        super().__init__()
        self.buttons = {}
        box = row(spacing=2, margins=(3, 3, 3, 3))
        for value, text in options:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setProperty("kind", "segment")
            b.clicked.connect(lambda _, v=value: self.select(v, True))
            self.buttons[value] = b
            box.addWidget(b)
        self.setLayout(box)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.select(current or options[0][0])

    def select(self, value, announce=False):
        self.value = value
        for v, b in self.buttons.items():
            b.setChecked(v == value)
        if announce:
            self.changed.emit(value)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(T.line), 1))
        p.setBrush(QColor(T.surface))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 9, 9)


class Elided(QLabel):
    """One line of text that shortens itself and shows the rest in a tooltip."""

    def __init__(self, text="", role="", mode=Qt.ElideRight):
        super().__init__()
        self._full, self._mode = text, mode
        self.setTextFormat(Qt.PlainText)
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(20)
        self._fit()

    def set_text(self, text):
        self._full = text
        self.updateGeometry()
        self._fit()

    def full_text(self):
        return self._full

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 24, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(20, super().minimumSizeHint().height())

    def _fit(self):
        inner = self.contentsRect().width()
        shown = self.fontMetrics().elidedText(" ".join(self._full.split()), self._mode, max(10, inner))
        self.setText(shown)
        self.setToolTip(self._full if shown != self._full else "")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class Waveform(QWidget):
    """Recent loudness as bars, newest in the middle. Flat when there is no audio."""

    def __init__(self, bars=56):
        super().__init__()
        self.values = deque([0.0] * bars, maxlen=bars)
        self.tint = T.cyan
        self.setFixedHeight(52)
        self.setMinimumWidth(160)
        self.setAccessibleName("Audio level")

    def push(self, value):
        self.values.append(value)
        if self.isVisible():
            self.update()

    def reset(self):
        self.values.extend([0.0] * self.values.maxlen)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        n = len(self.values)
        gap = self.width() / n
        recent = list(self.values)[::-1]
        for i in range(n):
            value = recent[int(abs(i - (n - 1) / 2))]
            edge = math.sin(math.pi * (i + .5) / n) ** .6
            h = max(3, value * edge * self.height())
            p.setBrush(color(mix(T.line, self.tint, min(1, .25 + value * 1.5)) if value > .01 else T.line))
            p.drawRoundedRect(QRectF(i * gap + gap * .28, (self.height() - h) / 2, gap * .44, h), 1.5, 1.5)


class ProgressLine(QWidget):
    """A thin moving line for work of unknown length."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(3)
        self._at = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def showEvent(self, _):
        if not theme.reduced_motion():
            self._timer.start(33)

    def hideEvent(self, _):
        self._timer.stop()

    def _tick(self):
        self._at = (self._at + .012) % 1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.line))
        p.drawRoundedRect(QRectF(self.rect()), 1.5, 1.5)
        p.setBrush(QColor(T.accent))
        if theme.reduced_motion():
            p.drawRoundedRect(QRectF(0, 0, self.width() * .5, 3), 1.5, 1.5)
        else:
            size = self.width() * .28
            p.drawRoundedRect(QRectF(self._at * (self.width() + size) - size, 0, size, 3), 1.5, 1.5)


class TextView(QTextBrowser):
    """Read-only text as tall as its content. Shows Markdown without HTML, images or remote content."""
    cited = pyqtSignal(int)

    def __init__(self, shrink=0, tint=None):
        super().__init__()
        self._shrink, self._tint = shrink, tint
        self.setOpenLinks(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.document().setDocumentMargin(0)
        self.viewport().setAutoFillBackground(False)
        self.anchorClicked.connect(self._open)
        self.highlighted[QUrl].connect(lambda url: self.setToolTip(url.toString() if url.scheme().startswith("http") else ""))
        if not shrink:
            self.setMinimumWidth(60)
        # A size change made while Qt is arranging widgets can get lost and leave text cut off,
        # so it happens right after instead.
        self._refit = QTimer(self)
        self._refit.setSingleShot(True)
        self._refit.setInterval(0)
        self._refit.timeout.connect(self._fit)

    def loadResource(self, kind, url):
        return None  # a reply must not be able to load files or web content

    def _open(self, url):
        if url.scheme() == "cite":
            self.cited.emit(int(url.path()))
        elif url.scheme() in ("http", "https") and not get_settings().demo_mode:
            QDesktopServices.openUrl(url)

    def set_plain(self, text):
        self.setPlainText(text)
        self._format(False)

    def set_markdown(self, text, citations=()):
        text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)  # images are never loaded
        lines = text.split("\n")
        # A single line break ends a line here, as people expect in a chat.
        text = "\n".join(line + "  " if line.strip() and not line.lstrip().startswith(("|", "#")) else line
                         for line in lines)
        if citations:
            text = re.sub(r"\[(\d+)\](?!\()", lambda m: f"[\\[{m[1]}\\]](cite:{m[1]})"
                          if int(m[1]) in citations else m[0], text)
        self.document().setMarkdown(text, QTextDocument.MarkdownFeatures(
            QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML))
        self._format(True)

    def _format(self, markdown):
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        block = self.document().begin()
        while block.isValid():
            cursor.setPosition(block.position())
            f = QTextBlockFormat()
            f.setLineHeight(100 if cursor.currentTable() else 146, QTextBlockFormat.ProportionalHeight)
            if markdown and not cursor.currentTable():
                level = block.blockFormat().headingLevel()
                f.setTopMargin(0 if not block.position() else 14 if level else 2 if block.textList() else 6)
                f.setBottomMargin(4 if level or block.textList() else 6)
            cursor.mergeBlockFormat(f)
            if markdown:
                spans, it = [], block.begin()
                while not it.atEnd():
                    part = it.fragment()
                    spans.append((part.position(), part.length(), part.charFormat()))
                    it += 1
                for start, length, old in spans:
                    new = QTextCharFormat()
                    if old.isAnchor():
                        new.setForeground(QColor(T.accent))
                        new.setFontUnderline(old.anchorHref().startswith("http"))
                    elif old.hasProperty(QTextFormat.FontFamily):  # Qt gives only code a family of its own
                        new.setFont(font(13, family=T.mono), QTextCharFormat.FontPropertiesAll)
                        new.setForeground(QColor(T.cyan))
                    elif block.blockFormat().headingLevel():
                        new.setProperty(QTextCharFormat.FontSizeAdjustment, 1 if block.blockFormat().headingLevel() < 3 else 0)
                        new.setFontWeight(QFont.DemiBold)
                    elif old.fontWeight() > QFont.Normal:
                        new.setFontWeight(QFont.DemiBold)
                    cursor.setPosition(start)
                    cursor.setPosition(start + length, QTextCursor.KeepAnchor)
                    cursor.mergeCharFormat(new)
            block = block.next()
        for item in self.document().rootFrame().childFrames():
            if hasattr(item, "rows"):
                f = item.format()
                f.setCellPadding(9)
                f.setCellSpacing(0)
                f.setBorder(0)
                f.setBorderCollapse(True)
                f.setTopMargin(6)
                f.setBottomMargin(8)
                item.setFormat(f)
                for r in range(item.rows()):  # rules between rows only, so the data stands out
                    for c in range(item.columns()):
                        cell = item.cellAt(r, c)
                        rule = cell.format().toTableCellFormat()
                        rule.setBottomBorder(1)
                        rule.setBottomBorderStyle(QTextFrameFormat.BorderStyle_Solid)
                        rule.setBottomBorderBrush(QColor(T.line))
                        cell.setFormat(rule)
                        if r == 0:
                            part = cell.firstCursorPosition()
                            part.setPosition(cell.lastCursorPosition().position(), QTextCursor.KeepAnchor)
                            head = QTextCharFormat()
                            head.setForeground(QColor(T.muted))
                            part.mergeCharFormat(head)
        if self._tint:
            cursor.select(QTextCursor.Document)
            tint = QTextCharFormat()
            tint.setForeground(QColor(self._tint))
            cursor.mergeCharFormat(tint)
        cursor.endEditBlock()
        self._fit()

    def _fit(self):
        d = self.document()
        if self._shrink:
            d.setTextWidth(-1)
            width = min(self._shrink, math.ceil(d.idealWidth()) + 2)
            if self.width() != width:
                self.setFixedWidth(width)
            d.setTextWidth(width)
        else:
            d.setTextWidth(self.viewport().width())
        height = math.ceil(d.size().height()) + 2
        if height != self.height() or self.minimumHeight() != height:
            self.setFixedHeight(height)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:  # the stylesheet font arrives after the text was measured
            self._refit.start()

    def set_limit(self, width):
        if self._shrink and width != self._shrink:
            self._shrink = max(120, width)
            self._refit.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._shrink and event.size().width() != event.oldSize().width():
            self._refit.start()

    def wheelEvent(self, event):
        event.ignore()  # the page scrolls, not this text


_KEYWORDS = ("and as assert async await break case catch class const continue def default del do elif else enum except "
             "export extends false False finally fn for from func function global if implements import in interface is "
             "lambda let match new None nonlocal not null or pass private public raise return self static struct super "
             "switch this throw True true try type var void while with yield").split()
_CODE = re.compile(r"(?P<comment>#[^\n]*|//[^\n]*|/\*.*?\*/)|(?P<string>\"\"\".*?\"\"\"|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*')"
                   rf"|(?P<keyword>\b(?:{'|'.join(_KEYWORDS)})\b)|(?P<number>\b\d[\d._]*\b)|(?P<call>\b\w+(?=\())", re.S)


class CodeBlock(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("inset")
        self.language = label("code", "small")
        self.copy = button("Copy", self._copy, "quiet", "copy")
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setFont(font(13, family=T.mono))
        self.text.setStyleSheet(f"font-family:'{T.mono}';font-size:13px;")
        self.text.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text.wheelEvent = lambda e: e.ignore()
        self.setLayout(column(row(self.language, None, self.copy, margins=(14, 4, 6, 0)), self.text,
                              spacing=0, margins=(0, 0, 0, 6)))
        self.text.setViewportMargins(10, 0, 10, 0)

    def set_code(self, language, code):
        self.language.setText(language or "code")
        if code == self.text.toPlainText():
            return
        self.text.setPlainText(code)
        cursor = QTextCursor(self.text.document())
        tints = {"comment": T.muted, "string": T.ok, "keyword": T.violet, "number": T.warn, "call": T.accent}
        cursor.beginEditBlock()
        for match in _CODE.finditer(code[:20000]):
            f = QTextCharFormat()
            f.setForeground(QColor(tints[match.lastgroup]))
            cursor.setPosition(match.start())
            cursor.setPosition(match.end(), QTextCursor.KeepAnchor)
            cursor.mergeCharFormat(f)
        cursor.endEditBlock()
        lines = code.count("\n") + 1
        # Measured with the font itself: the widget may not have its stylesheet font yet.
        self.text.setFixedHeight(math.ceil(lines * QFontMetricsF(font(13, family=T.mono)).lineSpacing()) + 30)

    def _copy(self):
        copy_text(self.text.toPlainText(), self.copy)


def copy_text(text, b=None):
    QApplication.clipboard().setText(text)
    if b is not None:
        old = b.text()
        if old != " Copied":
            b.setText(" Copied")
            later(b, lambda: b.setText(old), 1400)


class Page(QWidget):
    """A scrolling page with a title and a centered column."""

    def __init__(self, title, subtitle="", width=960):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.header = row(column(label(title, "title"), *([label(subtitle, "muted", wrap=True)] if subtitle else []),
                                 spacing=3), spacing=10)
        self.header.setStretch(0, 1)
        self.body = QVBoxLayout()
        self.body.setSpacing(18)
        inner = QWidget()
        inner.setMaximumWidth(width)
        inner.setLayout(column(self.header, self.body, None, spacing=22, margins=(0, 0, 0, 0)))
        canvas = QWidget()
        canvas.setObjectName("canvas")
        box = row(margins=(32, 24, 32, 32))
        box.addStretch(1)
        box.addWidget(inner, 1000)
        box.addStretch(1)
        canvas.setLayout(box)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(canvas)
        self.setLayout(column(self.scroll))


class Confirm(QPushButton):
    """A button that asks once more in place, instead of opening a dialog."""
    confirmed = pyqtSignal()

    def __init__(self, text, question="Click again to confirm", icon="trash"):
        super().__init__(text)
        self._text, self._question, self._armed = f" {text}", question, False
        self.setText(self._text)
        self.setProperty("kind", "danger")
        self.setCursor(Qt.PointingHandCursor)
        self._icon = icon
        self.setIcon(theme.icon(icon, T.muted, 16))
        self.clicked.connect(self._press)

    def _press(self):
        if self._armed:
            self._reset()
            self.confirmed.emit()
        else:
            self._armed = True
            self.setText(f" {self._question}")
            self._paint()
            later(self, self._reset, 4000)

    def _reset(self):
        was, self._armed = self._armed, False
        self.setText(self._text)
        if was:
            self._paint()

    def _paint(self):
        """Red only once a second click would really delete something."""
        self.setProperty("armed", "true" if self._armed else "false")
        self.setIcon(theme.icon(self._icon, T.bad if self._armed else T.muted, 16))
        self.style().unpolish(self)
        self.style().polish(self)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._reset()


class Toasts(QWidget):
    """Short messages in the upper right corner, clear of the approval buttons."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.box = column(spacing=8)
        self.setLayout(column(self.box, None))
        self.setFixedWidth(360)
        parent.installEventFilter(self)
        self.hide()

    def show_text(self, text):
        while self.box.count() > 2:
            self._drop(self.box.itemAt(0).widget())
        text = " ".join(text.split())
        toast = frame(column(label(text if len(text) < 220 else text[:217] + "...", wrap=True), margins=(14, 10, 14, 10)), "overlay")
        self.box.addWidget(toast)
        self._place()
        self.show()
        self.raise_()
        later(toast, lambda: self._drop(toast), min(9000, 3500 + 35 * len(text)))

    def _drop(self, toast):
        self.box.removeWidget(toast)
        toast.hide()
        toast.deleteLater()
        if not self.box.count():
            self.hide()

    def _place(self):
        parent = self.parentWidget()
        self.setGeometry(parent.width() - self.width() - 20, 60, self.width(), max(0, parent.height() - 80))

    def eventFilter(self, _, event):
        if event.type() == QEvent.Resize:
            self._place()
        return False
