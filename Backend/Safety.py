"""Last line of defence for actions that reach outside the application.

Automation functions refuse to run unless the task engine holds a ticket for exactly
this action with exactly these details. A ticket is issued only after the user
approved them, works once, and is only valid on the thread that received it.
"""
import threading
from contextlib import contextmanager

from Backend.Config import get_settings
from Backend.Logger import get_logger

log = get_logger("safety")
_local = threading.local()


class ActionBlocked(RuntimeError):
    pass


@contextmanager
def approved(action: str, details: dict):
    _local.ticket = (action, dict(details))
    try:
        yield
    finally:
        _local.ticket = None


def require_permission(action: str, **details) -> None:
    ticket, _local.ticket = getattr(_local, "ticket", None), None
    missing = object()
    if (get_settings().demo_mode or not ticket or ticket[0] != action
            or any(ticket[1].get(k, missing) != v for k, v in details.items())):
        log.warning("Blocked an action without matching approval: %s", action)
        raise ActionBlocked(f"{action} was not approved")
