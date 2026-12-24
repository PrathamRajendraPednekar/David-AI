"""What David is doing, and what was done."""
import time

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QWidget

from Backend.Agent import History, Tools
from Backend.Assistant import submit
from Frontend import theme
from Frontend.theme import T, color, draw_icon
from Frontend.widgets import Confirm, Elided, Page, button, clear, column, frame, label, row, set_role

STEP = {"pending": ("Pending", T.muted, None), "waiting": ("Needs your approval", T.warn, "shield"),
        "running": ("Running", T.accent, None), "done": ("Done", T.ok, "check"),
        "unverified": ("Done, please check the result", T.warn, "check"), "failed": ("Failed", T.bad, "x"),
        "skipped": ("Not run", T.muted, "skip")}
TASK = {"running": ("Running", T.accent), "waiting": ("Waiting for you", T.warn), "done": ("Completed", T.ok),
        "failed": ("Failed", T.bad), "rejected": ("Rejected", T.muted), "cancelled": ("Cancelled", T.muted),
        "interrupted": ("Interrupted", T.warn)}
EXAMPLES = (("Write and save", "Write an email to my manager about a day off"),
            ("Draft a message", "Draft a message to Alex about dinner"), ("Start an app", "Open notepad"),
            ("Search and save", "Search the web for train tips and save it"))


class StepRow(QWidget):
    """One step on the timeline."""

    def __init__(self, step, first, last, number):
        super().__init__()
        self.step, self._first, self._last, self._number = step, first, last, number
        title, self.tint, self.icon = STEP.get(step["status"], STEP["pending"])
        self.setFixedHeight(56)
        self._angle = 0
        text = f"{step['label']} (optional)" if step["optional"] else step["label"]
        detail = step["message"].replace("[DEMO] ", "") or title
        self.setLayout(column(None, Elided(text), Elided(f"{title}: {detail}" if step["message"] and step["status"] != "done"
                                                         else detail, "small"), None, spacing=1, margins=(48, 0, 0, 0)))
        if step["status"] == "running" and not theme.reduced_motion():
            timer = QTimer(self)
            timer.timeout.connect(self._spin)
            timer.start(40)

    def _spin(self):
        self._angle = (self._angle + 9) % 360
        if self.isVisible():
            self.update(0, 0, 44, self.height())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = QPointF(20, self.height() / 2), 12
        p.setPen(QPen(QColor(T.line), 2))
        if not self._first:
            p.drawLine(QPointF(20, 0), QPointF(20, c.y() - r - 3))
        if not self._last:
            p.drawLine(QPointF(20, c.y() + r + 3), QPointF(20, self.height()))
        p.setPen(QPen(color(self.tint, .55), 1.5))
        p.setBrush(color(self.tint, .14))
        p.drawEllipse(c, r, r)
        box = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        if self.step["status"] == "running":
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(self.tint), 2, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(box, -self._angle * 16, 100 * 16)
        if self.icon:
            draw_icon(p, self.icon, box, self.tint, 14)
        else:
            p.setPen(QColor(self.tint))
            f = p.font()
            f.setPixelSize(12)
            p.setFont(f)
            p.drawText(box, Qt.AlignCenter, str(self._number))


class StatusDot(QWidget):
    def __init__(self, tint):
        super().__init__()
        self.tint = tint
        self.setFixedSize(10, 20)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.tint))
        p.drawEllipse(QPointF(5, 10), 3.5, 3.5)


class TasksPage(Page):
    changed = pyqtSignal(dict)

    def __init__(self, bridge):
        super().__init__("Tasks", "David plans the steps from your words and asks before anything changes.")
        self.current = None
        self.title, self.state, self.demo = label("", "section"), label("", "muted"), label("Simulated", "demo")
        self.steps = column(spacing=0)
        self.retry = button("Try this step again", lambda: submit("retry"), icon="refresh")
        self.live = frame(column(row(self.title, self.demo, None, self.state, spacing=10), self.steps,
                                 row(self.retry, None), spacing=12, margins=(20, 16, 20, 16)))
        self.live.hide()
        examples = column(spacing=0)
        for name, text in EXAMPLES:
            run = button("Start", lambda t=text: submit(t), "quiet")
            run.setAccessibleName(f"Start: {text}")
            line = row(label(name), label(text, "muted"), None, run, spacing=14, margins=(0, 3, 0, 3))
            line.itemAt(0).widget().setFixedWidth(130)
            examples.addLayout(line)
        self.examples = QWidget()
        self.examples.setLayout(column(label("Things to try", "section"), examples, spacing=6))
        self.history = column(spacing=0)
        self.clear_btn = Confirm("Clear history")
        self.clear_btn.confirmed.connect(self._clear)
        self.body.addWidget(self.live)
        self.body.addWidget(self.examples)
        self.body.addLayout(row(label("History", "section"), None, self.clear_btn))
        self.body.addLayout(self.history)
        bridge.task.connect(self.show_task)
        bridge.private.connect(lambda _: self._forget())

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def _forget(self):
        self.current = None
        self.live.hide()
        self.reload()

    def show_task(self, task):
        self.current = task
        self.title.setText(task["title"])
        text, tint = TASK.get(task["status"], (task["status"], T.muted))
        self.state.setText(text)
        self.state.setStyleSheet(f"color:{tint};")
        self.demo.setVisible(task["simulated"])
        clear(self.steps)
        for i, step in enumerate(task["steps"]):
            self.steps.addWidget(StepRow(step, i == 0, i == len(task["steps"]) - 1, i + 1))
        self.retry.setVisible(task["status"] == "failed")
        self.live.show()
        if task["status"] not in ("running", "waiting"):
            self.reload()
        self.changed.emit(task)

    def reload(self):
        if not self.isVisible():
            return
        clear(self.history)
        tasks = History.recent(60)
        for task in tasks:
            text, tint = TASK.get(task["status"], (task["status"], T.muted))
            tools = ", ".join(Tools.REGISTRY[s["tool"]].label.lower() for s in task["steps"] if s["tool"] in Tools.REGISTRY)
            state = label(f"{text}, simulated" if task["simulated"] else text, "small")
            state.setFixedWidth(150)
            when = label(time.strftime("%d %b, %H:%M", time.localtime(task["updated"])), "small")
            line = QFrame()
            line.setLayout(row(StatusDot(tint), column(Elided(task["title"]), Elided(tools.capitalize(), "small"), spacing=0),
                               state, when,
                               spacing=12, margins=(4, 7, 4, 7)))
            line.layout().setStretch(1, 1)
            self.history.addWidget(line)
        if not tasks:
            self.history.addWidget(label("Finished tasks appear here. Titles and results are kept, "
                                         "never message or document text.", "muted", wrap=True))
        self.clear_btn.setVisible(bool(tasks))

    def _clear(self):
        History.clear()
        self.reload()
