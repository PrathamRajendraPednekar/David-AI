"""Thread-safe link between the backend and its frontends.

Frontends submit commands to a queue; the backend publishes events to subscribers.
This replaces the polled Frontend/Files/*.data files. Callbacks run on the
publishing thread, so each frontend must marshal onto its own thread
(Qt signals in GUI.py, the asyncio loop in Server.py).
"""
import itertools
import queue
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional, Tuple

from Backend.Logger import get_logger

log = get_logger("bus")

STATUS_IDLE = "Available ..."
STATUS_LISTENING = "Listening ..."
STATUS_SPEAKING = "Speaking ..."


@dataclass(frozen=True)
class Command:
    text: str
    image_path: Optional[str] = None
    kind: str = "query"  # or a task name understood by AssistantService
    items: Tuple[str, ...] = ()  # file paths or document ids
    id: int = field(default_factory=itertools.count(1).__next__)


class EventBus:
    """Events:
    status(str), mic(bool), ptt(bool), image(path), error(str), metrics(str)
    message(sender, text)    a finished message
    stream(text, replace)    the whole answer so far; replace = regenerating the last answer
    documents()              the document list or selection changed
    approval(info)           dict with id, title and text, or None when nothing is waiting
    private(bool)            private chat switched on or off
    meta(dict)               kind of the assistant message that follows
    task(dict)               a task started or one of its steps changed
    conversation()           another conversation is now open
    level(value, source)     real audio level, 0 to 1, from "mic" or "speech"
    notice(text)             information unrelated to the current answer
    """

    def __init__(self):
        self._commands = queue.Queue()
        self._subscribers = []
        self._lock = threading.Lock()
        self._status = STATUS_IDLE
        self.mic_on = threading.Event()
        self.ptt = threading.Event()    # push-to-talk is held
        self.voice = threading.Event()  # either of the two above
        self.busy = threading.Event()

    # Commands (frontend -> backend)
    def submit(self, text: str, image_path: Optional[str] = None) -> None:
        text = (text or "").strip()
        if text or image_path:
            self._commands.put(Command(text, image_path))

    def submit_task(self, kind: str, items: Tuple[str, ...] = ()) -> None:
        self._commands.put(Command("", kind=kind, items=items))

    def next_command(self, timeout: float = 0.5) -> Optional[Command]:
        try:
            return self._commands.get(timeout=timeout)
        except queue.Empty:
            return None

    # Events (backend -> frontend)
    def subscribe(self, callback: Callable) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe():
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)
        return unsubscribe

    def publish(self, event: str, *args) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for callback in subscribers:
            try:
                callback(event, *args)
            except Exception:
                log.exception("Subscriber failed while handling '%s'", event)

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    def set_status(self, status: str) -> None:
        with self._lock:
            if status == self._status:
                return
            self._status = status
        self.publish("status", status)

    def set_idle(self) -> None:
        self.set_status(STATUS_LISTENING if self.mic_on.is_set() else STATUS_IDLE)

    def _set_voice(self, flag: threading.Event, active: bool) -> None:
        with self._lock:
            flag.set() if active else flag.clear()
            wanted = self.mic_on.is_set() or self.ptt.is_set()
            self.voice.set() if wanted else self.voice.clear()

    def set_ptt(self, active: bool) -> None:
        if active and self.mic_on.is_set():
            return  # hands-free already has the microphone
        self._set_voice(self.ptt, active)
        self.publish("ptt", active)

    def set_mic(self, active: bool) -> None:
        self._set_voice(self.mic_on, active)
        self.publish("mic", active)
        if self.status in (STATUS_IDLE, STATUS_LISTENING):
            self.set_idle()


bus = EventBus()
