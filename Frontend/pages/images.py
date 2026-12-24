"""Image studio."""
import math
import random
import shutil

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QImageReader, QLinearGradient, QPainter, QPainterPath, QPixmap, QRadialGradient
from PyQt5.QtWidgets import QAbstractButton, QFileDialog, QGridLayout, QLineEdit, QPushButton, QWidget

from Backend.Agent import Tools
from Backend.Assistant import stop_generation, submit
from Backend.Config import get_settings
from Backend.EventBus import bus
from Frontend.theme import T, color, mix
from Frontend.widgets import Elided, Page, ProgressLine, button, clear, column, frame, label, row, set_role

STYLES = ("Photo", "Watercolor", "Ink drawing", "3D render", "Pixel art", "Poster")
IDEAS = ("A lighthouse above a calm sea at dawn", "A paper-cut forest with a red fox", "A cozy desk by a rainy window")


def sample_image(size=768, seed=4) -> QPixmap:
    """A landscape painted here with QPainter. Shown in demo mode instead of a generated image."""
    rng = random.Random(seed)
    result = QPixmap(size, size)
    p = QPainter(result)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    sky = QLinearGradient(0, 0, 0, size)
    for stop, tint in ((0, "#10142B"), (.45, "#3B2F6B"), (.7, "#B06A8F"), (1, "#F2B48A")):
        sky.setColorAt(stop, QColor(tint))
    p.fillRect(0, 0, size, size, sky)
    for _ in range(70):
        p.setBrush(color("#FFFFFF", rng.uniform(.15, .8)))
        r = rng.uniform(.4, 1.6)
        p.drawEllipse(QPointF(rng.uniform(0, size), rng.uniform(0, size * .45)), r, r)
    sun = QRadialGradient(size * .62, size * .60, size * .3)
    sun.setColorAt(0, color("#FFE7C2", 1))
    sun.setColorAt(.22, color("#FFD39B", .9))
    sun.setColorAt(.3, color("#FFC08A", .28))
    sun.setColorAt(1, color("#FFC08A", 0))
    p.setBrush(sun)
    p.drawEllipse(QPointF(size * .62, size * .60), size * .3, size * .3)
    for layer in range(5):
        path = QPainterPath(QPointF(0, size))
        base, tall, shift = size * (.60 + layer * .075), size * (.10 - layer * .012), rng.uniform(0, 9)
        for i in range(61):
            x = i / 60
            path.lineTo(x * size, base - tall * (math.sin(x * 5 + shift) + .5 * math.sin(x * 13 + shift * 2) + .2 * math.sin(x * 31)))
        path.lineTo(size, size)
        p.setBrush(mix("#6A4A7E", "#0B0D1A", layer / 4))
        p.drawPath(path)
    p.end()
    return result


class Thumb(QAbstractButton):
    def __init__(self, path, slot):
        super().__init__()
        self.path = path
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedSize(116, 116)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(path.name)
        self.setAccessibleName(path.stem.replace("_", " "))
        reader = QImageReader(str(path))
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(QSize(232, 232), Qt.KeepAspectRatioByExpanding))
        self._image = QPixmap.fromImage(reader.read())
        self.clicked.connect(lambda *_: slot(path))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        clip = QPainterPath()
        clip.addRoundedRect(r, 9, 9)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor(T.surface))
        if not self._image.isNull():
            side = min(self._image.width(), self._image.height())
            p.drawPixmap(r, self._image, QRectF((self._image.width() - side) / 2, (self._image.height() - side) / 2, side, side))
        p.setClipping(False)
        if self.isChecked() or self.hasFocus() or self.underMouse():
            p.setPen(QColor(T.accent if self.isChecked() or self.hasFocus() else T.muted))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 9, 9)


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.image, self.message = None, ""
        self.setMinimumHeight(300)

    def show_image(self, image, message=""):
        self.image, self.message = image, message
        self.setFixedHeight(430 if image else 300)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.surface))
        p.drawRoundedRect(QRectF(self.rect()), 12, 12)
        if self.image:
            size = QSize(self.image.width(), self.image.height()).scaled(self.size() - QSize(24, 24), Qt.KeepAspectRatio)
            r = QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2, size.width(), size.height())
            clip = QPainterPath()
            clip.addRoundedRect(r, 8, 8)
            p.setClipPath(clip)
            p.drawPixmap(r, self.image, QRectF(self.image.rect()))
        else:
            p.setPen(QColor(T.muted))
            p.drawText(self.rect().adjusted(40, 0, -40, 0), Qt.AlignCenter | Qt.TextWordWrap, self.message)


class ImagesPage(Page):
    def __init__(self, bridge):
        super().__init__("Images", "Describe a picture. David shows you exactly what will be sent before it is created.")
        self.demo, self.path, self._running = get_settings().demo_mode, None, False
        self.prompt = QLineEdit()
        self.prompt.setPlaceholderText("Describe the image: subject, setting, light, mood")
        self.prompt.setMaxLength(600)
        self.prompt.returnPressed.connect(self.generate)
        self.go = button("Create", self.generate, "primary")
        self.stop = button("Stop", stop_generation, icon="stop")
        self.stop.hide()
        self.styles = []
        for name in STYLES:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setProperty("kind", "chip")
            b.clicked.connect(lambda on, me=b: [s.setChecked(on and s is me) for s in self.styles])
            self.styles.append(b)
        self.state = label("", "small", wrap=True)
        self.progress = ProgressLine()
        self.preview = Preview()
        self.name, self.demo_pill = Elided("", "muted"), label("Sample drawn on this computer, not AI generated", "demo")
        self.demo_pill.hide()
        self.save_btn = button("Save a copy", self.save_copy, icon="download")
        self.open_btn = button("Open", self.open_image, icon="open", tip="David asks before opening a file")
        self.actions = QWidget()
        self.actions.setLayout(row(self.name, self.save_btn, self.open_btn))
        self.gallery = QGridLayout()
        self.gallery.setSpacing(10)
        self.gallery_title = label("Your images", "section")
        self.body.addLayout(row(self.prompt, self.go, self.stop))
        self.body.addLayout(row(*self.styles, None, spacing=6))
        self.body.addLayout(column(self.state, self.progress, spacing=8))
        self.body.addLayout(column(self.preview, row(self.demo_pill, None), self.actions, spacing=10))
        self.body.addWidget(self.gallery_title)
        self.body.addLayout(self.gallery)
        self._columns = 0
        bridge.task.connect(self.show_task)
        bridge.image.connect(self.show_result)
        self.select(None)
        self._available()

    def _available(self):
        off = Tools.level("generate_image") == "disabled"
        self.go.setEnabled(not off and not self._running)
        if off:
            self.state.setText("Image creation is turned off. You can turn it on in Settings, Permissions.")
        elif not self._running:
            self.state.setText("Demo mode: nothing is sent and the result is a sample." if self.demo else
                               "Descriptions go to pollinations.ai, a free public service without an account.")
        set_role(self.state, "small")

    def showEvent(self, event):
        super().showEvent(event)
        self._available()
        self.reload()

    def generate(self):
        text = " ".join(self.prompt.text().split()).strip(" .")
        if not text or not self.go.isEnabled():
            self.prompt.setFocus()
            return
        style = next((s.text().lower() for s in self.styles if s.isChecked()), "")
        submit(f"Generate an image of {text}{f', {style} style' if style else ''}")

    def show_task(self, task):
        if [s["tool"] for s in task["steps"]] != ["generate_image"]:
            return
        status, step = task["status"], task["steps"][0]
        self._running = status in ("running", "waiting")
        self.progress.setVisible(status == "running")
        self.stop.setVisible(status == "running")
        self.go.setEnabled(not self._running)
        role, text = "small", {"running": "Creating your image. This can take up to two minutes.",
                               "waiting": "Waiting for your approval below."}.get(status, "")
        if status == "failed":
            role, text = "bad", ("The image service did not deliver an image. It may be busy or unreachable. "
                                 "Your description is still here, so you can try again.")
        elif status in ("rejected", "cancelled"):
            text = "No image was created."
        elif status == "done" and task["simulated"]:
            self.path = None
            self.preview.show_image(sample_image(seed=random.randrange(99)))
            self.demo_pill.show()
            self.actions.hide()
        self.state.setText(text)
        set_role(self.state, role)

    def show_result(self, path):
        from pathlib import Path
        self.reload()
        self.select(Path(path))

    def reload(self):
        if not self.isVisible():
            return
        folder = get_settings().images_dir
        # Demo mode never shows the user's real files.
        paths = [] if self.demo or not folder.is_dir() else sorted(
            (p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg")),
            key=lambda p: p.stat().st_mtime, reverse=True)[:48]
        clear(self.gallery)
        self._columns = max(3, (self.scroll.viewport().width() - 64) // 126)
        self._columns = min(self._columns, 7)
        for i, path in enumerate(paths):
            thumb = Thumb(path, self.select)
            thumb.setChecked(path == self.path)
            self.gallery.addWidget(thumb, i // self._columns, i % self._columns, Qt.AlignLeft)
        self.gallery.setColumnStretch(self._columns, 1)
        self.gallery_title.setVisible(bool(paths))
        if paths and not self.path:
            self.select(paths[0])

    def select(self, path):
        image = QPixmap(str(path)) if path else None
        self.path = path if image and not image.isNull() else None
        self.demo_pill.hide()
        self.preview.show_image(image if self.path else None, "" if self.path else f"Your image appears here.\n\nFor example: {IDEAS[0].lower()}.")
        self.actions.setVisible(bool(self.path))
        if self.path:
            self.name.set_text(path.name)

    def save_copy(self):
        target, _ = QFileDialog.getSaveFileName(self, "Save a copy", self.path.name, f"Image (*{self.path.suffix})")
        if target:
            try:
                shutil.copyfile(self.path, target)
                bus.publish("notice", "The copy was saved.")
            except (OSError, shutil.SameFileError):
                bus.publish("notice", "The copy could not be saved there.")

    def open_image(self):
        submit(f"open file {self.path.name}")  # goes through the same approval as any other request
