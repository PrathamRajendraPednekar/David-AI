"""Microphone capture and speech recognition. Audio libraries load on first use."""
import time
from typing import Callable

from Backend.Config import get_settings
from Backend.EventBus import bus
from Backend.Logger import get_logger
from Backend.TextToSpeech import loudness

log = get_logger("stt")

LISTEN_TIMEOUT = 10  # seconds to wait for speech to begin
PHRASE_LIMIT = 20
MIN_HOLD = 0.3       # shorter push-to-talk presses are treated as accidental
MAX_HOLD = 30
SERVICE_TIMEOUT = 15

_QUESTION_WORDS = ("how", "what", "who", "why", "which", "whose", "whom",
                   "can you", "what's", "where's", "how's")


class SpeechUnavailable(RuntimeError):
    """Voice input cannot work until something changes. Safe to show to the user."""


class SpeechServiceError(RuntimeError):
    """A temporary recognition failure; trying again may work. Safe to show to the user."""


class _Released(Exception):
    """The microphone was switched off during capture."""


class _GuardedStream:
    """Ends a capture as soon as the microphone is no longer wanted."""

    def __init__(self, stream, active: Callable[[], bool]):
        self._stream, self._active = stream, active

    def read(self, size):
        if not self._active():
            raise _Released
        data = self._stream.read(size)
        bus.publish("level", loudness(data, 4), "mic")
        return data

    def close(self):
        self._stream.close()


def QueryModifier(query: str) -> str:
    query = query.lower().strip()
    if not query:
        return ""
    if query[-1] not in ".?!":
        query += "?" if any(word + " " in query for word in _QUESTION_WORDS) else "."
    return query.capitalize()


def UniversalTranslator(text: str) -> str:
    try:
        import mtranslate
        return mtranslate.translate(text, "en", "auto") or text
    except Exception as e:
        log.warning("Translation failed, using original text: %s", type(e).__name__)
        return text


def _open():
    if get_settings().demo_mode:
        raise SpeechUnavailable("The microphone is not used in demo mode.")
    try:
        import speech_recognition as sr
        recognizer, microphone = sr.Recognizer(), sr.Microphone()
    except (ImportError, AttributeError) as e:
        # speech_recognition reports a missing PyAudio as AttributeError.
        log.warning("Speech libraries unavailable: %s", e)
        raise SpeechUnavailable("Voice input needs SpeechRecognition and PyAudio installed.") from e
    except OSError as e:
        log.warning("No microphone: %s", e)
        raise SpeechUnavailable("No microphone was found.") from e
    recognizer.operation_timeout = SERVICE_TIMEOUT
    return sr, recognizer, microphone


def _recognize(sr, recognizer, audio) -> str:
    try:
        text = recognizer.recognize_google(audio)
    except sr.UnknownValueError:
        return ""
    except (sr.RequestError, OSError) as e:  # a timeout is an OSError
        log.warning("Speech service failed: %s", type(e).__name__)
        raise SpeechServiceError("The speech recognition service is unreachable.") from e
    return QueryModifier(UniversalTranslator(text))


class Listener:
    """Hands-free capture. Calibrates once per session, not before every sentence."""

    def __init__(self):
        self._threshold = None

    def reset(self) -> None:
        self._threshold = None

    def listen(self, active: Callable[[], bool]) -> str:
        """Listen for one sentence. Returns "" for silence, noise or a switched-off mic."""
        sr, recognizer, microphone = _open()
        recognizer.pause_threshold = 1.2
        recognizer.non_speaking_duration = 0.8
        recognizer.dynamic_energy_threshold = True
        try:
            with microphone as source:
                source.stream = _GuardedStream(source.stream, active)
                fixed = get_settings().mic_energy_threshold
                if fixed:
                    recognizer.energy_threshold = fixed
                    recognizer.dynamic_energy_threshold = False
                elif self._threshold is None:
                    recognizer.adjust_for_ambient_noise(source, duration=0.5)
                else:
                    recognizer.energy_threshold = self._threshold
                audio = recognizer.listen(source, timeout=LISTEN_TIMEOUT,
                                          phrase_time_limit=PHRASE_LIMIT)
                self._threshold = recognizer.energy_threshold
        except (sr.WaitTimeoutError, _Released):
            return ""
        except (OSError, AttributeError) as e:
            # A stream that fails to open surfaces as AttributeError.
            log.warning("Microphone could not be opened: %s", e)
            raise SpeechUnavailable("The microphone could not be opened.") from e
        if not active():  # switched off while listening: do not upload the audio
            return ""
        return _recognize(sr, recognizer, audio)


def push_to_talk(held: Callable[[], bool], on_captured: Callable[[], None]) -> str:
    """Record while held() is true, then transcribe. Returns "" if nothing was understood."""
    sr, recognizer, microphone = _open()
    frames, start = [], time.monotonic()
    try:
        with microphone as source:
            rate, width = source.SAMPLE_RATE, source.SAMPLE_WIDTH
            while held() and time.monotonic() - start < MAX_HOLD:
                frames.append(source.stream.read(source.CHUNK))
                bus.publish("level", loudness(frames[-1], 4), "mic")
    except (OSError, AttributeError) as e:
        log.warning("Microphone could not be opened: %s", e)
        raise SpeechUnavailable("The microphone could not be opened.") from e
    data = b"".join(frames)
    on_captured()
    if len(data) < MIN_HOLD * rate * width:
        return ""
    return _recognize(sr, recognizer, sr.AudioData(data, rate, width))
