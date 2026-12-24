"""Long-term memories the user explicitly asked to keep, in a local SQLite file.

Nothing is ever extracted from conversations automatically.
"""
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import List, Optional, Tuple

from Backend import ChatStore
from Backend.Config import get_settings
from Backend.Documents import Embeddings, Retrieval, Store
from Backend.Logger import get_logger
from Backend.Privacy import is_sensitive

log = get_logger("memory")
_lock = threading.RLock()

MAX_LENGTH = 300
MIN_SIMILARITY = 0.25


class MemoryRefused(RuntimeError):
    """The text may not be saved. Safe to show to the user."""


@dataclass(frozen=True)
class Memory:
    id: int
    text: str
    topic: str  # two memories with the same topic would contradict each other


@contextmanager
def _connect():
    with _lock:
        path = get_settings().data_dir / "memory.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=10)
        try:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "text TEXT NOT NULL, topic TEXT NOT NULL, updated REAL NOT NULL)")
            with db:
                yield db
        finally:
            db.close()


def topic_of(text: str) -> str:
    """What a statement is about, or "" if it cannot conflict with another one."""
    t = re.sub(r"[.!]+$", "", text.lower().replace("’", "'").strip()).replace("favourite", "favorite")

    def key(prefix, words):
        found = Retrieval.terms(words)
        return f"{prefix}:{' '.join(found)}" if found else ""
    if re.match(r"(?:my name is|call me|i am called|i'm called)\b", t):
        return "name"
    if match := re.match(r"my (.+?) (?:is|are|was)\b", t):
        return key("my", match.group(1))
    if match := re.match(r"i (?:live|work|study)\b", t):
        return match.group()
    if match := re.match(r"i (?:really |strongly )?(?:prefer|want)\b(.+)", t):
        found = Retrieval.terms(match.group(1))
        return f"prefer:{found[-1]}" if len(found) > 1 else "" # "short answers" vs "long answers"
    if match := re.match(r"i (?:really )?(?:(?:do not|don't|no longer) )?(?:like|love|enjoy|hate|dislike)\b(.+)", t):
        return key("like", match.group(1))
    if match := re.match(r"i(?:'m| am) (?:not |no longer )?(?:an? )?(.+)", t):
        return key("am", match.group(1))
    return ""


def _check(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip().strip('"')
    if ChatStore.is_private():
        raise MemoryRefused("This is a private chat, so I won't save anything.")
    if not get_settings().memory_enabled:
        raise MemoryRefused("Memory is turned off. Say \"turn memory on\" to use it.")
    if not Retrieval.terms(text):
        raise MemoryRefused("What should I remember?")
    if len(text) > MAX_LENGTH:
        raise MemoryRefused(f"That is too long. Please keep memories under {MAX_LENGTH} characters.")
    if is_sensitive(text):
        raise MemoryRefused("That looks sensitive (such as a password, number or contact detail), "
                            "so I won't save it.")
    if len(text.split()) >= 4 and Store.contains_text(text):
        raise MemoryRefused("That text comes from one of your documents, and I don't save document "
                            "content as a memory.")
    return text[0].upper() + text[1:]


def save(text: str) -> Tuple[Memory, str, str]:
    """Save a memory. Returns (memory, "saved"/"duplicate"/"updated", replaced text)."""
    text = _check(text)
    words, topic = set(Retrieval.terms(text)), topic_of(text)
    existing = everything()
    for old in existing:
        if old.text.lower().rstrip(".!") == text.lower().rstrip(".!"):
            return old, "duplicate", ""
    old = next((m for m in existing if topic and m.topic == topic), None)
    if old:
        return edit(old.id, text), "updated", old.text
    for other in existing:
        if not topic and not other.topic and set(Retrieval.terms(other.text)) == words \
                and _negated(other.text) == _negated(text):
            return other, "duplicate", ""
    with _connect() as db:
        cursor = db.execute("INSERT INTO memories (text, topic, updated) VALUES (?, ?, ?)",
                            (text, topic, time.time()))
        return Memory(cursor.lastrowid, text, topic), "saved", ""


def _negated(text: str) -> bool:
    return bool(re.search(r"\b(?:not|never|no)\b|n't\b", text.lower().replace("’", "'")))


def edit(memory_id: int, text: str) -> Memory:
    text = _check(text)
    topic = topic_of(text)
    with _connect() as db:
        if not db.execute("UPDATE memories SET text = ?, topic = ?, updated = ? WHERE id = ?",
                          (text, topic, time.time(), memory_id)).rowcount:
            raise MemoryRefused(f"There is no memory number {memory_id}.")
        if topic:  # an edit can make another memory contradictory
            db.execute("DELETE FROM memories WHERE topic = ? AND id != ?", (topic, memory_id))
    return Memory(memory_id, text, topic)


def everything() -> List[Memory]:
    if not (get_settings().data_dir / "memory.db").exists():
        return []
    with _connect() as db:
        return [Memory(*row) for row in db.execute("SELECT id, text, topic FROM memories ORDER BY id")]


def forget(memory_id: int) -> Optional[Memory]:
    memory = next((m for m in everything() if m.id == memory_id), None)
    if memory:
        with _connect() as db:
            db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
    return memory


def clear() -> None:
    with _connect() as db:
        db.execute("DELETE FROM memories")


def matching(query: str) -> List[Memory]:
    items = everything()
    scores = Retrieval.tfidf_scores(query, [m.text for m in items])
    return [m for m, (_, covered) in zip(items, scores) if covered >= 0.6]


_STYLE = re.compile(r"\b(?:call me|my name|repl(?:y|ies)|answers?|respon\w+|explanations?|language|tone"
                    r"|speak|units?|brief|concise|formal|informal)\b", re.IGNORECASE)


def relevant(query: str) -> List[str]:
    """Memories worth sending with a request, within the configured limits."""
    s = get_settings()
    if not s.memory_enabled or ChatStore.is_private():
        return []
    items = everything()
    if not items:
        return []
    texts = [m.text for m in items]
    scores = [cosine for cosine, _ in Retrieval.tfidf_scores(query, texts)]
    if Embeddings.is_loaded():  # never load or download the model just for this
        vectors = Embeddings.embed([query, *texts])
        if vectors is not None:
            scores = [max(a, float(b) if b >= MIN_SIMILARITY else 0)
                      for a, b in zip(scores, vectors[1:] @ vectors[0])]
    # How the user wants to be addressed or answered matters for every request.
    ranked = sorted(((2 if _STYLE.search(t) else score, t) for score, t in zip(scores, texts)),
                    key=lambda pair: -pair[0])
    chosen, used = [], 0
    for score, text in ranked:
        if score <= 0 or len(chosen) >= s.memory_items or used + len(text) > s.memory_chars:
            break
        chosen.append(text)
        used += len(text)
    return chosen


def apply_retention() -> None:
    days = get_settings().memory_retention_days
    if days and everything():
        with _connect() as db:
            db.execute("DELETE FROM memories WHERE updated < ?", (time.time() - days * 86400,))


# Natural commands
@dataclass(frozen=True)
class Action:
    kind: str  # remember, forget, forget_all, list, edit, switch, private, search
    value: str = ""
    number: int = 0


_COMMANDS = (
    ("private", r"(?:start|begin|open|turn on|enable) (?:a |the )?(?P<on>private|temporary) (?:chat|mode)"),
    ("private", r"(?:end|stop|leave|exit|close|turn off|disable) (?:the )?(?:private|temporary) (?:chat|mode)"),
    ("switch", r"(?:turn (?P<on>on) (?:the )?memory|turn (?:the )?memory (?P<on2>on)|(?P<on3>enable) memory)"),
    ("switch", r"(?:turn off (?:the )?memory|turn (?:the )?memory off|disable memory)"),
    ("list", r"(?:what do you (?:remember|know) about me|what do you remember"
             r"|(?:show|list|view)(?: me)?(?: all)? (?:my|your|saved|the) (?:saved )?memor(?:y|ies))"),
    ("forget_all", r"(?:forget|clear|delete|erase) (?:everything(?: (?:you know )?about me)?|all(?: my| your"
                   r"| saved| the)* memor(?:y|ies)|(?:my|your) memor(?:y|ies))"),
    ("forget", r"(?:forget|delete|remove) (?:memory )?(?:number |#)?(?P<number>\d+)"),
    ("forget", r"forget (?:that |about )?(?!it$|that$|this$)(?P<value>.+)"),
    ("edit", r"(?:change|edit|update) memory (?:number |#)?(?P<number>\d+) to:? (?P<value>.+)"),
    ("remember", r"remember (?!when\b|how\b|the time\b|me\b)(?:that )?(?P<value>.+)"),
    ("search", r"(?:search|look through|look in|find in) (?:my |our |the )?(?:past |old |previous )?"
               r"(?:chats?|conversations?|messages|chat history|conversation history|history)"
               r"(?: history)? (?:for|about) (?P<value>.+)"),
    ("search", r"(?:what|when) did (?:we|i|you) (?:last )?(?:say|talk|discuss|ask|speak|chat)(?: about)? (?P<value>.+)"),
)


def parse(query: str) -> Optional[Action]:
    text = re.sub(r"^\W*(?:please |can you |could you )*|\s*[.?!]*\s*$", "", query.strip(), flags=re.IGNORECASE)
    for kind, pattern in _COMMANDS:
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match:
            groups = match.groupdict()
            on = any(groups.get(k) for k in ("on", "on2", "on3"))
            return Action(kind, groups.get("value") or ("on" if on else ""), int(groups.get("number") or 0))
    return None
