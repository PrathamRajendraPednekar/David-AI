"""Microphone, push-to-talk, self-recognition and voice settings, with fake audio."""
import json
import sys
import threading
import time
import types

import pytest

from Backend import Assistant, SpeechToText, TextToSpeech
from Backend.Config import clean_preferences, configure, get_settings, save_preferences
from Backend.EventBus import bus
from Backend.SpeechToText import Listener, SpeechServiceError


def wait_for(condition, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


class FakeSR(types.ModuleType):
    """Stands in for speech_recognition."""
    class WaitTimeoutError(Exception): pass
    class UnknownValueError(Exception): pass
    class RequestError(Exception): pass

    def __init__(self):
        super().__init__("speech_recognition")
        self.result, self.uploads, self.calibrations = "hello there", [], 0
        fake = self

        class Microphone:
            SAMPLE_RATE, SAMPLE_WIDTH, CHUNK = 16000, 2, 1600
            def __enter__(self):
                self.stream = types.SimpleNamespace(read=self.read, close=lambda: None)
                return self
            def __exit__(self, *_): self.stream.close()
            def read(self, size):
                time.sleep(0.01)
                return b"\0" * 320  # 10 ms of audio

        class Recognizer:
            energy_threshold = 300
            def adjust_for_ambient_noise(self, source, duration):
                fake.calibrations += 1
            def listen(self, source, timeout, phrase_time_limit):
                for _ in range(20):
                    source.stream.read(1600)
                if fake.result is fake.WaitTimeoutError:
                    raise fake.WaitTimeoutError
                return "audio"
            def recognize_google(self, audio):
                fake.uploads.append(audio)
                if isinstance(fake.result, type):
                    raise fake.result()
                return fake.result
        self.Microphone, self.Recognizer = Microphone, Recognizer
        self.AudioData = lambda data, rate, width: data


@pytest.fixture
def sr(monkeypatch):
    fake = FakeSR()
    monkeypatch.setitem(sys.modules, "speech_recognition", fake)
    monkeypatch.setattr(SpeechToText, "UniversalTranslator", lambda t: t)
    return fake


@pytest.fixture
def heard(monkeypatch):
    texts = []
    monkeypatch.setattr(Assistant, "submit", texts.append)
    return texts


@pytest.fixture
def service():
    s = Assistant.AssistantService()
    s.start()
    yield s
    s.stop()


def test_microphone_is_off_until_enabled(service, sr, heard):
    time.sleep(0.5)
    assert not bus.voice.is_set() and not heard and sr.calibrations == 0


def test_hands_free_and_disable(service, sr, heard):
    bus.set_mic(True)
    assert wait_for(lambda: len(heard) >= 2)
    assert heard[0] == "Hello there." and sr.calibrations == 1  # once per session
    bus.set_mic(False)
    assert wait_for(lambda: bus.status == "Available ...")


def test_switching_off_ends_capture_without_upload(sr):
    active = threading.Event()
    active.set()
    threading.Timer(0.05, active.clear).start()
    assert Listener().listen(active.is_set) == "" and sr.uploads == []


@pytest.mark.parametrize("outcome", ["WaitTimeoutError", "UnknownValueError"])
def test_silence_and_noise_return_nothing(sr, outcome):
    sr.result = getattr(sr, outcome)
    assert Listener().listen(lambda: True) == ""


def test_service_error_is_temporary(sr):
    sr.result = sr.RequestError
    with pytest.raises(SpeechServiceError):
        Listener().listen(lambda: True)


def test_repeated_service_errors_turn_mic_off(service, sr, notices, monkeypatch):
    sr.result = sr.RequestError
    bus.set_mic(True)
    assert wait_for(lambda: not bus.mic_on.is_set(), 8)
    assert len(notices()) == 2


def test_long_silence_turns_mic_off(service, sr, notices):
    configure(mic_idle_seconds=1)
    sr.result = sr.WaitTimeoutError
    bus.set_mic(True)
    assert wait_for(lambda: not bus.mic_on.is_set())
    assert "turned the microphone off" in notices()[-1]


def test_push_to_talk(service, sr, heard):
    Assistant.set_push_to_talk(True)
    time.sleep(0.8)
    assert sr.uploads == []  # nothing is sent while the button is held
    Assistant.set_push_to_talk(False)
    assert wait_for(lambda: heard) and heard == ["Hello there."]
    assert not bus.voice.is_set()


def test_short_press_is_ignored(service, sr, heard, notices):
    Assistant.set_push_to_talk(True)
    time.sleep(0.02)
    Assistant.set_push_to_talk(False)
    time.sleep(0.5)
    assert not heard and not sr.uploads


def test_push_to_talk_is_refused_while_hands_free():
    bus.set_mic(True)
    bus.set_ptt(True)
    assert not bus.ptt.is_set()


# Self-recognition
@pytest.mark.parametrize("said,accepted", [
    ("the weather is sunny", False), ("stop speaking", True),
    ("please continue and then stop reading the whole thing", False)])
def test_only_stop_commands_count_while_speaking(service, sr, heard, monkeypatch, said, accepted):
    monkeypatch.setattr(TextToSpeech, "_current", threading.Event())
    sr.result = said
    bus.set_mic(True)
    assert wait_for(lambda: len(sr.uploads) >= 2)
    assert bool(heard) is accepted


def test_own_words_are_recognised_as_echo(monkeypatch):
    monkeypatch.setattr(TextToSpeech, "_spoken_text", "Say 'stop speaking' to interrupt me.")
    assert TextToSpeech.IsEcho("Stop speaking.") and not TextToSpeech.IsEcho("Stop reading.")


def test_speech_tail_is_covered():
    moment = time.monotonic()
    assert not TextToSpeech.SpokeSince(moment)
    TextToSpeech._current = threading.Event()
    TextToSpeech.StopSpeech()
    assert TextToSpeech.SpokeSince(moment) and TextToSpeech.SpokeSince(moment + 0.3)


# Settings
def test_voice_settings_reach_edge_tts(monkeypatch, tmp_path):
    import asyncio
    import edge_tts
    seen = {}

    class Fake:
        def __init__(self, text, voice, **options): seen.update(voice=voice, **options)
        async def save(self, path): pass
    monkeypatch.setattr(edge_tts, "Communicate", Fake)
    save_preferences(voice="en-GB-SoniaNeural", speech_rate=25)
    asyncio.run(TextToSpeech._synthesize("hi", "x"))
    assert (seen["voice"], seen["rate"]) == ("en-GB-SoniaNeural", "+25%")
    stored = json.loads((tmp_path / "Data" / "preferences.json").read_text())
    assert stored == {"voice": "en-GB-SoniaNeural", "speech_rate": 25, "speak_replies": True,
                      "speak_document_text": False, "memory_enabled": True, "permissions": {},
                      "memory_retention_days": 0, "history_retention_days": 0}


def test_invalid_preferences_are_ignored():
    assert clean_preferences({"voice": "<x>", "speech_rate": 999, "speak_replies": "no",
                              "groq_api_key": "x"}) == {"speech_rate": 100}
    assert clean_preferences([1]) == {}


def test_voice_list_falls_back_offline(monkeypatch):
    import edge_tts

    async def fail(): raise OSError
    monkeypatch.setattr(edge_tts, "list_voices", fail)
    assert get_settings().voice in TextToSpeech.ListVoices()


def test_muted_replies_finish_immediately():
    configure(speak_replies=False)
    done = []
    TextToSpeech.TextToSpeech("hi", lambda: done.append(1))
    assert done and not TextToSpeech.IsSpeaking()
