"""Sentence-transformer embeddings computed on this computer.

The model is downloaded once from Hugging Face. Document text is never uploaded.
"""
import os
import threading
import time
from typing import List, Optional

from Backend.Config import get_settings
from Backend.Logger import get_logger

log = get_logger("embeddings")

LOAD_TIMEOUT = 300  # the first use downloads the model
RETRY_AFTER = 600   # seconds before trying again after a failure

_lock = threading.Lock()
_model = None
_loaded_name = ""
_failed_at = float("-inf")


def model_name() -> str:
    return get_settings().embedding_model


def is_loaded() -> bool:
    return _model is not None and _loaded_name == model_name()


def available() -> bool:
    """True if embeddings may be used. Demo mode makes no downloads, so it uses TF-IDF."""
    s = get_settings()
    return s.embeddings_enabled and not s.demo_mode and time.monotonic() - _failed_at > RETRY_AFTER


def _load():
    global _model, _loaded_name
    with _lock:
        if not is_loaded():
            os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            from fastembed import TextEmbedding
            cache = get_settings().base_data_dir / "models"
            cache.mkdir(parents=True, exist_ok=True)
            _model, _loaded_name = TextEmbedding(model_name(), cache_dir=str(cache)), model_name()
        return _model


def embed(texts: List[str], cancel: Optional[threading.Event] = None):
    """Return one normalised vector per text, or None if embeddings are unavailable."""
    global _failed_at
    if not texts or not available():
        return None
    from Backend.ModelRouter import Cancelled, iterate
    try:
        import numpy as np

        def produce():
            yield from _load().embed(texts, batch_size=32)
        vectors = np.array(list(iterate(produce, cancel or threading.Event(), LOAD_TIMEOUT)),
                           dtype=np.float32)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
    except Cancelled:
        raise
    except Exception as e:
        log.warning("Embeddings unavailable, using TF-IDF: %s", type(e).__name__)
        _failed_at = time.monotonic()
        return None
