"""Chat history and archived conversations, stored as JSON under Data/."""
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from Backend.Config import get_settings
from Backend.Logger import get_logger

log = get_logger("chatstore")
_lock = threading.RLock()
_active_id: Optional[str] = None
_private: Optional[List[dict]] = None  # messages of a private chat; never written to disk
_unsaved = {}  # ref -> message parts that stay in memory only

NOT_SAVED = "[Not saved: this message contained document text or action details]"


def _chatlog() -> Path:
    return get_settings().data_dir / "ChatLog.json"


def _conversations_dir() -> Path:
    return get_settings().data_dir / "conversations"


def _archive_path(convo_id) -> Path:
    # IDs arrive over the WebSocket; reject anything that could escape the folder.
    if not isinstance(convo_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", convo_id):
        raise ValueError("Invalid conversation id")
    return _conversations_dir() / f"{convo_id}.json"


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def is_private() -> bool:
    return _private is not None


def set_private(active: bool) -> None:
    """Start an empty chat that is kept in memory, or discard it and return to the saved one."""
    global _private
    with _lock:
        if active != is_private():
            _private = [] if active else None


def _save(path: Path, data, messages: List[dict]) -> None:
    """Write messages without the parts that must not reach the disk."""
    safe = [{**{k: v for k, v in m.items() if k != "context_text"}, "content": NOT_SAVED}
            if m.get("ref") else m for m in messages]
    _write_json(path, safe if data is None else {**data, "messages": safe})


def _restore(messages: List[dict]) -> List[dict]:
    return [{**m, **_unsaved.get(m.get("ref"), {})} for m in messages]


def get_messages() -> List[dict]:
    with _lock:
        if _private is not None:
            return list(_private)
        path = _chatlog()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return _restore(data)
        except FileNotFoundError:
            return []
        except ValueError:
            pass
        backup = path.with_name(f"ChatLog.corrupt-{int(time.time())}.json")
        log.error("Chat log is unreadable; moved to %s", backup.name)
        os.replace(path, backup)
        return []


def _set_messages(messages: List[dict]) -> None:
    global _private
    if _private is not None:
        _private = messages
    else:
        _save(_chatlog(), None, messages)


def append(role: str, content: str, unsaved: bool = False, **meta) -> None:
    """Save a message. Metadata: kind, context (False = never sent to an AI provider),
    context_text (sent instead of content). `unsaved` keeps the text out of the log file."""
    try:
        with _lock:
            messages = get_messages()
            message = {"role": role, "content": content, **meta}
            if unsaved:
                message["ref"] = uuid.uuid4().hex
                _unsaved[message["ref"]] = {k: message[k] for k in ("content", "context_text")
                                            if k in message}
            _set_messages([*messages, message])
    except OSError:
        log.exception("Could not save chat message")


def replace_answer(old: dict, content: str, **meta) -> bool:
    """Replace the last message, but only if it is still the given answer."""
    with _lock:
        messages = get_messages()
        if not messages or messages[-1] != old:
            return False
        messages[-1] = {**old, "content": content, **meta}
        if old.get("ref"):
            _unsaved[old["ref"]] = {k: messages[-1][k] for k in ("content", "context_text")
                                    if k in messages[-1]}
        _set_messages(messages)
        return True


def clear() -> None:
    global _active_id
    with _lock:
        _set_messages([])
        if not is_private():
            _active_id = None


def list_conversations() -> List[dict]:
    result = []
    with _lock:
        for path in _conversations_dir().glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                result.append({
                    "id": data["id"],
                    "title": data.get("title", "Untitled Conversation"),
                    "date": data.get("date", ""),
                    "messageCount": len(data.get("messages", [])),
                })
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                log.warning("Skipping unreadable conversation %s", path.name)
    return sorted(result, key=lambda c: str(c["id"]), reverse=True)


def active_id() -> Optional[str]:
    return None if is_private() else _active_id


def _title_for(messages) -> str:
    for msg in messages:
        words = msg.get("content", "").split() if msg.get("role") == "user" else []
        if words:
            return " ".join(words[:5]) + ("..." if len(words) > 5 else "")
    return "New Conversation"


def archive_current() -> None:
    global _active_id
    with _lock:
        messages = get_messages()
        if not messages or is_private():
            return
        old = {}
        if _active_id:
            try:
                old = json.loads(_archive_path(_active_id).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                old = {}
        else:
            stamp = int(time.time())
            while _archive_path(str(stamp)).exists():
                stamp += 1
            _active_id = str(stamp)
        _save(_archive_path(_active_id), {
            "id": _active_id,
            "title": old.get("title") or _title_for(messages),  # keep renamed titles
            "date": old.get("date") or datetime.now(timezone.utc).isoformat(),
        }, messages)


def load(convo_id) -> Optional[List[dict]]:
    global _active_id
    with _lock:
        path = _archive_path(convo_id)
        if not path.exists() or is_private():
            return None
        messages = json.loads(path.read_text(encoding="utf-8")).get("messages", [])
        _set_messages(messages)
        _active_id = convo_id
        return _restore(messages)


def rename(convo_id, title: str) -> bool:
    with _lock:
        path = _archive_path(convo_id)
        if not path.exists():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        data["title"] = title
        _write_json(path, data)
        return True


def delete(convo_id) -> bool:
    """Delete an archive. Returns True if it was the active conversation."""
    with _lock:
        _archive_path(convo_id).unlink(missing_ok=True)
        if _active_id == convo_id:
            clear()
            return True
        return False


def search(query: str, count: int = 5) -> List[dict]:
    """Find saved messages locally. Returns role, text, title and date, best match first."""
    from Backend.Documents.Retrieval import MIN_COVERAGE, tfidf_scores
    found = {}
    with _lock:
        sources = [("Current chat", "", get_messages(), "")]
        for path in _conversations_dir().glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                sources.append((data.get("title", ""), data.get("date", "")[:10],
                                data["messages"], path.stem))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                log.warning("Skipping unreadable conversation %s", path.name)
    for title, date, messages, convo_id in sources:
        for m in messages:
            text = m.get("content", "")
            # The archive of the current chat repeats its messages, hence the dict.
            if text and text != NOT_SAVED and m.get("kind") not in ("search", "permission"):
                found.setdefault((m.get("role"), text), {"role": m.get("role"), "text": text,
                                                         "title": title, "date": date,
                                                         "id": convo_id})
    items = list(found.values())
    scores = tfidf_scores(query, [i["text"] for i in items])
    order = sorted(range(len(items)), key=lambda i: -scores[i][0])
    return [items[i] for i in order if scores[i][1] >= MIN_COVERAGE][:count]


def apply_retention() -> None:
    """Delete archived conversations older than the configured number of days."""
    days = get_settings().history_retention_days
    if not days:
        return
    with _lock:
        for path in _conversations_dir().glob("*.json"):
            if path.stem != _active_id and time.time() - path.stat().st_mtime > days * 86400:
                path.unlink(missing_ok=True)
                log.info("Deleted an archived conversation after %d days", days)
