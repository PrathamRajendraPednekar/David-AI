"""Local task history. Stores titles and outcomes, never message or document text."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import List, Optional

from Backend import ChatStore
from Backend.Config import get_settings

_lock = threading.RLock()
_private_actions = {}  # digest -> time, for actions taken in a private chat


@contextmanager
def _connect():
    with _lock:
        path = get_settings().data_dir / "tasks.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=10)
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT,
                    simulated INTEGER, updated REAL, steps TEXT);
                CREATE TABLE IF NOT EXISTS actions (digest TEXT PRIMARY KEY, done REAL);""")
            with db:
                yield db
        finally:
            db.close()


def save(task) -> None:
    if ChatStore.is_private():
        return
    steps = [{"tool": s.tool, "status": s.status} for s in task.steps]
    with _connect() as db:
        db.execute("INSERT OR REPLACE INTO tasks VALUES (?, ?, ?, ?, ?, ?)",
                   (task.id, task.title, task.status, task.simulated, time.time(), json.dumps(steps)))


def recent(count: int = 50) -> List[dict]:
    if not (get_settings().data_dir / "tasks.db").exists():
        return []
    with _connect() as db:
        rows = db.execute("SELECT title, status, simulated, updated, steps FROM tasks "
                          "ORDER BY updated DESC LIMIT ?", (count,)).fetchall()
    return [{"title": t, "status": s, "simulated": bool(d), "updated": u, "steps": json.loads(j)}
            for t, s, d, u, j in rows]


def clear() -> None:
    with _connect() as db:
        db.execute("DELETE FROM tasks")


def record_action(digest: str) -> None:
    if ChatStore.is_private():
        _private_actions[digest] = time.time()
        return
    with _connect() as db:
        db.execute("INSERT OR REPLACE INTO actions VALUES (?, ?)", (digest, time.time()))


def last_done(digest: str) -> Optional[float]:
    with _connect() as db:
        row = db.execute("SELECT done FROM actions WHERE digest = ?", (digest,)).fetchone()
    return max(filter(None, (row and row[0], _private_actions.get(digest))), default=None)


def recover() -> None:
    """Close tasks that were open when the app ended. They are never resumed."""
    if not (get_settings().data_dir / "tasks.db").exists():
        return
    days = get_settings().history_retention_days
    with _connect() as db:
        db.execute("UPDATE tasks SET status = 'interrupted' WHERE status IN ('running', 'waiting')")
        if days:
            db.execute("DELETE FROM tasks WHERE updated < ?", (time.time() - days * 86400,))
        db.execute("DELETE FROM actions WHERE done < ?", (time.time() - 30 * 86400,))
