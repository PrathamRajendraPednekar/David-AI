"""Design tokens, stylesheet, icons and logo. Every color in the interface comes from here.

The interface itself is ivory on near-black, so color always comes from David: cyan = it hears
you, violet = it thinks, sunrise = it speaks or acts. The orb and the horizon use the same language.
"""
import json
from functools import lru_cache

from PyQt5.QtCore import QByteArray, QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QApplication, QWidget

from Backend.Config import GRAPHICS_DIR, get_settings
from Backend.Logger import get_logger

log = get_logger("ui")

PALETTES = {
    "midnight": dict(bg="#08080C", side="#0D0D12", surface="#121218", raised="#1C1C24",
                     hover="#282831", line="#2B2B35"),
    "graphite": dict(bg="#141419", side="#19191F", surface="#1E1E25", raised="#292931",
                     hover="#34343E", line="#393944"),
}


class T:
    """Current tokens. Painters read them when they draw, so a theme change needs no rebuild."""
    text, soft, muted = "#F4F0E9", "#CCC8C6", "#9C989F"
    accent, violet, cyan = "#FFB08C", "#A897FF", "#6FE3D8"
    ok, warn, bad = "#86D9A6", "#F4CE6A", "#FF7F8E"
    ink = "#0C0B10"  # text on an accent
    bg = side = surface = raised = hover = line = ""
    radius = 10
    sans, display, mono = "Segoe UI Variable Text", "Bahnschrift", "Cascadia Mono"


# Interface preferences, kept apart from the assistant's own settings.
_DEFAULTS = {"theme": "midnight", "reduce_motion": None, "orb": "orb", "sky": "auto", "sidebar": True, "welcomed": False}
_prefs = {}


def _path():
    return get_settings().data_dir / "interface.json"


def load_prefs() -> None:
    _prefs.clear()
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
        _prefs.update({k: v for k, v in raw.items() if k in _DEFAULTS})
    except (OSError, ValueError, AttributeError):
        pass


def pref(name):
    return _prefs.get(name, _DEFAULTS[name])


def set_pref(name, value) -> None:
    _prefs[name] = value
    try:
        _path().parent.mkdir(parents=True, exist_ok=True)
        _path().write_text(json.dumps(_prefs, indent=2), encoding="utf-8")
    except OSError as e:
        log.warning("Interface preferences were not saved: %s", e)


def reduced_motion() -> bool:
    """The user's choice, or else the Windows "animation effects" setting."""
    chosen = pref("reduce_motion")
    return chosen if isinstance(chosen, bool) else _windows_reduces_motion()


@lru_cache(maxsize=1)
def _windows_reduces_motion() -> bool:
    try:
        import ctypes
        enabled = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        return not enabled.value
    except (AttributeError, OSError):
        return False


def apply_theme(name=None) -> None:
    if name:
        set_pref("theme", name)
    for key, value in PALETTES.get(pref("theme"), PALETTES["midnight"]).items():
        setattr(T, key, value)
    app = QApplication.instance()
    base = QFont(T.sans)
    base.setPixelSize(14)
    base.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(base)
    app.setStyleSheet(stylesheet())
    for widget in app.allWidgets():
        widget.update()


def font(size=14, weight=QFont.Normal, family=None) -> QFont:
    f = QFont(family or (T.display if size >= 20 else T.sans))
    f.setPixelSize(size)
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def color(value, alpha=1.0) -> QColor:
    c = QColor(value)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def mix(a, b, t) -> QColor:
    a, b = QColor(a), QColor(b)
    return QColor.fromRgbF(*(max(0.0, min(1.0, x + (y - x) * t))
                             for x, y in zip(a.getRgbF(), b.getRgbF())))


def stylesheet() -> str:
    art = GRAPHICS_DIR.as_posix()
    return f"""
* {{ outline: none; }}
QWidget {{ color: {T.text}; font-family: "{T.sans}", "Segoe UI"; font-size: 14px; }}
QToolTip {{ background: {T.raised}; color: {T.text}; border: 1px solid {T.line}; padding: 5px 8px; }}
#window {{ background: {T.bg}; border: none; }}
#page, #sidebar, QScrollArea, QScrollArea > QWidget > QWidget#canvas {{ background: transparent; border: none; }}
QLabel {{ background: transparent; }}
QLabel[role="hero"] {{ font-family: "Bahnschrift SemiLight", "{T.display}", "Segoe UI Variable Display"; font-size: 40px; }}
QLabel[role="wordmark"] {{ font-family: "{T.display}", "Segoe UI"; font-size: 16px; }}
QLabel[role="lead"] {{ color: {T.soft}; font-size: 16px; }}
QLabel[role="title"] {{ font-family: "Bahnschrift SemiLight", "{T.display}", "Segoe UI Variable Display"; font-size: 32px; }}
QLabel[role="section"] {{ font-size: 15px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {T.muted}; }}
QLabel[role="small"] {{ color: {T.muted}; font-size: 12px; }}
QLabel[role="pill"] {{ color: {T.muted}; background: {T.raised}; border-radius: 9px; padding: 2px 9px; font-size: 12px; }}
QLabel[role="demo"] {{ color: {T.cyan}; background: {color(T.cyan, .12).name(QColor.HexArgb)}; border-radius: 9px; padding: 2px 9px; font-size: 12px; font-weight: 600; }}
QLabel[role="warn"] {{ color: {T.warn}; }}
QLabel[role="bad"] {{ color: {T.bad}; }}
QLabel[role="key"] {{ background: {T.raised}; border: 1px solid {T.line}; border-radius: 5px; padding: 2px 7px; font-size: 12px; color: {T.soft}; }}
#panel {{ background: {T.surface}; border: 1px solid {T.line}; border-radius: 12px; }}
#rule {{ background: {mix(T.bg, T.line, .7).name()}; border: none; }}
#inset {{ background: {T.surface}; border: none; border-radius: 10px; }}
#approval {{ background: {T.surface}; border: 1px solid {mix(T.line, T.warn, .55).name()}; border-radius: 12px; }}
#composer {{ background: {color(T.surface, .94).name(QColor.HexArgb)}; border: 1px solid {mix(T.line, T.text, .10).name()}; border-radius: 20px; }}
#composer[focus="true"] {{ border-color: {mix(T.line, T.accent, .6).name()}; }}
#overlay {{ background: {T.surface}; border: 1px solid {T.line}; border-radius: 14px; }}
QPushButton {{ background: {T.raised}; border: 1px solid {T.line}; border-radius: 10px; padding: 7px 14px; }}
QPushButton:hover {{ background: {T.hover}; }}
QPushButton:pressed {{ background: {T.line}; }}
QPushButton:focus {{ border-color: {T.accent}; }}
QPushButton:disabled {{ color: {mix(T.muted, T.bg, .45).name()}; background: {T.surface}; }}
QPushButton[kind="primary"] {{ background: {T.text}; color: {T.ink}; border-color: {T.text}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {mix(T.text, T.accent, .45).name()}; }}
QPushButton[kind="primary"]:focus {{ border-color: {T.accent}; }}
QPushButton[kind="primary"]:disabled {{ background: {T.raised}; color: {T.muted}; border-color: {T.line}; }}
QPushButton[kind="danger"] {{ background: transparent; border-color: transparent; color: {T.muted}; padding: 5px 9px; }}
QPushButton[kind="danger"]:hover {{ background: {T.hover}; color: {T.text}; }}
QPushButton[kind="danger"]:focus {{ border-color: {T.accent}; }}
QPushButton[kind="danger"][armed="true"] {{ background: {color(T.bad, .12).name(QColor.HexArgb)}; border-color: {T.bad}; color: {T.bad}; }}
QPushButton[kind="action"] {{ background: transparent; border-color: transparent; color: {T.muted}; padding: 4px 12px 4px 0; font-size: 13px; }}
QPushButton[kind="action"]:hover {{ color: {T.text}; }}
QPushButton[kind="action"]:focus {{ border-color: {T.accent}; }}
QTextBrowser[role="reading"] {{ font-size: 15px; }}
QPushButton[kind="quiet"] {{ background: transparent; border-color: transparent; color: {T.soft}; padding: 5px 9px; }}
QPushButton[kind="quiet"]:hover {{ background: {T.hover}; color: {T.text}; }}
QPushButton[kind="quiet"]:focus {{ border-color: {T.accent}; }}
QLineEdit, QComboBox {{ background: {T.surface}; border: 1px solid {T.line}; border-radius: 8px; padding: 8px 11px;
    selection-background-color: {mix(T.bg, T.accent, .45).name()}; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {T.accent}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {T.muted}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{art}/chevron.svg"); width: 14px; height: 14px; margin-right: 10px; }}
QComboBox QAbstractItemView {{ background: {T.raised}; border: 1px solid {T.line}; selection-background-color: {T.hover}; padding: 4px; }}
QCheckBox::indicator {{ width: 17px; height: 17px; border: 1px solid {mix(T.line, T.muted, .5).name()}; border-radius: 5px; background: {T.surface}; }}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border-color: {T.accent}; }}
QCheckBox::indicator:checked {{ background: {T.accent}; border-color: {T.accent}; image: url("{art}/tick.svg"); }}
#bubble {{ background: {T.raised}; border-radius: 18px; border-bottom-right-radius: 5px; }}
#detailbox {{ background: {T.bg}; border-radius: 8px; }}
QPushButton[kind="starter"] {{ text-align: left; padding-left: 42px; background: {color(T.surface, .55).name(QColor.HexArgb)}; color: {T.soft}; border-radius: 12px; }}
QPushButton[kind="starter"]:hover {{ background: {T.surface}; color: {T.text}; }}
QPushButton[kind="starter"]:focus {{ border-color: {T.accent}; }}
QPushButton[kind="chip"] {{ padding: 5px 12px; border-radius: 13px; background: transparent; color: {T.soft}; }}
QPushButton[kind="chip"]:hover {{ color: {T.text}; background: {T.surface}; }}
QPushButton[kind="chip"]:checked {{ color: {T.text}; background: {T.hover}; border-color: {T.muted}; }}
QPushButton[kind="chip"]:focus {{ border-color: {T.accent}; }}
QPushButton[kind="chip"]:disabled {{ color: {mix(T.muted, T.bg, .45).name()}; }}
QPushButton[kind="segment"] {{ border: 1px solid transparent; border-radius: 6px; padding: 5px 12px; background: transparent; color: {T.muted}; }}
QPushButton[kind="segment"]:hover {{ color: {T.text}; }}
QPushButton[kind="segment"]:checked {{ background: {T.hover}; color: {T.text}; }}
QPushButton[kind="segment"]:focus {{ border-color: {T.accent}; }}
QPlainTextEdit, QTextEdit {{ background: transparent; border: none; selection-background-color: {mix(T.bg, T.accent, .45).name()}; }}
QListWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {T.line}; border-radius: 3px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: {mix(T.line, T.muted, .5).name()}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {T.line}; border-radius: 3px; min-width: 36px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; width: 0; height: 0; }}
QSlider::groove:horizontal {{ background: {T.line}; height: 4px; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {T.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {T.text}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::handle:horizontal:focus {{ background: {T.accent}; }}
QMenu {{ background: {T.raised}; border: 1px solid {T.line}; padding: 5px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 5px; }}
QMenu::item:selected {{ background: {T.hover}; }}
"""


# Icons on a 24 px grid, drawn as 1.7 px strokes
_ICONS = {
    "chat": "M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H11l-4.5 4V16A2.5 2.5 0 0 1 4 13.5z",
    "voice": "M4 10v4M8 7v10M12 4v16M16 8v8M20 10.5v3",
    "book": "M5 4.5h10.5A3.5 3.5 0 0 1 19 8v11.5H8A3 3 0 0 1 5 16.5zM5 16.5a3 3 0 0 1 3-3h11M9 8h6",
    "tasks": "M4 6l1.5 1.5L8 5M4 12l1.5 1.5L8 11M4 18l1.5 1.5L8 17M12 6.5h8M12 12.5h8M12 18.5h8",
    "image": "M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v11a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5zM4 16l4.5-4.5 5 5M12.500 15.500l2.500-2.500 5 5M14.500 8.500h.01",
    "memory": "M12 4a5 5 0 0 0-5 5c-2 .5-3 2-3 3.800C4 15 5.700 16.500 7.500 16.500 8 18.800 9.800 20 12 20s4-1.200 4.500-3.500C18.300 16.500 20 15 20 12.800 20 11 19 9.500 17 9a5 5 0 0 0-5-5zM12 4v16M8.500 11.500H12M12 14.500h3.500",
    "chart": "M4 20h16M6.500 16.500v-5M12 16.500v-11M17.500 16.500v-8",
    "settings": "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
    "plus": "M12 5v14M5 12h14", "search": "M11 4.500a6.500 6.500 0 1 0 0 13 6.500 6.500 0 0 0 0-13zM16 16l4 4",
    "sidebar": "M4 6.500A1.500 1.500 0 0 1 5.500 5h13A1.500 1.500 0 0 1 20 6.500v11a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 17.500zM9.500 5v14",
    "mic": "M12 3.500a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0v-5a3 3 0 0 0-3-3zM5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v3",
    "mic_off": "M9 9v2.500a3 3 0 0 0 5 2.200M15 11V6.500a3 3 0 0 0-5.800-1M5.500 11.500a6.500 6.500 0 0 0 11 4.700M18.500 11.500c0 .6 0 1.200-.2 1.800M12 18v3M4 4l16 16",
    "clip": "M19 11.500l-7.300 7.300a4.500 4.500 0 0 1-6.400-6.400l7.600-7.600a3 3 0 0 1 4.300 4.300l-7.500 7.500a1.500 1.500 0 0 1-2.200-2.200l6.800-6.700",
    "send": "M12 19V5M6 11l6-6 6 6", "stop": "M7.500 7.500h9v9h-9z",
    "copy": "M9 9h9.500A1.500 1.500 0 0 1 20 10.500V18.500A1.500 1.500 0 0 1 18.500 20H10.500A1.500 1.500 0 0 1 9 18.500zM15 9V5.500A1.500 1.500 0 0 0 13.500 4h-8A1.500 1.500 0 0 0 4 5.500v8A1.500 1.500 0 0 0 5.500 15H9",
    "check": "M5 12.500l4.500 4.500L19 7.500", "x": "M6 6l12 12M18 6L6 18",
    "refresh": "M19.500 12a7.500 7.500 0 1 1-2.200-5.300L20 9.300M20 4.500v4.800h-4.800",
    "down": "M6 9.500l6 6 6-6", "right": "M9.500 6l6 6-6 6", "file": "M7 3.500h7l5 5v11A1.500 1.500 0 0 1 17.500 21h-10A1.500 1.500 0 0 1 6 19.500V4.500a1 1 0 0 1 1-1zM14 3.500v5h5",
    "trash": "M5 7h14M10 7V4.500h4V7M7 7l.8 12.500h8.400L17 7M10.500 11v5M13.500 11v5",
    "edit": "M5 19h3.500L19 8.500 15.500 5 5 15.500zM13 7.500l3.500 3.500",
    "shield": "M12 3.500l7 2.500v5.500c0 4.300-2.800 7.500-7 9-4.200-1.500-7-4.700-7-9V6z",
    "lock": "M6.500 11h11v8.500h-11zM8.500 11V8a3.500 3.500 0 0 1 7 0v3", "eye_off": "M4 4l16 16M9.500 5.800A9 9 0 0 1 12 5.500c5 0 8 4.500 9 6.500a14 14 0 0 1-2.500 3.400M6.300 7.300A14 14 0 0 0 3 12c1 2 4 6.500 9 6.500a9 9 0 0 0 4.500-1.200M10 10a3 3 0 0 0 4 4",
    "help": "M12 3.500a8.500 8.500 0 1 0 0 17 8.500 8.500 0 0 0 0-17zM9.700 9.500a2.400 2.400 0 1 1 3.500 2.200c-.8.4-1.200.9-1.200 1.800M12 16.500h.01",
    "compact": "M4 6h16v12H4zM12.500 11.500H20V18h-7.500z", "download": "M12 4v11M7 10.500l5 5 5-5M5 20h14",
    "open": "M13 5h6v6M19 5l-8.500 8.500M17 14v4.500H5.500V7H10", "warn": "M12 4.500L21 19.500H3zM12 10v4.500M12 17h.01",
    "min": "M6 12.500h12", "max": "M6.500 6.500h11v11h-11z", "restore": "M6.500 9h8.500v8.500H6.500zM9 9V6.500h8.500V15H15",
    "clock": "M12 3.500a8.500 8.500 0 1 0 0 17 8.500 8.500 0 0 0 0-17zM12 7.500V12l3 2", "skip": "M7 12h10",
}


@lru_cache(maxsize=512)
def pixmap(name: str, tint: str, size: int, ratio: float) -> QPixmap:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{_ICONS[name]}" fill="none" '
           f'stroke="{tint}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    result = QPixmap(round(size * ratio), round(size * ratio))
    result.fill(Qt.transparent)
    p = QPainter(result)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(p)
    p.end()
    result.setDevicePixelRatio(ratio)
    return result


def draw_icon(p: QPainter, name: str, rect: QRectF, tint, size=18) -> None:
    box = QRectF(rect.center().x() - size / 2, rect.center().y() - size / 2, size, size)
    p.drawPixmap(box.topLeft(), pixmap(name, QColor(tint).name(), size, p.device().devicePixelRatioF()))


def icon(name: str, tint=None, size=18) -> QIcon:
    return QIcon(pixmap(name, tint or T.soft, size, QApplication.instance().devicePixelRatio()))


def draw_logo(p: QPainter, rect: QRectF) -> None:
    """The David mark: a half-lit world, which is also the letter D."""
    s = rect.width()
    world = QRectF(rect.x() + s * .12, rect.y() + s * .12, s * .76, s * .76)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(color(T.text, .38), max(1.0, s * .045)))
    p.drawArc(world, 90 * 16, 180 * 16)
    lit = QPainterPath(QPointF(world.center().x() - s * .06, world.top()))
    lit.lineTo(world.center().x(), world.top())
    lit.arcTo(world, 90, -180)
    lit.lineTo(world.center().x() - s * .06, world.bottom())
    lit.closeSubpath()
    shade = QLinearGradient(world.center().x() - s * .1, 0, world.right(), 0)
    shade.setColorAt(0, QColor(T.accent))
    shade.setColorAt(.75, QColor(T.text))
    p.setPen(Qt.NoPen)
    p.setBrush(shade)
    p.drawPath(lit)
    p.restore()


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 256):
        image = QPixmap(size, size)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#0C0B10"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(0, 0, size, size), size * .23, size * .23)
        draw_logo(p, QRectF(size * .1, size * .1, size * .8, size * .8))
        p.end()
        result.addPixmap(image)
    return result


class Logo(QWidget):
    def __init__(self, size=28, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        draw_logo(QPainter(self), QRectF(self.rect()))
