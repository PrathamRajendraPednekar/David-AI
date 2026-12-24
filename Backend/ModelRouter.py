"""Chooses a provider and model for each task, with bounded retries and fallback.

The router only generates text. It never performs actions, so a retry or fallback
cannot repeat one.
"""
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from Backend import Metrics
from Backend.Config import get_settings
from Backend.Logger import get_logger
from Backend.Privacy import is_sensitive
from Backend.Providers import (
    PROVIDERS, Messages, Provider, ProviderError, Usage, classify_error, get_client,
)

log = get_logger("router")

FAST_TASKS = {"chat"}  # "question" and "document" use the stronger model
MAX_ATTEMPTS = 2       # per provider
MAX_RETRY_WAIT = 5     # longer rate limits go to the next provider
RETRY_DELAY = 1
TOTAL_TIMEOUT = 90
DEFAULT_COOLDOWN = 30
CONFIG_COOLDOWN = 300  # rejected key or unknown model


class AIUnavailable(RuntimeError):
    """No provider could answer. The message is safe to show to the user."""


class PermissionNeeded(AIUnavailable):
    """Sensitive content was not sent to an alternative provider."""


class Cancelled(Exception):
    def __init__(self, partial: str = ""):
        super().__init__("Stopped by the user")
        self.partial = partial


@dataclass(frozen=True)
class Reply:
    text: str
    call: Optional[Metrics.Call] = None


_cooldowns = {}  # (provider, model) -> time.monotonic() when usable again
_lock = threading.Lock()


def reset() -> None:
    with _lock:
        _cooldowns.clear()


def _cooldown_left(provider: str, model: str) -> float:
    with _lock:
        return max(0.0, _cooldowns.get((provider, model), 0) - time.monotonic())


def _set_cooldown(provider: str, model: str, seconds: float) -> None:
    with _lock:
        _cooldowns[(provider, model)] = time.monotonic() + seconds


def iterate(produce: Callable, cancel: threading.Event, timeout: float):
    """Yield from produce() on a helper thread, so a blocked network read can be abandoned.

    Raises Cancelled at once when cancel is set, or TimeoutError after `timeout` seconds.
    """
    items, abandoned = queue.Queue(), threading.Event()

    def run():
        try:
            for item in produce():
                if abandoned.is_set():
                    return
                items.put(("item", item))
            items.put(("done", None))
        except Exception as e:
            items.put(("error", e))

    threading.Thread(target=run, name="provider-call", daemon=True).start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            if cancel.is_set():
                raise Cancelled()
            if time.monotonic() > deadline:
                raise TimeoutError
            try:
                kind, value = items.get(timeout=0.05)
            except queue.Empty:
                continue
            if kind == "item":
                yield value
            elif kind == "error":
                raise value
            else:
                return
    finally:
        abandoned.set()


def paused_for(provider: Provider, model: str) -> float:
    """Seconds until a model that was rate limited or rejected is tried again."""
    return _cooldown_left(provider.name, model)


def candidates(task: str, input_chars: int) -> List[Provider]:
    """Allowed and configured providers, best match for this task first."""
    s = get_settings()
    available = [PROVIDERS[n] for n in s.ai_providers if PROVIDERS[n].get_key(s)]
    # Stable sort: the user's order holds unless the request is too large for a provider.
    return sorted(available, key=lambda p: input_chars / 4 > p.max_input_tokens)


def _attempt(provider, model, task, system, messages, cancel, on_text, timeout,
             fallback=False) -> Reply:
    """Make one call and record its metrics, whatever the outcome."""
    start, first, text, usage, outcome = time.monotonic(), None, "", Usage(None, None), "ok"

    def produce():
        client = get_client(provider, provider.get_key(get_settings()))
        return provider.stream(client, model, system, messages)

    def call():
        return Metrics.Call(provider.label, model, task, outcome, time.monotonic() - start,
                            first, usage.prompt_tokens, usage.completion_tokens, fallback)
    try:
        for item in iterate(produce, cancel, timeout):
            if isinstance(item, Usage):
                usage = item
                continue
            if first is None:
                first = time.monotonic() - start
            text += item
            if on_text and text.strip():
                on_text(text)
        if not text.strip():
            raise ProviderError("empty")
        return Reply(text.strip(), call())
    except Cancelled:
        outcome = "stopped"
        raise Cancelled(text.strip()) from None
    except Exception as e:
        error = classify_error(e)
        outcome = error.kind
        if error.kind == "unexpected":
            log.error("Unexpected %s error: %s", provider.label, type(e).__name__)
        raise error from None
    finally:
        Metrics.record(call())


def generate(task: str, system: str, messages: Messages, *,
             cancel: Optional[threading.Event] = None,
             on_text: Optional[Callable[[str], None]] = None,
             allow_alternative: bool = False, sensitive: Optional[bool] = None,
             only: Optional[str] = None) -> Reply:
    """Answer with the best available provider.

    on_text receives the whole answer so far, so text from a failed attempt is
    replaced rather than repeated. `only` names the single provider the user
    approved for this content; no other provider is contacted.
    """
    s = get_settings()
    if s.demo_mode:
        raise AIUnavailable("AI providers are not used in demo mode.")
    cancel = cancel or threading.Event()
    contents = [m["content"] for m in messages]
    ranked = candidates(task, sum(map(len, contents)))
    options = [p for p in ranked if only in (None, p.name)]
    if not options:
        raise AIUnavailable("No AI provider is configured. Add GROQ_API_KEY or GEMINI_API_KEY "
                            "to your .env file, or start with --demo.")

    withheld = None
    if sensitive is None:
        sensitive = is_sensitive(*contents)
    if sensitive and not (only or allow_alternative or s.allow_sensitive_fallback):
        preferred = min(options, key=lambda p: s.ai_providers.index(p.name))
        withheld = next((p for p in options if p is not preferred), None)
        options = [preferred]

    deadline, waits, kinds = time.monotonic() + TOTAL_TIMEOUT, [], set()
    for provider in options:
        model = provider.get_model(s, task in FAST_TASKS)
        left = _cooldown_left(provider.name, model)
        if left:
            waits.append(left)
            continue
        for attempt in range(1, MAX_ATTEMPTS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                return _attempt(provider, model, task, system, messages, cancel, on_text, remaining,
                                fallback=provider is not ranked[0])
            except ProviderError as e:
                kinds.add(e.kind)
                log.warning("%s (%s) failed, attempt %d: %s", provider.label, model, attempt, e)
                delay = RETRY_DELAY
                if e.kind == "rate_limit":
                    delay = DEFAULT_COOLDOWN if e.retry_after is None else e.retry_after
                    if delay > MAX_RETRY_WAIT or attempt == MAX_ATTEMPTS:
                        _set_cooldown(provider.name, model, delay)
                        waits.append(delay)
                        break
                elif e.kind in ("auth", "model"):
                    _set_cooldown(provider.name, model, CONFIG_COOLDOWN)
                    break
                elif e.kind != "transient":
                    break
                if attempt < MAX_ATTEMPTS and cancel.wait(delay):
                    raise Cancelled() from None

    if withheld:
        raise PermissionNeeded(
            f"{options[0].label} couldn't answer. Your conversation may contain sensitive details, "
            f"so I did not send it to {withheld.label}. Reply \"allow\" to send it this once.")
    if "auth" in kinds:
        raise AIUnavailable("The AI provider rejected the API key. Please check your .env file.")
    if "model" in kinds:
        raise AIUnavailable("The configured AI model is not available. "
                            "Please check the model names in your .env file.")
    if waits:
        raise AIUnavailable(f"The AI service is limiting or refusing requests. "
                            f"Please try again in about {max(1, round(min(waits)))} seconds.")
    raise AIUnavailable("I couldn't reach the AI service right now. Please try again shortly.")
