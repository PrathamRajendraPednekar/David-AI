"""How one message looks: text, code, sources, actions."""
import re

from PyQt5.QtCore import QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QFrame, QSizePolicy, QVBoxLayout, QWidget

from Backend.Demo import DEMO_LABEL
from Frontend.orb import Orb
from Frontend.theme import Logo, T, color, draw_icon
from Frontend.widgets import (
    CodeBlock, Elided, IconButton, TextView, button, clear, column, copy_text, label, row, set_role,
)

_SOURCE = re.compile(r'^\[(\d+)\] (.+?): "(.*)"$', re.M)
_NAME = re.compile(r"^(.+?\.(?:pdf|docx|pptx|txt|csv|png|jpe?g))(?:, (.*))?$", re.I)
_FENCE = re.compile(r"^```[ \t]*([\w+#.-]*)[^\n]*\n(.*?)(?:^```[ \t]*$|\Z)", re.M | re.S)
_DEMO = re.compile(rf"^{re.escape(DEMO_LABEL)}(?: Simulated(?: response)?:)?\s*")
MARKDOWN = ("chat", "content", "document", "demo", "")


def without_label(text):
    """Remove demo labels where a badge already says it."""
    text = re.sub(rf"{re.escape(DEMO_LABEL)} (?:Simulated: )?", "", _DEMO.sub("", text))
    return re.sub(r"(?m)^([✓✗?–] )(\w)", lambda m: m[1] + m[2].upper(), text)


def split_sources(text):
    """Return (text without the source list, [(number, file, place, excerpt)])."""
    sources = []
    for number, where, excerpt in _SOURCE.findall(text):
        match = _NAME.match(where)
        name, place = match.groups() if match else (where, "")
        sources.append((int(number), name, place or "", excerpt))
    if sources:
        text = re.sub(r"\n*^Sources:\s*$", "", _SOURCE.sub("", text), flags=re.M)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, sources


def file_kind(name):
    """(short label, color) for a file type."""
    kind = name.rsplit(".", 1)[-1].lower() if "." in name else "file"
    return {"pdf": ("PDF", T.bad), "docx": ("DOC", T.accent), "pptx": ("PPT", T.warn), "csv": ("CSV", T.ok),
            "txt": ("TXT", T.soft), "md": ("MD", T.soft)}.get(kind, ("IMG", T.violet) if kind in ("png", "jpg", "jpeg")
                                                              else (kind[:3].upper(), T.muted))


class FileBadge(QWidget):
    def __init__(self, name):
        super().__init__()
        self.text, self.tint = file_kind(name)
        self.setFixedSize(36, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(color(self.tint, .14))
        p.drawRoundedRect(QRectF(self.rect()), 6, 6)
        f = p.font()
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(self.tint))
        p.drawText(self.rect(), Qt.AlignCenter, self.text)


class Source(QFrame):
    """A citation that opens to show the exact quoted text."""

    def __init__(self, number, name, place, excerpt):
        super().__init__()
        self.setObjectName("inset")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(f"Source {number}, {name} {place}")
        self.chevron = IconButton("right", "Show the quoted text", self.toggle, 26, 14)
        self.chevron.setFocusPolicy(Qt.NoFocus)
        self.quote = TextView(tint=T.soft)
        self.quote.set_plain(f"“{excerpt}”")
        self.quote.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.quote.hide()
        title = Elided(name, mode=Qt.ElideMiddle)
        self.setLayout(column(
            row(label(str(number), "pill"), FileBadge(name), title, label(place, "small"), self.chevron, spacing=9),
            self.quote, spacing=6, margins=(10, 5, 6, 5)))

    def toggle(self, open_=None):
        show = self.quote.isHidden() if open_ is None else open_
        self.quote.setVisible(show)
        self.chevron.set_icon("down" if show else "right", "Hide the quoted text" if show else "Show the quoted text")

    def mousePressEvent(self, _):
        self.toggle()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Space):
            self.toggle()
        else:
            super().keyPressEvent(event)


class UserMessage(QWidget):
    def __init__(self, text):
        super().__init__()
        self.text = text
        self.view = TextView(shrink=520)
        self.view.setProperty("role", "reading")
        self.view.set_plain(text)
        bubble = QFrame()
        bubble.setObjectName("bubble")
        bubble.setLayout(column(self.view, margins=(15, 9, 15, 3)))
        bubble.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum)
        self.setLayout(row(None, bubble, margins=(48, 10, 0, 4)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.view.set_limit(min(520, self.width() - 90))


class Notice(QWidget):
    """Information that is not part of an answer."""

    def __init__(self, text, icon="check"):
        super().__init__()
        self.text, self._icon = text, icon
        self.setLayout(row(label(text, "small", wrap=True, selectable=True), margins=(38, 2, 0, 2)))

    def paintEvent(self, _):
        draw_icon(QPainter(self), self._icon, QRectF(10, 0, 18, 22), T.muted, 14)


class AssistantMessage(QWidget):
    regenerate = pyqtSignal()

    def __init__(self, text="", kind="", live=False):
        super().__init__()
        self.text = self.kind = ""
        self.sources, self._parts = [], []
        self.orb = Orb(30) if live else None
        self.mark = self.orb or Logo(22)
        if live:
            self.mark.setFixedSize(30, 30)
            self.mark.set_state("thinking")
        self.pill = label("Simulated", "demo")
        self.pill.hide()
        self.state = label("", "muted")
        self.state.hide()
        self.content = QVBoxLayout()
        self.content.setSpacing(8)
        self.source_box = column(spacing=5)
        self.actions = QWidget()
        self.copy_btn = button("Copy", lambda: copy_text(self.text, self.copy_btn), "action", "copy")
        self.regen_btn = button("Regenerate", self.regenerate.emit, "action", "refresh")
        self.actions.setLayout(row(self.copy_btn, self.regen_btn, None, spacing=2))
        self.actions.hide()
        side = column(self.mark, None, margins=(0, 4, 0, 0))
        side.setAlignment(self.mark, Qt.AlignHCenter)
        holder = QWidget()
        holder.setFixedWidth(30)
        holder.setLayout(side)
        main = column(row(self.pill, None), self.state, self.content, self.source_box, self.actions,
                      spacing=6, margins=(0, 5, 0, 4))
        self.setLayout(row(holder, main, spacing=12, margins=(0, 4, 0, 4)))
        if text:
            self.set_text(text, kind)

    def waiting(self, status):
        """Shown before the first words arrive."""
        self.state.setText(status)
        self.state.setVisible(not self.text)

    def set_text(self, text, kind="", final=True):
        demo = bool(_DEMO.match(text))
        self.text, self.kind = text, kind
        self.pill.setVisible(demo)
        self.state.hide()
        shown = text
        if demo:  # the badge says it once
            shown = re.sub(r"^\S", lambda m: m[0].upper(), without_label(text))
        shown, sources = split_sources(shown)
        numbers = {s[0] for s in sources}
        if kind in MARKDOWN:
            self._show_parts(shown, numbers)
        else:
            self._show_parts(shown, numbers, plain=True)
        if sources != self.sources:
            clear(self.source_box)
            self.source_widgets = {}
            if sources:
                self.source_box.addWidget(label("Sources" if kind == "document" else "Passages", "small"))
            for source in sources:
                widget = Source(*source)
                self.source_widgets[source[0]] = widget
                self.source_box.addWidget(widget)
            self.sources = sources
        if final and self.orb:
            self.orb.hide()
            logo = Logo(22)
            self.mark.parentWidget().layout().insertWidget(0, logo, 0, Qt.AlignHCenter)
            self.mark, self.orb = logo, None
        self.actions.setVisible(final)
        self.set_last(False)

    def _show_parts(self, text, numbers, plain=False):
        parts, at = [], 0
        for match in ([] if plain else _FENCE.finditer(text)):
            parts += [("text", "", text[at:match.start()]), ("code", match[1], match[2].rstrip("\n"))]
            at = match.end()
        parts.append(("text", "", text[at:]))
        parts = [part for part in parts if part[2].strip()]
        # Existing widgets are updated in place, so streaming text does not flicker.
        kinds = [k for k, _, _ in parts]
        keep = 0
        while keep < min(len(kinds), len(self._parts)) and self._parts[keep][0] == kinds[keep]:
            keep += 1
        for _, widget in self._parts[keep:]:
            self.content.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        del self._parts[keep:]
        for kind in kinds[keep:]:
            widget = CodeBlock() if kind == "code" else TextView(tint=T.warn if self.kind == "error" else None)
            if kind == "text":
                widget.setProperty("role", "reading")
                widget.cited.connect(self.open_source)
            self._parts.append((kind, widget))
            self.content.addWidget(widget)
        for (kind, language, body), (_, widget) in zip(parts, self._parts):
            if kind == "code":
                widget.set_code(language, body)
            elif plain:
                widget.set_plain(body.strip())
            else:
                widget.set_markdown(body.strip(), numbers)

    def open_source(self, number):
        if number in getattr(self, "source_widgets", {}):
            self.source_widgets[number].toggle(True)

    def set_last(self, last):
        """Only the newest answer can be written again. A failed one offers another try."""
        failed = self.kind == "error"
        self.regen_btn.setText(" Try again" if failed else " Regenerate")
        self.regen_btn.setVisible(last and (failed or self.kind in ("chat", "document")))
        self.copy_btn.setVisible(not failed)

    def collapse(self):
        """An approval request is shown in full in the approval panel, so the chat keeps one line."""
        set_role(self.state, "muted")
        for _, widget in self._parts:
            widget.hide()
        clear(self.source_box)
        self.sources = []
        self.actions.hide()
        self.state.setText("I need your decision before I continue. The details are in the panel below.")
        self.state.show()
        toggle = button("Show what was asked", None, "action")

        def switch():
            hidden = self._parts[0][1].isHidden() if self._parts else False
            for _, widget in self._parts:
                widget.setVisible(hidden)
            toggle.setText("Hide what was asked" if hidden else "Show what was asked")
        toggle.clicked.connect(switch)
        self.source_box.addLayout(row(toggle, None))


class ImageMessage(QWidget):
    def __init__(self, pixmap, open_page):
        super().__init__()
        view = label()
        view.setPixmap(pixmap)
        self.setLayout(column(view, row(button("Open in Images", open_page, "quiet", "image"), None),
                              margins=(42, 4, 0, 4)))
