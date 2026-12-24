"""Native behavior for the frameless window: resizing, snapping, shadow, title bar dragging."""
import ctypes
import sys
from ctypes import wintypes

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QMainWindow

from Frontend.theme import T
from Frontend.widgets import IconButton

NATIVE = sys.platform == "win32"
EDGE = 7


class _Margins(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int) for n in ("left", "right", "top", "bottom")]


class FramelessWindow(QMainWindow):
    """Subclasses set self.title_bar; its empty area moves the window."""
    title_bar = None

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinMaxButtonsHint)
        self._native = NATIVE and QGuiApplication.platformName() == "windows"
        if self._native:
            u, hwnd = ctypes.windll.user32, int(self.winId())
            u.GetWindowLongW.argtypes, u.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int), (wintypes.HWND, ctypes.c_int, wintypes.LONG)
            u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, *(ctypes.c_int,) * 4, wintypes.UINT)
            u.IsZoomed.argtypes = (wintypes.HWND,)
            u.GetDpiForWindow.argtypes = (wintypes.HWND,)
            u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
            # caption + thick frame + min/max boxes: enables snapping, shadow and system animations
            style = u.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
            u.SetWindowLongW(hwnd, -16, ctypes.c_long(style | 0x00C00000 | 0x00040000 | 0x00030000).value)
            try:
                dwm = ctypes.windll.dwmapi
                dwm.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(_Margins(0, 0, 1, 0)))
                for attribute, value in ((20, 1), (33, 2)):  # dark frame, rounded corners
                    dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), attribute, ctypes.byref(ctypes.c_int(value)), 4)
            except (AttributeError, OSError):
                pass
            u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0027)  # apply the new frame, keep size and place

    def nativeEvent(self, kind, message):
        if not getattr(self, "_native", False) or kind != b"windows_generic_MSG":
            return super().nativeEvent(kind, message)
        msg = wintypes.MSG.from_address(int(message))
        user = ctypes.windll.user32
        if msg.message == 0x0083 and msg.wParam:  # WM_NCCALCSIZE: the client area covers the frame
            if user.IsZoomed(msg.hWnd):
                dpi = user.GetDpiForWindow(msg.hWnd) or 96
                pad = user.GetSystemMetricsForDpi(92, dpi)
                x, y = (user.GetSystemMetricsForDpi(i, dpi) + pad for i in (32, 33))
                r = wintypes.RECT.from_address(msg.lParam)
                r.left, r.right, r.top, r.bottom = r.left + x, r.right - x, r.top + y, r.bottom - y
            return True, 0
        if msg.message == 0x0084:  # WM_NCHITTEST
            r = wintypes.RECT()
            user.GetWindowRect(msg.hWnd, ctypes.byref(r))
            x = ctypes.c_short(msg.lParam & 0xFFFF).value - r.left
            y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value - r.top
            ratio = (user.GetDpiForWindow(msg.hWnd) or 96) / 96
            if not user.IsZoomed(msg.hWnd):
                edge = EDGE * ratio
                left, right = x < edge, x >= r.right - r.left - edge
                top, bottom = y < edge, y >= r.bottom - r.top - edge
                for hit, code in ((top and left, 13), (top and right, 14), (bottom and left, 16), (bottom and right, 17),
                                  (left, 10), (right, 11), (top, 12), (bottom, 15)):
                    if hit:
                        return True, code
            scale = self.devicePixelRatioF()
            if self._is_caption(QPoint(int(x / scale), int(y / scale))):
                return True, 2
        return super().nativeEvent(kind, message)

    def _is_caption(self, point):
        bar = self.title_bar
        if bar is None or not bar.isVisible():
            return False
        inside = bar.mapFrom(self, point)
        if not bar.rect().contains(inside):
            return False
        child = bar.childAt(inside)
        while child is not None and child is not bar:
            if child.focusPolicy() != Qt.NoFocus or isinstance(child, IconButton):
                return False
            child = child.parentWidget()
        top = self.childAt(point)  # an overlay may cover the title bar
        return top is None or top is bar or bar.isAncestorOf(top)

    def toggle_maximized(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()
