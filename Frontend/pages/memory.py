"""What David remembers."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFrame, QLineEdit, QWidget

from Backend import ChatStore, Memory
from Backend.Assistant import set_private_chat
from Backend.Config import get_settings, save_preferences
from Frontend.theme import T
from Frontend.widgets import (
    Confirm, IconButton, Page, Toggle, button, clear, column, frame, label, prose, ruled, row, set_role,
)

PERIODS = ((0, "Until I delete them"), (30, "30 days"), (90, "90 days"), (365, "1 year"))


class MemoryRow(QFrame):
    def __init__(self, memory, page):
        super().__init__()
        self.memory, self.page = memory, page
        self.text = label(memory.text, wrap=True, selectable=True)
        self.input = QLineEdit(memory.text)
        self.input.setMaxLength(Memory.MAX_LENGTH)
        self.input.returnPressed.connect(self.save)
        self.input.hide()
        self.edit_btn = IconButton("edit", "Edit", self.edit, 30, 15)
        self.forget_btn = Confirm("Forget", "Forget it?")
        self.forget_btn.setStyleSheet("padding:4px 10px;")
        self.forget_btn.confirmed.connect(self.forget)
        self.setLayout(row(self.text, self.input, self.edit_btn, self.forget_btn, spacing=8, margins=(2, 7, 0, 7)))
        self.layout().setStretch(0, 1)

    def edit(self):
        editing = self.input.isHidden()
        if not editing:
            self.save()
            return
        self.text.hide()
        self.input.show()
        self.input.setFocus()
        self.edit_btn.set_icon("check", "Save")

    def save(self):
        self.page.change(lambda: Memory.edit(self.memory.id, self.input.text()))

    def forget(self):
        self.page.change(lambda: Memory.forget(self.memory.id))


class MemoryPage(Page):
    def __init__(self, bridge):
        super().__init__("Memory", "David remembers only what you ask it to.")
        s = get_settings()
        self.enabled = Toggle(s.memory_enabled, self._enable, "Use memory")
        self.private = Toggle(ChatStore.is_private(), set_private_chat, "Private chat")
        self.input = QLineEdit()
        self.input.setPlaceholderText("For example: I prefer short answers")
        self.input.setMaxLength(Memory.MAX_LENGTH)
        self.input.returnPressed.connect(self.add)
        self.add_btn = button("Remember", self.add, "primary")
        self.result = label("", "small", wrap=True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search memories")
        self.search.textChanged.connect(self._filter)
        self.list = column(spacing=0)
        self.empty = label("", "muted", wrap=True)
        self.forget_all = Confirm("Forget everything", "Forget all memories?")
        self.forget_all.confirmed.connect(lambda: self.change(Memory.clear))
        self.keep_memories = self._period("memory_retention_days", Memory.apply_retention)
        self.keep_history = self._period("history_retention_days", ChatStore.apply_retention)
        switches = column(
            row(column(label("Use memory"), label("Relevant memories are added to your questions.", "small"), spacing=1), None, self.enabled),
            row(column(label("Private chat"), label("Nothing from this conversation is saved. Turning it off discards the chat.", "small"),
                       spacing=1), None, self.private), spacing=14, margins=(18, 16, 18, 16))
        self.body.addWidget(frame(switches))
        self.body.addLayout(column(row(self.input, self.add_btn), self.result, spacing=6))
        self.body.addLayout(column(row(label("Saved memories", "section"), None, self.search, self.forget_all),
                                   self.list, self.empty, spacing=8))
        self.body.addLayout(column(
            label("How long to keep things", "section"),
            row(label("Memories"), None, self.keep_memories),
            row(label("Past chats and task history"), None, self.keep_history),
            label("Applied when David starts.", "small"), spacing=10))
        self.body.addLayout(column(
            label("What is stored", "section"),
            prose("Memories sit in a small database on this computer. Passwords, card numbers, contact details and text "
                  "from your documents are refused, though these checks can miss things. A few relevant memories are sent "
                  "to your AI provider with ordinary questions, never with document questions."), spacing=6))
        bridge.message.connect(lambda *_: self.reload())
        bridge.private.connect(self._show_private)
        self._show_private(ChatStore.is_private())

    def _period(self, name, apply):
        box = QComboBox()
        current = getattr(get_settings(), name)
        for days, text in PERIODS:
            box.addItem(text, days)
        if box.findData(current) < 0:
            box.addItem(f"{current} days", current)
        box.setCurrentIndex(box.findData(current))
        box.setMinimumWidth(180)
        box.activated.connect(lambda _: save_preferences(**{name: box.currentData()}))
        return box

    def showEvent(self, event):
        super().showEvent(event)
        self.enabled.show_value(get_settings().memory_enabled)
        self.reload()

    def _enable(self, on):
        save_preferences(memory_enabled=on)
        self._show_private(ChatStore.is_private())

    def _show_private(self, private):
        self.private.show_value(private)
        usable = not private and get_settings().memory_enabled
        self.input.setEnabled(usable)
        self.add_btn.setEnabled(usable)
        self._say("" if usable else "Memory is paused during a private chat." if private
                  else "Memory is off. Saved memories are kept but not used.")

    def _say(self, text, role="small"):
        self.result.setText(text)
        self.result.setVisible(bool(text))
        set_role(self.result, role)

    def add(self):
        def save():
            memory, status, old = Memory.save(self.input.text())
            self.input.clear()
            return {"saved": "Saved.", "duplicate": "I already knew that.",
                    "updated": f"Updated. This replaces “{old}”."}[status]
        self.change(save)

    def change(self, action):
        try:
            result = action()
            self._say(result if isinstance(result, str) else "")
        except Memory.MemoryRefused as e:
            self._say(str(e), "warn")
        self.reload()

    def reload(self):
        if not self.isVisible():
            return
        clear(self.list)
        self.rows = [MemoryRow(m, self) for m in Memory.everything()]
        for r in ruled(self.rows):
            self.list.addWidget(r)
        self.search.setVisible(len(self.rows) > 5)
        self.forget_all.setVisible(bool(self.rows))
        self._filter(self.search.text())

    def _filter(self, text):
        shown = 0
        for r in self.rows:
            match = text.lower() in r.memory.text.lower()
            r.setVisible(match)
            shown += match
        self.empty.setText("No memory matches that." if self.rows else
                           "Nothing saved yet. Add something above, or say “remember that ...” in a chat.")
        self.empty.setVisible(not shown)
