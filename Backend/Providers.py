"""Adapters for the AI providers. Each streams text chunks followed by a Usage record."""
import re
import threading
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, List, Optional, Union

from Backend.Config import Settings

REQUEST_TIMEOUT = 30  # seconds without any data

Messages = List[Dict[str, str]]


@dataclass(frozen=True)
class Usage:
    prompt_tokens: Optional[int]
    completion_tokens: Optional[int]


class ProviderError(RuntimeError):
    """kind: rate_limit, auth, model, request, transient or unexpected."""

    def __init__(self, kind: str, status: Optional[int] = None,
                 retry_after: Optional[float] = None):
        super().__init__(f"{kind} (HTTP {status})" if status else kind)
        self.kind, self.status, self.retry_after = kind, status, retry_after


def classify_error(error: Exception) -> ProviderError:
    """Map SDK and network exceptions to a kind the router can act on."""
    if isinstance(error, ProviderError):
        return error
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    status = status if isinstance(status, int) else None
    if status == 429:
        headers = getattr(getattr(error, "response", None), "headers", None) or {}
        value = headers.get("retry-after")
        if value is None:  # Gemini puts the delay in the error body
            match = re.search(r"retryDelay\W+(\d+(?:\.\d+)?)s", str(error))
            value = match.group(1) if match else None
        try:
            return ProviderError("rate_limit", status, float(value))
        except (TypeError, ValueError):
            return ProviderError("rate_limit", status)
    if status in (401, 403) or (status == 400 and "api key" in str(error).lower()):
        return ProviderError("auth", status)
    if status == 404:
        return ProviderError("model", status)
    if status == 408 or (status and status >= 500):
        return ProviderError("transient", status)
    if status:
        return ProviderError("request", status)
    if isinstance(error, OSError) or re.search(
            r"timeout|connect|network|protocol|readerror|writeerror", type(error).__name__, re.I):
        return ProviderError("transient")
    return ProviderError("unexpected")


# Retries are disabled in both SDKs because the router owns the retry policy.
def _new_groq(key):
    import groq
    return groq.Groq(api_key=key, timeout=REQUEST_TIMEOUT, max_retries=0)


def _new_gemini(key):
    from google import genai
    return genai.Client(api_key=key, http_options={
        "timeout": REQUEST_TIMEOUT * 1000, "retry_options": {"attempts": 1}})


def _stream_groq(client, model: str, system: str, messages: Messages) -> Iterator:
    options = {}
    if "gpt-oss" in model:  # reasoning controls are only valid for reasoning models
        options = {"reasoning_effort": "low", "include_reasoning": False}
    with client.chat.completions.create(
            model=model, stream=True,
            messages=[{"role": "system", "content": system}, *messages], **options) as stream:
        for chunk in stream:
            extra = getattr(chunk, "x_groq", None)
            if getattr(extra, "error", None):
                raise ProviderError("transient")
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
            usage = getattr(chunk, "usage", None) or getattr(extra, "usage", None)
            if usage:
                yield Usage(usage.prompt_tokens, usage.completion_tokens)


def _stream_gemini(client, model: str, system: str, messages: Messages) -> Iterator:
    contents = [{"role": "model" if m["role"] == "assistant" else "user",
                 "parts": [{"text": m["content"]}]} for m in messages]
    usage = None
    for chunk in client.models.generate_content_stream(
            model=model, contents=contents, config={"system_instruction": system}):
        if chunk.text:
            yield chunk.text
        usage = chunk.usage_metadata or usage
    if usage:
        out = usage.candidates_token_count
        yield Usage(usage.prompt_token_count,
                    None if out is None else out + (usage.thoughts_token_count or 0))


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    max_input_tokens: int  # larger requests prefer another provider
    get_key: Callable[[Settings], str]
    get_model: Callable[[Settings, bool], str]  # (settings, fast)
    new_client: Callable
    stream: Callable[..., Iterator[Union[str, Usage]]]


PROVIDERS = {
    # Groq's free tier allows 8K tokens per minute, so long requests go to Gemini first.
    "groq": Provider("groq", "Groq", 6_000, lambda s: s.groq_api_key,
                     lambda s, fast: s.groq_fast_model if fast else s.groq_model,
                     _new_groq, _stream_groq),
    "gemini": Provider("gemini", "Gemini", 200_000, lambda s: s.gemini_api_key,
                       lambda s, fast: s.gemini_fast_model if fast else s.gemini_model,
                       _new_gemini, _stream_gemini),
}

_clients = {}
_clients_lock = threading.Lock()


def get_client(provider: Provider, key: str):
    """Create the client on first use and rebuild it if the key changes."""
    with _clients_lock:
        cached = _clients.get(provider.name)
        if not cached or cached[0] != key:
            cached = _clients[provider.name] = (key, provider.new_client(key))
        return cached[1]
