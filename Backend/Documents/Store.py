"""Persistent local index in SQLite: documents, passages and their vectors."""
import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from Backend.Config import get_settings
from Backend.Documents import Embeddings
from Backend.Documents.Extract import Segment, extract, read_file
from Backend.Logger import get_logger

log = get_logger("documents")
_lock = threading.RLock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, path TEXT, name TEXT, chunking TEXT, added REAL, metadata TEXT);
CREATE TABLE IF NOT EXISTS passages (
    doc_id TEXT, position INTEGER, location TEXT, text TEXT, model TEXT, vector BLOB,
    PRIMARY KEY (doc_id, position));
"""


@dataclass(frozen=True)
class DocumentInfo:
    id: str
    name: str
    passages: int
    metadata: Dict[str, str]


@dataclass(frozen=True)
class Passage:
    doc_id: str
    name: str
    position: int
    location: str
    text: str


@dataclass(frozen=True)
class AddResult:
    id: str
    name: str
    status: str  # "indexed", "updated" or "unchanged"
    passages: int
    warnings: Tuple[str, ...] = ()


def _path() -> Path:
    return get_settings().data_dir / "documents.db"


@contextmanager
def _connect():
    with _lock:
        _path().parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(_path(), timeout=10)
        try:
            db.execute("PRAGMA secure_delete = ON")  # removed text is overwritten on disk
            db.executescript(_SCHEMA)
            with db:
                yield db
        finally:
            db.close()


def split(segments: Sequence[Segment], size: int, overlap: int) -> List[Segment]:
    """Split into overlapping passages. A passage never crosses a page or slide."""
    result = []
    for segment in segments:
        text, start = segment.text, 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):  # prefer paragraph, line, sentence, then word boundaries
                for mark in ("\n\n", "\n", ". ", " "):
                    cut = text.rfind(mark, start + size // 2, end)
                    if cut != -1:
                        end = cut + len(mark)
                        break
            piece = text[start:end].strip()
            if piece:
                result.append(Segment(piece, segment.location))
            if end >= len(text):
                break
            start = max(start + 1, end - overlap)
            space = text.find(" ", start, end)  # do not begin in the middle of a word
            if space != -1:
                start = space + 1
    return result


def add(path, progress: Optional[Callable[[str], None]] = None, cancel=None) -> AddResult:
    """Index a file. Unchanged files are recognised by content hash and skipped."""
    path, s = Path(path).resolve(), get_settings()
    report = progress or (lambda _: None)
    data = read_file(path)
    doc_id, chunking = hashlib.sha256(data).hexdigest(), f"{s.chunk_size}/{s.chunk_overlap}"
    with _connect() as db:
        known = db.execute("SELECT name, chunking FROM documents WHERE id = ?", (doc_id,)).fetchone()
        older = [r[0] for r in db.execute("SELECT id FROM documents WHERE path = ? AND id != ?",
                                          (str(path), doc_id))]
        if known and known[1] == chunking:
            count = db.execute("SELECT COUNT(*) FROM passages WHERE doc_id = ?", (doc_id,)).fetchone()[0]
            for old in older:
                _delete(db, old)
            return AddResult(doc_id, known[0], "unchanged", count)

    extracted = extract(path.name, data, report)
    pieces = split(extracted.segments, s.chunk_size, s.chunk_overlap)
    report("preparing search")
    vectors = Embeddings.embed([p.text for p in pieces], cancel)
    report("saving")
    with _connect() as db:
        for old in [*older, doc_id]:
            _delete(db, old)
        db.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?)", (
            doc_id, str(path), path.name, chunking, time.time(), json.dumps(extracted.metadata)))
        db.executemany("INSERT INTO passages VALUES (?, ?, ?, ?, ?, ?)", [
            (doc_id, i, p.location, p.text,
             Embeddings.model_name() if vectors is not None else None,
             vectors[i].tobytes() if vectors is not None else None)
            for i, p in enumerate(pieces)])
    log.info("Indexed a document (%d passages, vectors=%s)", len(pieces), vectors is not None)
    return AddResult(doc_id, path.name, "updated" if known or older else "indexed", len(pieces),
                     tuple(extracted.warnings))


def _delete(db, doc_id: str) -> None:
    db.execute("DELETE FROM passages WHERE doc_id = ?", (doc_id,))
    db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


def documents() -> List[DocumentInfo]:
    if not _path().exists():
        return []
    with _connect() as db:
        rows = db.execute("""SELECT d.id, d.name, d.metadata, COUNT(p.doc_id) FROM documents d
                             LEFT JOIN passages p ON p.doc_id = d.id
                             GROUP BY d.id ORDER BY d.added""").fetchall()
    return [DocumentInfo(i, name, count, json.loads(meta)) for i, name, meta, count in rows]


def remove(doc_ids: Sequence[str]) -> None:
    if _path().exists():
        with _connect() as db:
            for doc_id in doc_ids:
                _delete(db, doc_id)


def delete_index() -> None:
    """Delete every indexed document. The original files are not touched."""
    with _lock:
        _path().unlink(missing_ok=True)


def passages(doc_ids: Sequence[str]) -> List[Passage]:
    """Passages of the given documents only, in reading order."""
    if not doc_ids or not _path().exists():
        return []
    marks = ",".join("?" * len(doc_ids))
    with _connect() as db:
        rows = db.execute(f"""SELECT p.doc_id, d.name, p.position, p.location, p.text
                              FROM passages p JOIN documents d ON d.id = p.doc_id
                              WHERE p.doc_id IN ({marks}) ORDER BY d.added, p.position""",
                          list(doc_ids)).fetchall()
    return [Passage(*row) for row in rows]


def vectors(items: Sequence[Passage], cancel=None):
    """Vectors for the passages, computing any that are missing. None if unavailable."""
    if not items or not Embeddings.available():
        return None
    import numpy as np
    model, found = Embeddings.model_name(), {}
    with _connect() as db:
        for doc_id in {p.doc_id for p in items}:
            for position, blob in db.execute(
                    "SELECT position, vector FROM passages WHERE doc_id = ? AND model = ?",
                    (doc_id, model)):
                found[doc_id, position] = np.frombuffer(blob, dtype=np.float32)
    missing = [p for p in items if (p.doc_id, p.position) not in found]
    if missing:  # indexed while embeddings were unavailable, or with another model
        computed = Embeddings.embed([p.text for p in missing], cancel)
        if computed is None:
            return None
        with _connect() as db:
            db.executemany("UPDATE passages SET model = ?, vector = ? WHERE doc_id = ? AND position = ?",
                           [(model, v.tobytes(), p.doc_id, p.position)
                            for p, v in zip(missing, computed)])
        found.update({(p.doc_id, p.position): v for p, v in zip(missing, computed)})
    return np.array([found[p.doc_id, p.position] for p in items])


def contains_text(text: str) -> bool:
    """True if the text appears word for word in an indexed document."""
    wanted = " ".join(text.lower().split()).rstrip(".!?")
    return any(wanted in " ".join(p.text.lower().split())
               for p in passages([d.id for d in documents()]))
