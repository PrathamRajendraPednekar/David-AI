"""Interruptible speech. Synthesis and playback both run off the calling thread."""
import asyncio
import os
import random
import re
import tempfile
import threading
import time
from array import array
from typing import Callable, List, Optional

from Backend.Config import get_settings
from Backend.EventBus import bus
from Backend.Logger import get_logger

log = get_logger("tts")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

_lock = threading.Lock()
_play_lock = threading.Lock()  # one utterance uses the mixer at a time
_current: Optional[threading.Event] = None  # cancel flag of the active utterance
_last_active = float("-inf")  # time.monotonic() when speech last ended
_spoken_text = ""

ECHO_TAIL = 0.7  # seconds that speaker sound can linger after playback
# Used when the online voice list cannot be loaded.
FALLBACK_VOICES = ["en-US-ChristopherNeural", "en-US-AriaNeural", "en-US-GuyNeural",
                   "en-GB-RyanNeural", "en-GB-SoniaNeural", "en-IN-NeerjaNeural",
                   "en-IN-PrabhatNeural"]

_TRUNCATED = [
    "The rest of the result has been printed to the chat screen.",
    "You can see the rest of the text on the chat screen.",
    "Please check the chat screen for more information.",
]


def _shorten(text: str) -> str:
    parts = text.split(".")
    if len(parts) > 4 and len(text) > 250:
        return ". ".join(parts[:2]) + ". " + random.choice(_TRUNCATED)
    return text


async def _synthesize(text: str, path: str) -> None:
    import edge_tts
    s = get_settings()
    communicate = edge_tts.Communicate(text, s.voice, pitch="+5Hz", rate=f"{s.speech_rate:+d}%")
    await asyncio.wait_for(communicate.save(path), timeout=30)


LEVEL_SECONDS = 0.05


def loudness(data: bytes, step: int = 1) -> float:
    """Level of 16-bit audio from 0 to 1, scaled so ordinary speech uses most of the range."""
    samples = array("h", data[:len(data) // 2 * 2])[::step]
    if not samples:
        return 0.0
    rms = (sum(s * s for s in samples) / len(samples)) ** 0.5
    return min(1.0, (rms / 9000) ** 0.7)


def _levels(pygame, path: str) -> List[float]:
    """Loudness of the file about to be played, in LEVEL_SECONDS slices."""
    try:
        rate, bits, channels = pygame.mixer.get_init()
        if bits != -16:
            return []
        raw = pygame.mixer.Sound(path).get_raw()
        size = int(rate * LEVEL_SECONDS) * channels * 2
        return [loudness(raw[i:i + size], 16) for i in range(0, len(raw), size)]
    except Exception as e:  # only the animation depends on this
        log.info("Speech levels unavailable: %s", type(e).__name__)
        return []


def speakable(text: str) -> str:
    """Remove Markdown marks that would be read aloud."""
    text = re.sub(r"```.*?(?:```|$)", " The code is on the screen. ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\(\S+?\)", r"\1", text)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|[-*+]|>)\s+", "", text)
    return re.sub(r"\*\*|__|`", "", text)


def _play(path: str, cancelled: threading.Event) -> None:
    import pygame
    with _play_lock:
        if cancelled.is_set():
            return
        pygame.mixer.init()
        try:
            levels = _levels(pygame, path)
            pygame.mixer.music.load(path)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy() and not cancelled.is_set():
                index = int(max(0, pygame.mixer.music.get_pos()) / 1000 / LEVEL_SECONDS)
                if index < len(levels):
                    bus.publish("level", levels[index], "speech")
                time.sleep(LEVEL_SECONDS)
            pygame.mixer.music.stop()
        finally:
            bus.publish("level", 0.0, "speech")
            pygame.mixer.quit()


def _run(text, cancelled, on_done):
    global _current, _last_active
    path = None
    try:
        fd, path = tempfile.mkstemp(prefix="david_tts_", suffix=".mp3")
        os.close(fd)
        asyncio.run(_synthesize(text, path))
        _play(path, cancelled)
    except Exception as e:
        log.warning("Speech unavailable: %s: %s", type(e).__name__, e)
    finally:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
        with _lock:
            finished = _current is cancelled
            if finished:
                _current = None
                _last_active = time.monotonic()
        # A cancelled or replaced utterance must not reset the newer status.
        if finished and on_done:
            on_done()


def IsSpeaking() -> bool:
    with _lock:
        return _current is not None


def SpokeSince(moment: float) -> bool:
    """True if speech may have been audible at any point after `moment`."""
    with _lock:
        return _current is not None or _last_active + ECHO_TAIL >= moment


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", re.sub(r"['’]", "", text.lower())))


def IsEcho(heard: str) -> bool:
    """True if the heard words are part of what was last spoken."""
    heard = _words(heard)
    return bool(heard) and f" {heard} " in f" {_words(_spoken_text)} "


def ListVoices() -> List[str]:
    """Return available voice names. Blocks on the network: call it off the UI thread."""
    if not get_settings().demo_mode:
        try:
            import edge_tts
            voices = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), timeout=10))
            return sorted(v["ShortName"] for v in voices)
        except Exception as e:
            log.warning("Voice list unavailable: %s", type(e).__name__)
    return list(FALLBACK_VOICES)


def StopSpeech() -> None:
    global _current, _last_active
    with _lock:
        if _current is not None:
            _current.set()
            _current = None
            _last_active = time.monotonic()


def TextToSpeech(text: str, on_done: Optional[Callable] = None) -> None:
    """Speak in the background; on_done runs after playback finishes or fails."""
    global _current, _spoken_text
    s = get_settings()
    if s.demo_mode or not s.speak_replies or not text.strip():
        if on_done:
            on_done()
        return
    text = _shorten(speakable(text))
    cancelled = threading.Event()
    with _lock:
        if _current is not None:
            _current.set()
        _current = cancelled
        _spoken_text = text
    threading.Thread(target=_run, args=(text, cancelled, on_done),
                     name="tts", daemon=True).start()
