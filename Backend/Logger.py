"""Logging setup: console plus a rotating file, with secrets redacted."""
import logging
from logging.handlers import RotatingFileHandler

from Backend.Config import get_settings

_ROOT = "david"


class RedactingFormatter(logging.Formatter):
    """Redacts the final text, so tracebacks are covered as well."""

    def format(self, record):
        text = super().format(record)
        settings = get_settings()
        for secret in [*settings.secrets, *settings.contacts.values()]:
            text = text.replace(secret, "[REDACTED]")
        return text


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"{_ROOT}.{name}")


def setup_logging() -> None:
    settings = get_settings()
    root = logging.getLogger(_ROOT)
    if root.handlers:
        return
    level = getattr(logging, settings.log_level, None)
    root.setLevel(level if isinstance(level, int) else logging.INFO)
    root.propagate = False
    formatter = RedactingFormatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s")

    handlers = [logging.StreamHandler()]
    try:
        log_dir = settings.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(
            log_dir / "david.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    except OSError as e:
        print(f"File logging unavailable: {e}")
    for handler in handlers:
        handler.setFormatter(formatter)
        root.addHandler(handler)
