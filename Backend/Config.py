"""Central application configuration.

Values come from environment variables first, then the project's .env file.
An empty value always means "use the default" or "feature not configured".
"""
import dataclasses
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple

from dotenv import dotenv_values, set_key

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GRAPHICS_DIR = PROJECT_ROOT / "Frontend" / "Graphics"
CALL_TEMPLATES_DIR = PROJECT_ROOT / "Backend" / "Whatsup_calling"


@dataclass(frozen=True)
class Settings:
    username: str = "User"
    assistant_name: str = "David"
    voice: str = "en-US-ChristopherNeural"
    groq_api_key: str = field(default="", repr=False)
    gemini_api_key: str = field(default="", repr=False)
    serp_api_key: str = field(default="", repr=False)
    # Checked against the providers' model and deprecation pages on 2026-12-25.
    groq_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-20b"
    gemini_model: str = "gemini-3.8-flash"
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    ai_providers: Tuple[str, ...] = ("groq", "gemini")  # allow-list, in order of preference
    allow_sensitive_fallback: bool = False
    context_messages: int = 20
    context_chars: int = 12000
    speech_rate: int = -10  # percent
    speak_replies: bool = True
    mic_idle_seconds: int = 120  # hands-free turns off after this much silence; 0 = never
    mic_energy_threshold: int = 0  # 0 = calibrate to the room
    speak_document_text: bool = False  # speech is synthesised online by Microsoft
    chunk_size: int = 900  # characters; the embedding model reads about 1000
    chunk_overlap: int = 150
    rag_top_k: int = 5
    rag_chars: int = 5000        # document text sent per question
    rag_task_chars: int = 12000  # and per summary, comparison and similar tasks
    memory_enabled: bool = True
    memory_items: int = 5   # saved memories added to a request, at most
    memory_chars: int = 600
    memory_retention_days: int = 0   # 0 = keep until forgotten
    history_retention_days: int = 0  # archived conversations and task history; 0 = keep
    permissions: Dict[str, str] = field(default_factory=dict)  # tool name -> level
    apps: Dict[str, str] = field(default_factory=dict)  # extra applications David may start
    embeddings_enabled: bool = True
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    contacts: Dict[str, str] = field(default_factory=dict, repr=False)
    demo_mode: bool = False
    ws_port: int = 8765
    log_level: str = "INFO"
    base_data_dir: Path = PROJECT_ROOT / "Data"
    content_dir: Path = PROJECT_ROOT / "Content AI"
    images_dir: Path = PROJECT_ROOT / "Generated_Images"

    @property
    def data_dir(self) -> Path:
        # Simulated conversations never mix with real ones.
        return self.base_data_dir / "demo" if self.demo_mode else self.base_data_dir

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def secrets(self):
        return [s for s in (self.groq_api_key, self.gemini_api_key, self.serp_api_key) if s]


def parse_contacts(raw: str) -> Dict[str, str]:
    """Parse 'name:+15550100000, other:+15550100001'. Invalid entries are skipped."""
    contacts = {}
    for entry in (raw or "").split(","):
        name, _, number = entry.partition(":")
        number = re.sub(r"[\s\-()]", "", number)
        if name.strip() and re.fullmatch(r"\+\d{8,15}", number):
            contacts[name.strip().lower()] = number
    return contacts


PREFERENCES_FILE = PROJECT_ROOT / "Data" / "preferences.json"
_VOICE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]+)+")


def clean_preferences(raw) -> dict:
    """Keep only valid preferences."""
    raw, result = raw if isinstance(raw, dict) else {}, {}
    if isinstance(raw.get("voice"), str) and _VOICE.fullmatch(raw["voice"]):
        result["voice"] = raw["voice"]
    if type(raw.get("speech_rate")) is int:
        result["speech_rate"] = max(-50, min(100, raw["speech_rate"]))
    if isinstance(raw.get("permissions"), dict):
        result["permissions"] = {str(k): v for k, v in raw["permissions"].items()
                                 if v in ("allow", "confirm", "disabled")}
    for name in ("memory_retention_days", "history_retention_days"):
        if type(raw.get(name)) is int and 0 <= raw[name] <= 36500:
            result[name] = raw[name]
    for name in ("speak_replies", "speak_document_text", "memory_enabled"):
        if isinstance(raw.get(name), bool):
            result[name] = raw[name]
    return result


def save_preferences(**values) -> Settings:
    """Apply preferences now and keep them for the next start."""
    settings = configure(**clean_preferences(values))
    path = settings.data_dir / "preferences.json"  # demo changes stay in the demo folder
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({k: getattr(settings, k) for k in
                                ("voice", "speech_rate", "speak_replies",
                                 "speak_document_text", "memory_enabled", "permissions",
                                 "memory_retention_days", "history_retention_days")}, indent=2), encoding="utf-8")
    return settings


def _load_preferences(path: Path = PREFERENCES_FILE) -> dict:
    try:
        return clean_preferences(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def start_demo() -> Settings:
    """Switch to demo mode, with the preferences chosen in earlier demos."""
    settings = configure(demo_mode=True)
    return configure(**_load_preferences(settings.data_dir / "preferences.json"))


ENV_FILE = PROJECT_ROOT / ".env"
API_KEYS = {"GROQ_API_KEY": "groq_api_key", "GEMINI_API_KEY": "gemini_api_key",
            "SERP_API_KEY": "serp_api_key"}


def set_outside_env_file(name: str) -> bool:
    """True if Windows defines the variable, which takes priority over .env."""
    return bool(os.environ.get(name, "").strip())


def save_api_key(name: str, value: str) -> Settings:
    """Store a key in the git-ignored .env file and use it now. "" removes it."""
    value = value.strip()
    if name not in API_KEYS or not re.fullmatch(r"[\x21-\x7e]{0,400}", value) or set(value) & set("'\"\\"):
        raise ValueError("That does not look like an API key.")
    if get_settings().demo_mode:
        raise ValueError("Keys can't be changed in demo mode.")
    if value or ENV_FILE.exists():
        ENV_FILE.touch()
        set_key(str(ENV_FILE), name, value)
    if set_outside_env_file(name):
        return get_settings()
    return configure(**{API_KEYS[name]: value})


def parse_apps(raw: str) -> Dict[str, str]:
    """Parse 'name=C:\\path\\app.exe; other=...'. Only existing .exe files are accepted."""
    apps = {}
    for entry in (raw or "").split(";"):
        name, _, path = entry.partition("=")
        path = Path(path.strip())
        if name.strip() and path.is_absolute() and path.suffix.lower() == ".exe" and path.is_file():
            apps[name.strip().lower()] = str(path)
    return apps


def load_settings(env_file: Optional[Path] = None) -> Settings:
    file_values = dotenv_values(env_file or PROJECT_ROOT / ".env")

    def get(name, *legacy, default=""):
        # Legacy names are read from .env only: "Username" would otherwise match
        # the USERNAME variable that Windows always defines.
        candidates = [os.environ.get(name), file_values.get(name)]
        candidates += [file_values.get(old) for old in legacy]
        return next((v.strip() for v in candidates if v and v.strip()), default)

    def get_int(name, default, low, high):
        try:
            value = int(get(name, default=str(default)))
            return value if low <= value <= high else default
        except ValueError:
            return default

    def get_bool(name, default=False):
        value = get(name).lower()
        return value in ("1", "true", "yes", "on") if value else default

    d = Settings()
    chunk_size = get_int("CHUNK_SIZE", d.chunk_size, 200, 5000)
    # Unknown names are ignored, never replaced: this list is a privacy control.
    names = [n.strip().lower() for n in get("AI_PROVIDERS", default="groq,gemini").split(",")]
    settings = Settings(
        username=get("DAVID_USERNAME", "USERNAME", "Username", default=d.username),
        assistant_name=get("ASSISTANT_NAME", "Assistantname", default=d.assistant_name),
        voice=get("VOICE_NAME", "AssistantVoice", default=d.voice),
        groq_api_key=get("GROQ_API_KEY", "GroqAPIKey"),
        gemini_api_key=get("GEMINI_API_KEY", "GeminiAPIKey"),
        serp_api_key=get("SERP_API_KEY"),
        groq_model=get("GROQ_MODEL", default=d.groq_model),
        groq_fast_model=get("GROQ_FAST_MODEL", default=d.groq_fast_model),
        gemini_model=get("GEMINI_MODEL", default=d.gemini_model),
        gemini_fast_model=get("GEMINI_FAST_MODEL", default=d.gemini_fast_model),
        ai_providers=tuple(dict.fromkeys(n for n in names if n in d.ai_providers)),
        allow_sensitive_fallback=get_bool("ALLOW_SENSITIVE_FALLBACK"),
        context_messages=get_int("CONTEXT_MESSAGES", d.context_messages, 0, 100),
        context_chars=get_int("CONTEXT_CHARS", d.context_chars, 0, 200000),
        speech_rate=get_int("SPEECH_RATE", d.speech_rate, -50, 100),
        speak_replies=get_bool("SPEAK_REPLIES", True),
        mic_idle_seconds=get_int("MIC_IDLE_SECONDS", d.mic_idle_seconds, 0, 86400),
        mic_energy_threshold=get_int("MIC_ENERGY_THRESHOLD", 0, 0, 10000),
        speak_document_text=get_bool("SPEAK_DOCUMENT_TEXT"),
        chunk_size=chunk_size,
        chunk_overlap=get_int("CHUNK_OVERLAP", min(d.chunk_overlap, chunk_size // 4), 0, chunk_size // 2),
        rag_top_k=get_int("RAG_TOP_K", d.rag_top_k, 1, 50),
        rag_chars=get_int("RAG_CHARS", d.rag_chars, 200, 200000),
        rag_task_chars=get_int("RAG_TASK_CHARS", d.rag_task_chars, 200, 200000),
        memory_enabled=get_bool("MEMORY_ENABLED", True),
        memory_items=get_int("MEMORY_ITEMS", d.memory_items, 0, 50),
        memory_chars=get_int("MEMORY_CHARS", d.memory_chars, 0, 20000),
        memory_retention_days=get_int("MEMORY_RETENTION_DAYS", 0, 0, 36500),
        history_retention_days=get_int("HISTORY_RETENTION_DAYS", 0, 0, 36500),
        apps=parse_apps(get("ALLOWED_APPS")),
        embeddings_enabled=get_bool("EMBEDDINGS", True),
        embedding_model=get("EMBEDDING_MODEL", default=d.embedding_model),
        contacts=parse_contacts(get("CONTACTS")),
        demo_mode=get_bool("DEMO_MODE"),
        ws_port=get_int("WS_PORT", d.ws_port, 1, 65535),
        log_level=get("LOG_LEVEL", default=d.log_level).upper(),
    )
    return settings if env_file else dataclasses.replace(settings, **_load_preferences())


_settings: Optional[Settings] = None
_lock = threading.Lock()


def get_settings() -> Settings:
    global _settings
    with _lock:
        if _settings is None:
            _settings = load_settings()
        return _settings


def configure(settings: Optional[Settings] = None, **overrides) -> Settings:
    """Replace the active settings, or override individual fields."""
    global _settings
    base = settings or get_settings()
    with _lock:
        _settings = dataclasses.replace(base, **overrides)
        return _settings
