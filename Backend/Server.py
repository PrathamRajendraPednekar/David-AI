"""Local WebSocket server used by the Tauri frontend."""
import asyncio
import base64
import binascii
import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import websockets

from Backend import ChatStore
from Backend.Assistant import regenerate, stop_generation, submit
from Backend.Config import get_settings
from Backend.EventBus import bus
from Backend.Logger import get_logger

log = get_logger("server")

# Browsers do not apply same-origin rules to WebSockets, so without this list any
# website could drive the assistant. None allows local non-browser clients.
ALLOWED_ORIGINS = [None, "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                   "http://localhost:1420", "http://127.0.0.1:1420"]
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
MAX_MESSAGE_BYTES = 20 * 1024 * 1024
_THINKING = ("think", "process", "analyz", "writ", "generat", "initiat", "prepar", "open", "recogn", "index", "search", "step")


def normalize_status(status: str) -> str:
    value = status.lower()
    if "listen" in value:
        return "listening"
    if any(k in value for k in _THINKING):
        return "thinking"
    return "speaking" if "speak" in value else "idle"


def _event_payload(event: str, *args) -> Optional[dict]:
    if event == "status":
        return {"type": "status", "value": normalize_status(args[0])}
    if event == "mic":
        return {"type": "mic", "active": args[0]}
    if event == "error":
        return {"type": "error", "message": args[0]}
    if event == "message" and args[0] == "assistant":  # the client adds user messages itself
        return {"type": "message", "sender": "assistant", "text": args[1],
                "timestamp": datetime.now().strftime("%I:%M %p")}
    if event == "private":
        return {"type": "chat_cleared"}
    if event == "notice":
        return _event_payload("message", "assistant", args[0])
    if event == "image":
        path = Path(args[0])
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return {"type": "image", "dataUrl": f"data:image/png;base64,{data}", "path": path.name}
    return None


def _history(messages) -> dict:
    return {"type": "history", "messages": [
        {"sender": "user" if m.get("role") == "user" else "assistant", "text": m["content"]}
        for m in messages if m.get("content")]}


def _conversations() -> dict:
    return {"type": "conversations_list", "conversations": ChatStore.list_conversations()}


def _save_upload(name: str, data: str) -> str:
    suffix = Path(str(name)).suffix.lower()
    if suffix not in IMAGE_SUFFIXES:
        raise ValueError("Unsupported image type")
    content = base64.b64decode(data, validate=True)
    folder = get_settings().uploads_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(content)
    return str(path)


class WebSocketServer:
    def __init__(self):
        self._clients = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop: Optional[asyncio.Event] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self.running = False

    def start(self, timeout: float = 5.0) -> bool:
        """Start in the background. Returns False if the port is unavailable."""
        self._thread = threading.Thread(target=self._run, name="websocket", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.running

    def stop(self, timeout: float = 3.0) -> None:
        if self.running:
            try:
                self._loop.call_soon_threadsafe(self._stop.set)
            except RuntimeError:
                pass  # loop already closed
        if self._thread:
            self._thread.join(timeout)

    def _run(self) -> None:
        try:
            asyncio.run(self._serve())
        except OSError as e:
            log.warning("WebSocket server not started: %s", e)
        except Exception:
            log.exception("WebSocket server stopped unexpectedly")
        finally:
            self.running = False
            self._ready.set()

    async def _serve(self) -> None:
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        port = get_settings().ws_port
        async with websockets.serve(self._handler, "localhost", port,
                                    origins=ALLOWED_ORIGINS, max_size=MAX_MESSAGE_BYTES):
            unsubscribe = bus.subscribe(self._on_event)
            self.running = True
            self._ready.set()
            log.info("WebSocket server listening on ws://localhost:%s", port)
            try:
                await self._stop.wait()
            finally:
                unsubscribe()

    def _on_event(self, event, *args) -> None:
        if not self._clients:
            return
        payload = _event_payload(event, *args)
        if payload:
            # Scheduling in publish order keeps status updates in sequence.
            self._loop.call_soon_threadsafe(self._broadcast, payload)

    def _broadcast(self, payload: dict) -> None:
        websockets.broadcast(self._clients, json.dumps(payload))

    async def _handler(self, websocket) -> None:
        async def send(payload):
            await websocket.send(json.dumps(payload))

        try:
            await send({"type": "status", "value": normalize_status(bus.status)})
            await send({"type": "mic", "active": bus.mic_on.is_set()})
            await send(_conversations())
            await send(_history(ChatStore.get_messages()[-20:]))
            self._clients.add(websocket)
            async for raw in websocket:
                try:
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise ValueError("Expected a JSON object")
                    await self._dispatch(data, send)
                except (ValueError, TypeError, AttributeError, binascii.Error) as e:
                    log.warning("Rejected client message: %s", e)
                    await send({"type": "error", "message": "Invalid request"})
                except OSError:
                    log.exception("Storage error while handling client message")
                    await send({"type": "error", "message": "Could not access saved data"})
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self._clients.discard(websocket)

    async def _dispatch(self, data: dict, send) -> None:
        kind = data.get("type")
        if kind in ("user_query", "query"):
            text = (data.get("text") or "").strip()
            image = None
            if data.get("attachedFile"):
                # A bare filename is never opened: clients must send the image itself.
                if not data.get("imageData"):
                    raise ValueError("Attachment without image data")
                image = _save_upload(data["attachedFile"], data["imageData"])
            submit(text, image)
        elif kind == "stop_generation":
            stop_generation()
        elif kind == "regenerate":
            regenerate()
        elif kind in ("mic_toggle", "mic"):
            bus.set_mic(bool(data.get("active", False)))
        elif kind == "new_chat":
            ChatStore.archive_current()
            ChatStore.clear()
            await send({"type": "chat_cleared"})
            self._broadcast(_conversations())
        elif kind == "rename_conversation":
            title = (data.get("title") or "").strip()
            if title and ChatStore.rename(data.get("id"), title):
                self._broadcast(_conversations())
        elif kind == "delete_conversation":
            if ChatStore.delete(data.get("id")):
                await send({"type": "chat_cleared"})
            self._broadcast(_conversations())
        elif kind == "load_conversation":
            ChatStore.archive_current()
            messages = ChatStore.load(data.get("id"))
            if messages is not None:
                await send(_history(messages))
                self._broadcast(_conversations())
        else:
            log.warning("Unknown client message type")
