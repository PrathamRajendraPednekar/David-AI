"""The view from orbit behind every page: the lit edge of a dark world.

Its color follows the time of day, or David's state in voice mode. It rises for an empty
conversation, sinks while you read, and carries sound as rays of light in voice mode.
The glow is computed once and then only moved, so an idle window costs nothing.
"""
import math
import random
from datetime import datetime

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QGradient, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QWidget

from Frontend import theme
from Frontend.theme import T, color, mix
from Frontend.widgets import animate, later

# light at the edge, the air above it, the high air
SKIES = {
    "dawn": ("#FFE3C2", "#FF9670", "#7A4B9E"),
    "day": ("#FFF4DE", "#7FBFE6", "#3568A6"),
    "dusk": ("#FFC795", "#E85D75", "#4E37A0"),
    "night": ("#D6F7EC", "#3FAE9C", "#2B3F92"),
}
UP = 380  # how far the glow reaches above the edge


def sky_now() -> str:
    chosen = theme.pref("sky")
    if chosen in SKIES:
        return chosen
    hour = datetime.now().hour
    return "dawn" if 5 <= hour < 10 else "day" if 10 <= hour < 17 else "dusk" if 17 <= hour < 21 else "night"


def _rgb(value):
    return np.array(QColor(value).getRgbF()[:3], np.float32)


def _bend(width):
    """Radius of the world. Wide enough to feel large, small enough to see that it is round."""
    return max(900.0, width * 1.15)


def _render(width, below, colors, ratio) -> QPixmap:
    """The glow around an edge that lies UP pixels from the top of the picture."""
    step = 3 / ratio  # light is soft, so a third of the resolution is enough; the edge itself is drawn sharp
    y, x = np.mgrid[0:UP + below:step, 0:width:step].astype(np.float32)
    bend, bg = _bend(width), _rgb(T.bg)
    height = bend - np.sqrt((x - width / 2) ** 2 + (y - UP - bend) ** 2)
    height = -height  # above the edge is positive
    sun = np.exp(-((x - width * .62) / (width * .36)) ** 2)
    above = np.clip(height, 0, None)
    under = np.clip(-height, 0, None)
    outside = np.clip(height / step + .5, 0, 1)
    near, air, high = (_rgb(c) for c in colors)
    fade = np.clip(y / 140, 0, 1)
    fade = fade * fade * (3 - 2 * fade)
    sky = [(np.exp(-above / 7) * (.08 + .72 * sun), near), (np.exp(-above / 38) * (.07 + .50 * sun), air),
           (np.exp(-above / 125) * (.14 + .34 * sun), high)]
    ground = [(np.exp(-under / 2.5) * (.05 + .45 * sun), near), (np.exp(-under / 26) * (.03 + .13 * sun), air)]
    light = sum((a * outside * fade)[..., None] * c for a, c in sky)
    light = light + sum((a * (1 - outside))[..., None] * c for a, c in ground)
    base = bg * (1 - .38 * (1 - outside))[..., None]
    out = 1 - (1 - base) * (1 - np.clip(light, 0, 1))
    grain = np.random.default_rng(3).random(out.shape[:2], np.float32)[..., None] * 2 - 1  # hides color steps
    pixels = np.full((*out.shape[:2], 4), 255, np.uint8)
    pixels[..., :3] = np.clip(out * 255 + grain + .5, 0, 255)[..., ::-1]
    h, w = pixels.shape[:2]
    return QPixmap.fromImage(QImage(pixels.tobytes(), w, h, w * 4, QImage.Format_RGB32).copy())  # Qt does not keep the bytes


class Horizon(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._y, self._glow = 4000.0, 0.0  # where the edge is, and how bright
        self._goal = None
        self._picture = self._old = None
        self._key, self._mixed, self._waiting = None, 1.0, False
        self._still, self._moving = None, 0  # the finished sky, kept while nothing in it moves
        self.colors = None  # set in voice mode, otherwise the time of day
        self.sound = None  # returns (levels, color) while David listens or speaks
        self._rays = [0.0] * 45
        rng = random.Random(11)
        self._stars = [(rng.random(), rng.random() ** 1.3, rng.random()) for _ in range(70)]
        self._frames = QTimer(self)
        self._frames.setTimerType(Qt.PreciseTimer)
        self._frames.timeout.connect(self._sound_frame)
        self._clock = QTimer(self)  # the sky changes with the hour
        self._clock.timeout.connect(self.update)
        self._clock.start(60000)

    # State
    def move_to(self, y, glow, ms=900):
        goal = (round(y), glow)
        if goal == self._goal:
            return
        first, self._goal = self._goal is None, goal
        y0, g0 = self._y, self._glow

        def step(t):
            if self._goal == goal:  # a newer move takes over
                self._y, self._glow = y0 + (y - y0) * t, g0 + (glow - g0) * t
                self._changed(t)
        if first or not ms:
            step(1)
        else:
            animate(self, 0, 1, step, ms=ms)

    def _changed(self, t):
        self._still, self._moving = None, t < 1
        self.update()

    def set_colors(self, colors):
        self.colors = colors
        self.update()

    def listen(self, sound):
        """Show sound as light on the edge until called with None."""
        self.sound = sound
        if sound and not theme.reduced_motion():
            self._frames.start(50)

    def _sound_frame(self):
        levels, _ = self.sound() if self.sound else ([], None)
        levels = list(levels)[::-1]
        for i, now in enumerate(self._rays):
            goal = levels[i] if i < len(levels) else 0.0
            self._rays[i] = now + (goal - now) * (.5 if goal > now else .16)
        if not self.sound and max(self._rays) < .01:
            self._rays = [0.0] * len(self._rays)
            self._frames.stop()
        wide = int(self.width() * .84)
        self.update((self.width() - wide) // 2, int(self._y) - 175, wide, 330)

    # Drawing
    def _refresh(self):
        self._waiting = False
        key = self._wanted()
        if key == self._key or not self.width():
            return
        width, height, _, colors, ratio = key
        fresh = _render(width, int(height * .75), colors, ratio)
        same_size = self._key and self._key[:2] == key[:2]
        self._old, self._picture, self._key = self._picture if same_size else None, fresh, key

        def step(t):
            self._mixed = t
            if t >= 1:
                self._old = None
            self._changed(t)
        self._mixed = 0.0
        step(1) if self._old is None else animate(self, 0, 1, step, ms=700)

    def _wanted(self):
        colors = tuple(QColor(c).name() for c in (self.colors or SKIES[sky_now()]))
        return self.width(), self.height(), T.bg, colors, self.devicePixelRatioF()

    def _edge(self, x):
        bend, off = _bend(self.width()), x - self.width() / 2
        return self._y + bend - math.sqrt(max(0.0, bend * bend - off * off))

    def paintEvent(self, event):
        p = QPainter(self)
        if self._key != self._wanted() and not self._waiting:
            if self._picture is None:
                self._refresh()
            else:  # keep the old picture, stretched, while the window is being resized
                self._waiting = True
                later(self, self._refresh, 90)
        if self._moving or self._waiting:
            self._compose(p, event.rect())
        else:
            ratio = self.devicePixelRatioF()
            if self._still is None or self._still.size() != self.size() * ratio:
                self._still = QPixmap(self.size() * ratio)
                self._still.setDevicePixelRatio(ratio)
                still = QPainter(self._still)
                self._compose(still, self.rect())
                still.end()
            p.drawPixmap(0, 0, self._still)
        if self._key and max(self._rays) > .01:
            p.setRenderHint(QPainter.Antialiasing)
            p.setOpacity(self._glow)
            self._paint_sound(p, QColor(self._key[3][0]))

    def _compose(self, p, area):
        p.fillRect(area, QColor(T.bg))
        if self._glow < .01 or not self._key:
            return
        w = self.width()
        below = int(self._key[1] * .75)
        target = QRectF(0, self._y - UP, w, UP + below)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        for picture, share in ((self._old, 1.0), (self._picture, self._mixed)):
            if picture is not None:
                p.setOpacity(self._glow * share)
                p.drawPixmap(target, picture, QRectF(picture.rect()))
        p.setOpacity(self._glow)
        if target.bottom() < self.height():
            p.fillRect(QRectF(0, target.bottom(), w, self.height() - target.bottom()), mix(T.bg, "#000000", .38))
        near = QColor(self._key[3][0])
        self._paint_stars(p, area)
        path = QPainterPath(QPointF(0, self._edge(0)))
        for i in range(1, 49):
            path.lineTo(w * i / 48, self._edge(w * i / 48))
        shine = QLinearGradient(QPointF(0, 0), QPointF(w, 0))
        for at, alpha in ((0, .06), (.30, .35), (.62, 1), (.86, .35), (1, .10)):
            shine.setColorAt(at, color(near, alpha))
        p.setPen(QPen(QBrush(shine), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _paint_stars(self, p, area):
        p.setPen(Qt.NoPen)
        for sx, sy, size in self._stars:
            x, y = sx * self.width(), sy * self.height() * .8
            gap = self._edge(x) - y
            if gap > 90 and area.contains(int(x), int(y)):
                p.setBrush(color(T.text, (.10 + .34 * size) * min(1, (gap - 90) / 160)))
                r = .45 + .55 * size
                p.drawEllipse(QPointF(x, y), r, r)

    def _paint_sound(self, p, near):
        """Rays stand on the edge, the newest sound in the middle."""
        tint = self.sound()[1] if self.sound else near
        ray = QLinearGradient(0, 0, 0, 1)
        ray.setCoordinateMode(QGradient.ObjectBoundingMode)
        ray.setColorAt(0, color(tint, 0))
        ray.setColorAt(.7, color(tint, .34))
        ray.setColorAt(1, color(mix(tint, near, .6), .55))
        p.setPen(Qt.NoPen)
        p.setBrush(ray)
        count, gap = len(self._rays), self.width() * .40 / len(self._rays)
        for i in range(-count + 1, count):
            value = self._rays[abs(i)] * math.cos(math.pi / 2 * i / count) ** .7
            if value > .01:
                x = self.width() / 2 + i * gap
                h = 6 + value * 165
                p.drawRect(QRectF(x - gap * .21, self._edge(x) - h, gap * .42, h + 1))
