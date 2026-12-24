"""The David orb: a small world whose light shows what David is doing.

Half lit is ready (and the letter D), fully lit is listening, a turning light is thinking, and a thin
crescent is muted. It stops drawing while hidden, and stands still when motion is reduced.
"""
import math
import random
import time

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QImage, QMovie, QPainter, QPen, QRadialGradient, QTransform
from PyQt5.QtWidgets import QSizePolicy, QWidget

from Backend.Config import GRAPHICS_DIR
from Frontend import theme
from Frontend.theme import T, color, mix

# speed, breathing, brightness, orbit, angle of the light in degrees (0 = full, 90 = half), colors
STATES = {
    "idle":      (0.45, 0.012, 0.95, 0.60, 82, (T.accent, "#C76B8E", T.violet)),
    "listening": (0.90, 0.010, 1.00, 0.85, 28, (T.cyan, "#2C8FA8", "#BFF5E6")),
    "thinking":  (1.60, 0.010, 1.00, 1.00, 70, (T.violet, "#5A46C8", "#E3C2FF")),
    "speaking":  (1.10, 0.012, 1.00, 0.85, 48, (T.accent, "#E0567A", "#FFE3C2")),
    "working":   (1.10, 0.010, 0.95, 1.00, 74, (T.accent, "#9A5BB5", "#FFE3C2")),
    "error":     (0.25, 0.020, 0.85, 0.25, 96, (T.bad, "#8E2F48", T.warn)),
    "muted":     (0.14, 0.006, 0.60, 0.25, 132, ("#A7A3AD", "#6C6875", "#C9C5CC")),
}
LABELS = {"idle": "Ready", "listening": "Listening", "thinking": "Thinking", "speaking": "Speaking",
          "working": "Working on it", "error": "Something went wrong", "muted": "Microphone off"}

# The front of a sphere, computed once
SIZE = 96
_y, _x = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32) / (SIZE / 2 - .5) - 1
_z = np.sqrt(np.clip(1 - _x * _x - _y * _y, 0, 1))
_LAT = _y * .94 - _x * .34  # the axis is tilted
_LON = np.arctan2(_x * .94 + _y * .34, _z + .001)
_RIM = (1 - _z) ** 3


def state_for(status: str) -> str:
    """Translate a backend status line into an orb state."""
    s = status.lower()
    for word, state in (("listening", "listening"), ("speaking", "speaking"), ("step ", "working"),
                        ("indexing", "working"), ("available", "idle")):
        if s.startswith(word):
            return state
    return "thinking"


class Orb(QWidget):
    def __init__(self, size=200, parent=None):
        super().__init__(parent)
        self._size = size
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.state, self.progress, self.simulated = "idle", None, False
        self._level = self._shown_level = 0.0
        self._now = list(STATES["idle"][:5])
        self._colors = [QColor(c) for c in STATES["idle"][5]]
        self._phase = random.random() * 20
        self._last = time.monotonic()
        self._turn = 0.0  # the light circles while David thinks
        self._movie = None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)  # even spacing, so slow motion does not stutter
        self._timer.timeout.connect(self._tick)
        self.setAccessibleName("David is ready")

    def sizeHint(self):
        return QSize(self._size, self._size)

    def set_size(self, size):
        self._size = size
        self.updateGeometry()

    def set_state(self, state, progress=None):
        if state not in STATES:
            state = "idle"
        self.progress = progress
        if state != self.state:
            self.state = state
            self.setAccessibleName(LABELS[state])
            if state not in ("listening", "speaking"):
                self._level = 0.0
        self._schedule()
        self.update()

    def set_level(self, value):
        """Real loudness, or a simulated one when `simulated` is set."""
        self._level = max(0.0, min(1.0, value))

    # Timing
    def _schedule(self):
        if not self.isVisible():
            self._timer.stop()
            return
        if theme.reduced_motion():
            self._timer.stop()
            self._now, self._colors = list(STATES[self.state][:5]), [QColor(c) for c in STATES[self.state][5]]
            self.update()
            return
        self._timer.start(self._interval())

    def showEvent(self, event):
        super().showEvent(event)
        self._last = time.monotonic()
        self._use_movie()
        self._schedule()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()
        if self._movie:
            self._movie.stop()

    def _use_movie(self):
        wanted = theme.pref("orb") == "gif" and self._size > 90
        if wanted and not self._movie:
            self._movie = QMovie(str(GRAPHICS_DIR / "David.gif"))
            self._movie.frameChanged.connect(lambda *_: self.update())
        if self._movie:
            self._movie.start() if wanted and not theme.reduced_motion() else self._movie.stop()
            if wanted and theme.reduced_motion():
                self._movie.jumpToFrame(0)
        if not wanted:
            self._movie = None

    def _tick(self):
        if self.window().isMinimized():
            self._timer.start(1000)
            return
        now = time.monotonic()
        dt, self._last = min(0.1, now - self._last), now
        target = STATES[self.state]
        ease = 1 - math.exp(-dt * 5)
        self._now = [a + (b - a) * ease for a, b in zip(self._now, target[:5])]
        self._colors = [mix(a, b, ease) for a, b in zip(self._colors, target[5])]
        level = self._level
        if self.simulated and self.state in ("listening", "speaking"):
            level = max(0.0, .38 + .34 * math.sin(now * 5.1) * math.sin(now * 2.3) + .16 * math.sin(now * 11))
        # Fast attack, slow release, like a level meter.
        self._shown_level += (level - self._shown_level) * (1 - math.exp(-dt * (22 if level > self._shown_level else 7)))
        self._phase += dt * self._now[0] * (1 + self._shown_level * 1.2)
        if self.state == "thinking":
            self._turn = (self._turn + dt * 2.6) % math.tau
        elif self._turn:
            rest = math.tau if self._turn > math.pi else 0.0
            self._turn += (rest - self._turn) * ease
            if abs(rest - self._turn) < .01:
                self._turn = 0.0
        self._schedule_rate()
        side = min(self.width(), self.height())  # nothing is drawn beside the orb
        self.update((self.width() - side) // 2, (self.height() - side) // 2, side + 1, side + 1)

    def _interval(self):
        """Fewer frames for slow motion, and fewer still while another program is in front."""
        if self.state not in ("idle", "muted", "error"):
            return 30
        if not self.window().isActiveWindow():
            return 150
        return 40 if self.state == "idle" else 80

    def _schedule_rate(self):
        settled = abs(self._now[4] - STATES[self.state][4]) < 1
        wanted = self._interval() if settled else 22
        if self._timer.interval() != wanted:
            self._timer.start(wanted)

    @property
    def shown_level(self):
        return self._shown_level

    # Drawing
    def _world(self, bright, angle) -> QImage:
        """Bands of cloud on a sphere, lit from one side."""
        t = self._phase
        lon = _LON + t * .30
        bands = np.sin(_LAT * 5.2 + .8 * np.sin(lon * 2 + t * .35) + .5 * np.sin(lon * 3 - _LAT * 4 + t * .22))
        fine = np.sin(_LAT * 14 + 1.7 * np.sin(lon * 2 - t * .28) + bands)
        first, second, third, white = (np.array(QColor(c).getRgbF()[:3], np.float32) for c in (*self._colors, T.text))
        share = (.5 + .5 * bands)[..., None]
        cloud = second * (1 - share) + first * share
        cloud = cloud + (third - cloud) * (.24 + .24 * fine)[..., None]
        facing = _x * math.sin(angle) * .97 - _y * .24 + _z * math.cos(angle) * .97
        day = np.clip(facing * 1.12 + .10, 0, 1) ** .85 * (bright + .25 * self._shown_level)
        air = _RIM * np.clip(facing + .45, 0, 1) * .85 * bright
        night = np.array(mix(T.bg, self._colors[1], .10).getRgbF()[:3], np.float32)
        out = night + cloud * day[..., None] + (first * .55 + white * .45) * air[..., None] + second * (_RIM * .16)[..., None]
        pixels = np.full((SIZE, SIZE, 4), 255, np.uint8)
        pixels[..., :3] = np.clip(out * 255, 0, 255)[..., ::-1]
        return QImage(pixels.tobytes(), SIZE, SIZE, SIZE * 4, QImage.Format_RGB32).copy()  # Qt does not keep the bytes

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        c = QRectF(self.rect()).center()
        if self._movie:
            frame = self._movie.currentPixmap()
            if not frame.isNull():
                shown = frame.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                p.setCompositionMode(QPainter.CompositionMode_Lighten)  # its black background disappears
                p.drawPixmap(int(c.x() - shown.width() / 2), int(c.y() - shown.height() / 2), shown)
            return
        _, breath, bright, orbit, light = self._now
        small = side <= 60  # no room for an orbit
        radius = side * (.44 if small else .29) * (1 + breath * math.sin(self._phase * 2.4) + self._shown_level * .06)
        angle = math.radians(light + 4 * math.sin(self._phase * .5)) + self._turn
        first = self._colors[0]
        p.setPen(Qt.NoPen)
        if not small:
            # Light spills over the lit side
            shift = math.sin(angle) * radius * .22
            glow = QRadialGradient(c + QPointF(shift, 0), side * .495 - abs(shift))
            glow.setColorAt(0, color(first, .42 * bright))
            glow.setColorAt(.62, color(first, (.20 + .22 * self._shown_level) * bright))
            glow.setColorAt(.80, color(first, (.06 + .08 * self._shown_level) * bright))
            glow.setColorAt(1, color(first, 0))
            p.setBrush(glow)
            p.drawEllipse(c, side * .5, side * .5)
            self._paint_orbit(p, c, radius, side, orbit, behind=True)
            p.setPen(Qt.NoPen)
        ball = QBrush(self._world(bright, angle))
        grow = 2 * radius / SIZE
        ball.setTransform(QTransform(grow, 0, 0, grow, c.x() - radius, c.y() - radius))
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setBrush(ball)
        p.drawEllipse(c, radius, radius)
        if not small:
            self._paint_orbit(p, c, radius, side, orbit, behind=False)

    def _paint_orbit(self, p, c, radius, side, strength, behind):
        """One moon on a tilted path. While David works, the path fills with light as far as the task has come."""
        wide, flat = radius * 1.52, radius * .36
        box = QRectF(-wide, -flat, 2 * wide, 2 * flat)
        start = 0 if behind else 180  # the upper half passes behind the world
        p.save()
        p.translate(c)
        p.rotate(-20)
        p.setBrush(Qt.NoBrush)
        width = max(1.0, side * .0042)
        p.setPen(QPen(color(T.text, .30 * strength), width))
        p.drawArc(box, start * 16, 180 * 16)
        moon = (self._phase * .8) % math.tau
        if self.state == "working":
            p.setPen(QPen(QColor(T.accent), width * 2, Qt.SolidLine, Qt.RoundCap))
            if self.progress is not None:
                moon = math.tau * max(.02, min(1, self.progress)) - .001
                done = math.degrees(moon)
                here = min(done, 180) if behind else done - 180
                if here > 0:
                    p.drawArc(box, start * 16, int(here * 16))
        if (moon < math.pi) == behind:
            at = QPointF(wide * math.cos(moon), -flat * math.sin(moon))
            p.setPen(Qt.NoPen)
            p.setBrush(color(T.text, .35 + .6 * strength))
            size = side * (.012 if behind else .018)
            p.drawEllipse(at, size, size)
        p.restore()
