"""PyQt5 desktop interface: the bridge from backend threads, and startup.

Backend events arrive on worker threads; QtBridge turns them into queued Qt
signals so widgets are only ever touched on the UI thread.
"""
import signal
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QApplication

from Backend.EventBus import bus
from Backend.Logger import get_logger
from Frontend import shell, theme

log = get_logger("ui")


class QtBridge(QObject):
    status = pyqtSignal(str)
    mic = pyqtSignal(bool)
    message = pyqtSignal(str, str)
    image = pyqtSignal(str)
    ptt = pyqtSignal(bool)
    stream = pyqtSignal(str, bool)
    notice = pyqtSignal(str)
    metrics = pyqtSignal(str)
    documents = pyqtSignal()
    approval = pyqtSignal(object)
    private = pyqtSignal(bool)
    meta = pyqtSignal(object)
    task = pyqtSignal(object)
    conversation = pyqtSignal()
    level = pyqtSignal(float, str)

    EVENTS = ("status", "mic", "message", "image", "ptt", "stream", "notice", "metrics", "documents",
              "approval", "private", "meta", "task", "conversation", "level")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._signals = {name: getattr(self, name) for name in self.EVENTS}
        self._unsubscribe = bus.subscribe(self._forward)

    def _forward(self, event, *args):
        if event in self._signals:
            self._signals[event].emit(*args)

    def close(self):
        self._unsubscribe()


class MainWindow(shell.MainWindow):
    def __init__(self):
        super().__init__(QtBridge)


_app = None  # module-level so Qt outlives every widget; otherwise exit can crash


def create_app() -> QApplication:
    """Create the application with sharp rendering at every Windows scale setting."""
    global _app
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    _app = QApplication.instance() or QApplication(sys.argv[:1])
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DavidAI.Desktop")  # own taskbar icon
    return _app


def _report(kind, error, trace):
    """PyQt ends the process on an unhandled error in a slot unless a hook is installed."""
    if issubclass(kind, KeyboardInterrupt):
        QApplication.quit()
        return
    log.error("Interface error", exc_info=(kind, error, trace))


def GraphicalUserInterface() -> int:
    """Show the window and block until it closes. Returns the exit code."""
    app = create_app()
    sys.excepthook = _report
    window = MainWindow()
    window.show()
    if not theme.pref("welcomed"):
        window.welcome.open()
    # Qt's loop hides Ctrl+C from Python; a periodic no-op lets the handler run.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(500)
    code = app.exec_()
    window.bridge.close()  # quitting does not always close the window first
    return code


if __name__ == "__main__":
    from Backend.Main import main
    sys.exit(main())
