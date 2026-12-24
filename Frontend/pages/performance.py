"""Real measurements, clearly separated from the synthetic benchmark."""
from collections import Counter

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QGridLayout, QWidget

from Backend import Metrics, ModelRouter
from Backend.Agent import History
from Backend.Config import get_settings
from Backend.Documents import Embeddings
from Backend.Providers import PROVIDERS
from Frontend.pages.tasks import TASK, StatusDot
from Frontend.theme import T, color, mix
from Frontend.widgets import Elided, Page, Segmented, button, clear, column, label, row

# Printed by tests/retrieval_eval.py in Phase 3 (25 synthetic passages, 27 labelled questions)
BENCHMARK = (("Embeddings with keyword bonus (default)", (93, 100, 100)), ("Keyword search only (fallback)", (52, 63, 70)))
NOTHING = "not measured"


def average(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def seconds(value):
    return NOTHING if value is None else f"{value:.1f} s"


class LatencyChart(QWidget):
    """One bar per request, newest on the right."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.setFixedHeight(150)
        self.setMouseTracking(True)
        self.setAccessibleName("Response time per request")

    def show_calls(self, calls):
        self.calls = calls[-48:]
        self.update()

    def _slot(self):
        return min(26.0, (self.width() - 46) / max(1, len(self.calls)))

    def mouseMoveEvent(self, event):
        i = int((event.x() - 46) / self._slot()) if self.calls else -1
        if 0 <= i < len(self.calls) and event.x() >= 46:
            c = self.calls[i]
            self.setToolTip(f"{Metrics.describe(c)}\n{c.task}, {c.outcome}{', fallback' if c.fallback else ''}")
        else:
            self.setToolTip("")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = p.font()
        f.setPixelSize(11)
        p.setFont(f)
        top, bottom = 10, self.height() - 10
        peak = max((c.seconds for c in self.calls), default=1) or 1
        for part in (0, .5, 1):
            y = bottom - (bottom - top) * part
            p.setPen(QColor(T.line))
            p.drawLine(46, int(y), self.width(), int(y))
            p.setPen(QColor(T.muted))
            p.drawText(QRectF(0, y - 8, 38, 16), Qt.AlignRight | Qt.AlignVCenter, f"{peak * part:.1f} s")
        p.setPen(Qt.NoPen)
        slot = self._slot()
        for i, c in enumerate(self.calls):
            h = max(2, (bottom - top) * c.seconds / peak)
            p.setBrush(QColor(T.accent if c.outcome == "ok" else T.muted if c.outcome == "stopped" else T.bad))
            p.drawRoundedRect(QRectF(46 + i * slot + slot * .18, bottom - h, slot * .64, h), 2, 2)


class Meter(QWidget):
    def __init__(self, value):
        super().__init__()
        self.value = value
        self.setFixedHeight(22)
        self.setMinimumWidth(70)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        width = self.width() - 48
        for size, tint in ((1, T.line), (self.value / 100, mix(T.violet, T.bg, .15))):
            p.setBrush(QColor(tint))
            p.drawRoundedRect(QRectF(0, 8, width * size, 6), 3, 3)
        p.setPen(QColor(T.text))
        p.drawText(QRectF(width + 8, 0, 40, 22), Qt.AlignVCenter, f"{self.value}%")


class PerformancePage(Page):
    def __init__(self, bridge):
        super().__init__("Performance", "Measured on this computer. Anything a provider does not report is marked as such.")
        self.scope = Segmented([("session", "Since start"), ("saved", "All saved")])
        self.scope.changed.connect(lambda _: self.reload())
        self.header.addWidget(self.scope, 0, Qt.AlignTop)
        bridge.metrics.connect(lambda _: self.reload())
        bridge.task.connect(lambda _: self.reload())

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def _table(self, head, rows, widths=()):
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(9)
        for column_, text in enumerate(head):
            grid.addWidget(label(text, "small"), 0, column_)
        for i, cells in enumerate(rows, 1):
            for column_, cell in enumerate(cells):
                grid.addWidget(cell if isinstance(cell, QWidget) else label(str(cell), "" if column_ == 0 or cell != NOTHING else "muted"), i, column_)
        for column_, stretch in enumerate(widths):
            grid.setColumnStretch(column_, stretch)
        return grid

    def _section(self, title, *items, pill=None):
        head = row(label(title, "section"), *([label(pill, "pill")] if pill else []), None)
        self.body.addLayout(column(head, *items, spacing=10))

    def reload(self):
        if not self.isVisible():
            return
        place = self.scroll.verticalScrollBar().value()
        clear(self.body)
        s = get_settings()
        calls = Metrics.calls() if self.scope.value == "session" else Metrics.saved()
        # Providers
        rows = []
        for index, name in enumerate(s.ai_providers, 1):
            provider = PROVIDERS[name]
            ready = bool(provider.get_key(s))
            wait = max(ModelRouter.paused_for(provider, provider.get_model(s, fast)) for fast in (True, False))
            state, tint = (("Off in demo mode", T.muted) if s.demo_mode else ("No key", T.muted) if not ready
                           else (f"Paused, {wait:.0f} s left", T.warn) if wait else ("Ready", T.ok))
            holder = QWidget()
            holder.setLayout(row(StatusDot(tint), label(state), None))
            rows.append((f"{index}. {provider.label}", holder, Elided(provider.get_model(s, True)), Elided(provider.get_model(s, False))))
        note = ("Chat uses the quick model. Documents and longer writing use the strong model. If the first provider fails, "
                "the next one is tried, unless the content looks sensitive or needs your permission.")
        self._section("Providers and routing", self._table(("Order", "Status", "Quick model", "Strong model"), rows, (2, 3, 4, 4)),
                      label(note, "small", wrap=True))
        # Requests
        if calls:
            chart = LatencyChart()
            chart.show_calls(calls)
            rows = []
            for name in sorted({c.provider for c in calls}):
                mine = [c for c in calls if c.provider == name]
                ok = [c for c in mine if c.outcome == "ok"]
                counted = [c for c in mine if c.prompt_tokens is not None and c.completion_tokens is not None]
                tokens = NOTHING if not counted else (f"{sum(c.prompt_tokens for c in counted):,} in, "
                                                      f"{sum(c.completion_tokens for c in counted):,} out")
                rows.append((name, len(mine), sum(c.outcome not in ("ok", "stopped") for c in mine),
                             seconds(average(c.seconds for c in ok)), seconds(average(c.first_token_seconds for c in ok)), tokens))
            answered = [c for c in calls if c.outcome == "ok"]
            fallback = sum(c.fallback for c in answered)
            latest = calls[-1]
            self._section(
                "Requests", chart,
                self._table(("Provider", "Requests", "Failed", "Average time", "First words", "Tokens"), rows, (2, 1, 1, 2, 2, 3)),
                label(f"Latest model: {latest.provider}, {latest.model}. Fallback was used for {fallback} of "
                      f"{len(answered)} answers.", "muted", wrap=True), pill="Measured")
        else:
            self._section("Requests", label("Demo mode makes no provider requests, so there is nothing to measure." if s.demo_mode else
                                            "No requests yet. Ask something and the timing appears here.", "muted", wrap=True))
        # Tasks
        tasks = History.recent(500)
        if tasks:
            parts = []
            for simulated in (False, True):
                mine = [t for t in tasks if t["simulated"] is simulated]
                if mine:
                    counts = Counter(t["status"] for t in mine)
                    parts.append(row(label("Simulated", "demo") if simulated else label("Real tasks", "pill"),
                                     *(item for status, n in counts.most_common() for item in
                                       (StatusDot(TASK.get(status, ("", T.muted))[1]), label(f"{n} {TASK.get(status, (status,))[0].lower()}"), 6)),
                                     None))
            self._section("Tasks", *parts)
        else:
            self._section("Tasks", label("No tasks yet.", "muted"))
        # Benchmark
        rows = [(label(name, wrap=True), *(Meter(v) for v in values)) for name, values in BENCHMARK]
        active = "In demo mode, keyword search is active." if s.demo_mode else (
            "Embeddings are active." if Embeddings.is_loaded() else "Embeddings load with your first document question."
            if Embeddings.available() else "Embeddings are unavailable, so keyword search is active.")
        self._section("Document search benchmark",
                      self._table(("How often the right passage is among the first", "1 result", "3 results", "5 results"), rows, (4, 2, 2, 2)),
                      label("From a fixed test set made for this project: 25 invented passages and 27 questions. It is not a "
                            f"measurement of your documents. Repeat it with python tests/retrieval_eval.py. {active}", "small", wrap=True),
                      pill="Synthetic test, not live")
        self.body.activate()
        self.scroll.verticalScrollBar().setValue(place)
