"""Documents: add, choose, ask, compare."""
from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QCheckBox, QFileDialog, QFrame, QLineEdit, QWidget

from Backend.Assistant import remove_documents, select_documents, selected_documents, submit
from Backend.Config import get_settings
from Backend.Documents import Store
from Backend.Documents.Extract import SUPPORTED_TYPES
from Backend.EventBus import bus
from Frontend.messages import AssistantMessage, FileBadge
from Frontend.pages.chat import attach_files, file_filter
from Frontend.theme import T, color, draw_icon
from Frontend.widgets import (
    Confirm, Elided, IconButton, Page, ProgressLine, Segmented, button, clear, column, frame, label, row,
)

SHORTCUTS = (("Summarize", "summarize this document", "book"), ("Study notes", "make study notes from this document", "edit"),
             ("Key points", "list the key points of this document", "tasks"),
             ("Practice questions", "generate practice questions from this document", "help"))


class DropZone(QWidget):
    def __init__(self, choose):
        super().__init__()
        self.setFixedHeight(84)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Add documents")
        self._choose, self._hot = choose, False

    def enterEvent(self, _):
        self._hot = True
        self.update()

    def leaveEvent(self, _):
        self._hot = False
        self.update()

    def mouseReleaseEvent(self, _):
        self._choose()

    def keyPressEvent(self, event):
        self._choose() if event.key() in (Qt.Key_Return, Qt.Key_Space) else super().keyPressEvent(event)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hot = self._hot or self.hasFocus()
        p.setPen(QPen(QColor(T.accent if hot else T.line), 1.3, Qt.DashLine))
        p.setBrush(color(T.accent, .06 if hot else .0))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        draw_icon(p, "plus", QRectF(0, 12, self.width(), 24), T.accent if hot else T.soft, 20)
        p.setPen(QColor(T.soft))
        p.drawText(QRectF(0, 36, self.width(), 20), Qt.AlignCenter, "Drop files here, or click to choose")
        p.setPen(QColor(T.muted))
        f = p.font()
        f.setPixelSize(12)
        p.setFont(f)
        p.drawText(QRectF(0, 56, self.width(), 18), Qt.AlignCenter, "PDF, DOCX, PPTX, TXT, CSV, PNG, JPG")


class DocumentRow(QFrame):
    def __init__(self, doc, checked, changed):
        super().__init__()
        self.doc = doc
        self.box = QCheckBox()
        self.box.setChecked(checked)
        self.box.setAccessibleName(f"Use {doc.name}")
        self.box.toggled.connect(lambda *_: changed())
        name = Elided(doc.name, mode=Qt.ElideMiddle)
        remove = IconButton("trash", "Remove from the index. Your file is not deleted", self._ask, 30, 15)
        self.confirm = Confirm("Remove", "Remove now?")
        self.confirm.confirmed.connect(lambda: remove_documents([doc.id]))
        self.confirm.hide()
        self._remove = remove
        details = f"{doc.passages} passage{'s' if doc.passages != 1 else ''}"
        pages = doc.metadata.get("pages") or doc.metadata.get("slides")
        if pages:
            details = f"{pages} pages, {details}"
        self.setLayout(row(self.box, FileBadge(doc.name), column(name, label(details, "small"), spacing=0),
                           self.confirm, remove, spacing=10, margins=(4, 6, 2, 6)))
        self.layout().setStretch(2, 1)

    def _ask(self):
        self.confirm.setVisible(self.confirm.isHidden())

    def mousePressEvent(self, _):
        self.box.toggle()


class KnowledgePage(Page):
    def __init__(self, bridge):
        super().__init__("Knowledge", "Questions are answered from the documents you tick, with sources you can open.")
        self.rows, self._waiting = [], False
        # Library
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter documents")
        self.filter.textChanged.connect(self._filter)
        self.list = column(spacing=0)
        self.empty = label("Your library is empty. Files are indexed on this computer and never uploaded for indexing.",
                           "muted", wrap=True)
        self.progress, self.progress_text = ProgressLine(), Elided("", "small")
        self.progress_text.hide()
        self.count = label("", "small")
        self.delete_all = Confirm("Remove all", "Remove all from the index?")
        self.delete_all.confirmed.connect(lambda: remove_documents(None))
        library = QWidget()
        library.setLayout(column(DropZone(self.choose), self.progress_text, self.progress, self.filter, self.empty,
                                 self.list, row(self.count, None, self.delete_all), None, spacing=10))
        # Workspace
        self.mode = Segmented([("ask", "Ask"), ("search", "Find passages")])
        self.mode.changed.connect(self._mode)
        self.input = QLineEdit()
        self.input.returnPressed.connect(self.ask)
        self.ask_btn = button("Ask", self.ask, "primary")
        self.shortcuts = [button(text, lambda q=query: self.send(q), "chip") for text, query, _ in SHORTCUTS]
        self.compare = button("Compare", lambda: self.send("compare both documents"), "chip",
                              tip="Tick at least two documents")
        self.selection = label("", "muted", wrap=True)
        self.privacy = label("", "small", wrap=True)
        self.answer = column()
        self.workspace = QWidget()
        self.workspace.setLayout(column(
            row(self.mode, None), row(self.input, self.ask_btn),
            row(*self.shortcuts, self.compare, None, spacing=6), self.selection, self.answer, self.privacy, None, spacing=12))
        self.columns = row(library, self.workspace, spacing=40)
        self.columns.setStretch(0, 38)
        self.columns.setStretch(1, 62)
        self.body.addLayout(self.columns)
        bridge.documents.connect(self.reload)
        bridge.status.connect(self.show_status)
        bridge.message.connect(self.show_message)
        bridge.meta.connect(lambda meta: setattr(self, "_kind", meta.get("kind", "")))
        bridge.stream.connect(lambda text, _: self._waiting and self._show(text, "document", False))
        bridge.conversation.connect(self.forget)
        bridge.private.connect(lambda _: self.forget())
        self._kind = ""
        self._mode("ask")
        self.reload()

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add documents", "", file_filter("Documents", SUPPORTED_TYPES))
        if paths:
            attach_files(paths)

    def reload(self):
        documents, chosen = Store.documents(), set(selected_documents())
        clear(self.list)
        self.rows = [DocumentRow(d, d.id in chosen, self._changed) for d in documents]
        for r in self.rows:
            self.list.addWidget(r)
        self.empty.setVisible(not documents)
        self.filter.setVisible(len(documents) > 4)
        self.delete_all.setVisible(bool(documents))
        self.count.setText(f"{len(documents)} document{'s' if len(documents) != 1 else ''}" if documents else "")
        self._filter(self.filter.text())
        self._show_selection()

    def _filter(self, text):
        for r in self.rows:
            r.setVisible(text.lower() in r.doc.name.lower())

    def _changed(self):
        select_documents([r.doc.id for r in self.rows if r.box.isChecked()])

    def _show_selection(self):
        count = len(selected_documents())
        self.selection.setText("" if count else "Tick a document on the left to start." if self.rows
                               else "Add a document to start.")
        self.selection.setVisible(not count)
        for b in (*self.shortcuts, self.ask_btn, self.input):
            b.setEnabled(bool(count))
        self.compare.setEnabled(count >= 2)

    def _mode(self, mode):
        ask = mode == "ask"
        self.input.setPlaceholderText("Ask a question about the ticked documents" if ask
                                      else "Find passages about a topic")
        self.ask_btn.setText("Ask" if ask else "Find")
        self.privacy.setText(
            "Demo mode: matches are real and found on this computer. Written answers are simulated." if get_settings().demo_mode
            else "David asks before any document text is sent to an AI provider." if ask
            else "Searching happens on this computer. No AI provider is used.")

    def ask(self):
        text = self.input.text().strip()
        if text:
            self.send(text if self.mode.value == "ask" else f"search for {text}")
            self.input.clear()

    def send(self, query):
        self._waiting = True
        self._show("", "", False)
        submit(query)

    def _show(self, text, kind, final=True):
        if final or not self.answer.count():
            clear(self.answer)
            self.view = AssistantMessage(live=not final)
            self.answer.addWidget(self.view)
        if text:
            self.view.set_text(text, kind, final)
        else:
            self.view.waiting("Searching your documents")

    def show_message(self, sender, text):
        if self._waiting and sender == "assistant":
            # A permission question is answered in the approval panel; the answer comes afterwards.
            if self._kind == "permission":
                self.view.waiting("Waiting for your decision")
            else:
                self._show(text, self._kind)
                self._waiting = False

    def forget(self):
        self._waiting = False
        clear(self.answer)

    def show_status(self, status):
        indexing = status.startswith("Indexing")
        self.progress.setVisible(indexing)
        self.progress_text.setVisible(indexing)
        self.progress_text.set_text(status.replace(" ...", ""))
        if not bus.busy.is_set() and not indexing and self._waiting and status.startswith("Available"):
            self._waiting = False
