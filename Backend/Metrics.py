"""Latency, failures and token usage per provider call. Never stores message content."""
import json
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Optional

from Backend import ChatStore
from Backend.Config import get_settings
from Backend.Logger import get_logger

log = get_logger("metrics")
_MAX_FILE_BYTES = 1_000_000


@dataclass(frozen=True)
class Call:
    provider: str
    model: str
    task: str
    outcome: str  # "ok", "stopped" or an error kind
    seconds: float
    first_token_seconds: Optional[float] = None
    prompt_tokens: Optional[int] = None  # None = the provider did not report it
    completion_tokens: Optional[int] = None
    fallback: bool = False  # the preferred provider for this request was not the one called


_calls = deque(maxlen=500)
_lock = threading.Lock()


def record(call: Call) -> None:
    with _lock:
        _calls.append(call)
        if ChatStore.is_private():
            return
        try:
            path = get_settings().data_dir / "metrics.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > _MAX_FILE_BYTES:
                os.replace(path, path.with_suffix(".old.jsonl"))
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"time": int(time.time()), **asdict(call)}) + "\n")
        except OSError as e:
            log.warning("Could not save metrics: %s", e)


def calls() -> list:
    """Calls made since the app started, oldest first."""
    with _lock:
        return list(_calls)


def saved(limit: int = 500) -> list:
    """The newest calls kept on disk, oldest first."""
    try:
        with (get_settings().data_dir / "metrics.jsonl").open(encoding="utf-8") as f:
            lines = deque(f, maxlen=limit)
    except OSError:
        return []
    result = []
    for line in lines:
        try:
            data = json.loads(line)
            data.pop("time", None)
            result.append(Call(**data))
        except (ValueError, TypeError, AttributeError):
            continue
    return result


def reset() -> None:
    with _lock:
        _calls.clear()


def describe(call: Call) -> str:
    first = "n/a" if call.first_token_seconds is None else f"{call.first_token_seconds:.1f}s"
    tokens = "tokens not reported"
    if call.prompt_tokens is not None and call.completion_tokens is not None:
        tokens = f"{call.prompt_tokens} in / {call.completion_tokens} out tokens"
    return f"{call.provider} · {call.model} · {call.seconds:.1f}s (first text {first}) · {tokens}"


def session_summary() -> str:
    with _lock:
        calls = list(_calls)
    if not calls:
        return "No provider calls yet, so there are no metrics."
    lines = []
    for name in sorted({c.provider for c in calls}):
        mine = [c for c in calls if c.provider == name]
        ok = [c for c in mine if c.outcome == "ok"]
        failed = [c for c in mine if c.outcome not in ("ok", "stopped")]
        latency = f"{sum(c.seconds for c in ok) / len(ok):.1f}s average" if ok else "latency n/a"
        counted = [c for c in mine if c.prompt_tokens is not None and c.completion_tokens is not None]
        tokens = "tokens not reported"
        if counted:
            total = sum(c.prompt_tokens + c.completion_tokens for c in counted)
            tokens = f"{total} tokens (reported for {len(counted)} of {len(mine)} calls)"
        lines.append(f"{name}: {len(mine)} calls, {len(failed)} failed, {latency}, {tokens}")
    return "\n".join(lines)
