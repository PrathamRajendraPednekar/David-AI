"""Conversation context, provider adapters, routing, privacy and metrics. All mocked."""
import dataclasses
import json
import threading
import time

import pytest

from Backend import Assistant, ChatStore, Metrics, ModelRouter, Providers
from Backend import RealtimeSearchEngine as ai
from Backend.Config import configure, load_settings
from Backend.Conversation import build_messages, search_query
from Backend.ModelRouter import AIUnavailable, Cancelled, PermissionNeeded, generate
from Backend.Privacy import is_sensitive
from Backend.Providers import ProviderError, Usage, classify_error

HELLO = [{"role": "user", "content": "hello"}]


class FakeProviders:
    """Scripted streams. Each call takes the next script; the last one repeats."""

    def __init__(self, monkeypatch):
        self.calls, self.scripts = [], {"groq": [["ok"]], "gemini": [["ok"]]}
        monkeypatch.setattr(ModelRouter, "get_client", lambda provider, key: provider.name)
        for name, provider in Providers.PROVIDERS.items():
            fake = dataclasses.replace(provider, stream=self._stream)
            monkeypatch.setitem(Providers.PROVIDERS, name, fake)

    def _stream(self, name, model, system, messages):
        self.calls.append((name, model, messages))
        scripts = self.scripts[name]
        for item in scripts.pop(0) if len(scripts) > 1 else scripts[0]:
            if isinstance(item, Exception):
                raise item
            if callable(item):
                item()
            else:
                yield item

    @property
    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def fake(monkeypatch):
    configure(groq_api_key="g", gemini_api_key="m")
    return FakeProviders(monkeypatch)


# Conversation context
def history(*pairs):
    return [{"role": r, "content": c} for q, a in pairs for r, c in (("user", q), ("assistant", a))]


def test_context_is_bounded_and_keeps_newest():
    past = history(*((f"q{i}", f"a{i}") for i in range(50)))
    messages = build_messages(past, "now")
    assert len(messages) == 21 and messages[0]["content"] == "q40"
    assert messages[-1] == {"role": "user", "content": "now"}
    configure(context_chars=12)
    assert [m["content"] for m in build_messages(past, "now")] == ["q48", "a48", "q49", "a49", "now"]


def test_failed_and_private_exchanges_are_left_out():
    past = history(("bad", "error"), ("doc", "saved"))
    past[1]["context"] = False
    past[3]["context_text"] = "saved: full text"
    assert [m["content"] for m in build_messages(past, "x")] == ["doc", "saved: full text", "x"]


def test_follow_up_search_uses_previous_question():
    messages = build_messages(history(("who is Ada Lovelace", "A mathematician")), "when was she born")
    assert search_query(messages) == "who is Ada Lovelace when was she born"
    assert search_query(HELLO) == "hello"


def test_multi_turn_reaches_provider(fake):
    fake.scripts["groq"] = [["Paris."], ["About 2 million."]]
    Assistant.RunMainExecution("capital of France?")
    Assistant.RunMainExecution("and its population?")
    assert [m["content"] for m in fake.calls[1][2]] == [
        "capital of France?", "Paris.", "and its population?"]


# Real SDKs over mocked HTTP
def sse(*events, done=False):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + ("data: [DONE]\n\n" if done else "")


def test_groq_sdk_streaming():
    import groq
    import httpx
    seen = {}

    def respond(request):
        seen.update(json.loads(request.content))
        base = {"id": "1", "object": "chat.completion.chunk", "created": 1, "model": "m"}
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=sse(
            {**base, "choices": [{"index": 0, "delta": {"content": "Hel"}, "finish_reason": None}]},
            {**base, "choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": None}]},
            {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
             "x_groq": {"id": "r", "usage": {"prompt_tokens": 5, "completion_tokens": 2,
                                             "total_tokens": 7}}}, done=True))
    client = groq.Groq(api_key="x", http_client=httpx.Client(transport=httpx.MockTransport(respond)))
    out = list(Providers._stream_groq(client, "openai/gpt-oss-20b", "sys", HELLO))
    assert out == ["Hel", "lo", Usage(5, 2)]
    assert seen["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["reasoning_effort"] == "low" and seen["stream"] is True


def test_gemini_sdk_streaming(monkeypatch):
    from google import genai
    from google.genai import types
    client = genai.Client(api_key="x")
    seen = {}

    def request_streamed(method, path, body, options=None):
        seen.update(path=path, body=body)
        for text, usage in (("Hel", None), ("lo", {"promptTokenCount": 5, "candidatesTokenCount": 2,
                                                    "thoughtsTokenCount": 3})):
            data = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}}]}
            if usage:
                data["usageMetadata"] = usage
            yield types.HttpResponse(headers={}, body=json.dumps(data))
    monkeypatch.setattr(client._api_client, "request_streamed", request_streamed)
    turns = history(("q", "a")) + HELLO
    out = list(Providers._stream_gemini(client, "gemini-x", "sys", turns))
    assert out == ["Hel", "lo", Usage(5, 5)]
    assert "gemini-x:streamGenerateContent" in seen["path"]
    assert [c["role"] for c in seen["body"]["contents"]] == ["user", "model", "user"]


def test_error_classification_with_real_sdk_errors():
    import groq
    import httpx
    from google.genai import errors
    request = httpx.Request("POST", "https://x")

    def groq_error(cls, status, headers=None):
        return cls("m", response=httpx.Response(status, headers=headers, request=request), body=None)
    limited = classify_error(groq_error(groq.RateLimitError, 429, {"retry-after": "7"}))
    assert (limited.kind, limited.retry_after) == ("rate_limit", 7)
    gemini = errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "X",
                                                "details": [{"retryDelay": "12s"}]}})
    assert (classify_error(gemini).kind, classify_error(gemini).retry_after) == ("rate_limit", 12)
    bad_key = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid."}})
    assert classify_error(bad_key).kind == "auth"
    assert classify_error(groq_error(groq.NotFoundError, 404)).kind == "model"
    assert classify_error(groq_error(groq.BadRequestError, 400)).kind == "request"
    assert classify_error(groq_error(groq.InternalServerError, 503)).kind == "transient"
    assert classify_error(groq.APITimeoutError(request)).kind == "transient"
    assert classify_error(httpx.ReadTimeout("t")).kind == "transient"
    assert classify_error(KeyError("x")).kind == "unexpected"


def test_clients_are_built_with_sdk_retries_off():
    assert Providers._new_groq("dummy").max_retries == 0
    assert Providers._new_gemini("dummy")


# Routing
def test_model_depends_on_task(fake):
    configure(groq_fast_model="fast", groq_model="strong")
    for task in ("chat", "question", "document"):
        generate(task, "s", HELLO)
    assert [c[1] for c in fake.calls] == ["fast", "strong", "strong"]


def test_provider_order_and_allow_list(fake, tmp_path, monkeypatch):
    configure(ai_providers=("gemini", "groq"))
    generate("chat", "s", HELLO)
    configure(ai_providers=("groq",))
    fake.scripts["groq"] = [[ProviderError("request")]]
    with pytest.raises(AIUnavailable):
        generate("chat", "s", HELLO)
    assert fake.names == ["gemini", "groq"]
    monkeypatch.delenv("AI_PROVIDERS", raising=False)
    env = tmp_path / ".env"
    env.write_text("AI_PROVIDERS=grok\n")  # a typo must not enable other providers
    assert load_settings(env).ai_providers == ()


def test_long_requests_prefer_large_context(fake):
    generate("chat", "s", [{"role": "user", "content": "word " * 6000}])
    assert fake.names == ["gemini"]


def test_transient_error_retries_then_falls_back(fake):
    fake.scripts["groq"] = [[ProviderError("transient", 503)]]
    assert generate("chat", "s", HELLO).call.provider == "Gemini"
    assert fake.names == ["groq", "groq", "gemini"]


def test_long_rate_limit_skips_provider_until_it_ends(fake):
    fake.scripts["groq"] = [[ProviderError("rate_limit", 429, 60)]]
    generate("chat", "s", HELLO)
    generate("chat", "s", HELLO)
    assert fake.names == ["groq", "gemini", "gemini"]


def test_short_rate_limit_is_waited_out(fake):
    fake.scripts["groq"] = [[ProviderError("rate_limit", 429, 0.05)], ["ok"]]
    assert generate("chat", "s", HELLO).call.provider == "Groq"


@pytest.mark.parametrize("kind,expected", [
    ("auth", "rejected the API key"), ("model", "model is not available"),
    ("rate_limit", "try again in about 30 seconds"), ("transient", "couldn't reach")])
def test_failures_are_explained(fake, kind, expected):
    fake.scripts = {n: [[ProviderError(kind)]] for n in fake.scripts}
    with pytest.raises(AIUnavailable, match=expected):
        generate("chat", "s", HELLO)
    assert len(fake.calls) <= 4


def test_broken_stream_is_replaced_not_repeated(fake):
    fake.scripts["groq"] = [["Half an ", ProviderError("request")]]
    fake.scripts["gemini"] = [["Whole ", "answer"]]
    seen = []
    assert generate("chat", "s", HELLO, on_text=seen.append).text == "Whole answer"
    assert seen == ["Half an ", "Whole ", "Whole answer"]


def test_stalled_provider_can_be_cancelled_quickly(fake):
    release, cancel = threading.Event(), threading.Event()
    fake.scripts["groq"] = [["partial", lambda: release.wait(5)]]
    threading.Timer(0.3, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(Cancelled) as stopped:
        generate("chat", "s", HELLO, cancel=cancel)
    release.set()
    assert time.monotonic() - start < 1.5 and stopped.value.partial == "partial"
    assert fake.names == ["groq"]


def test_total_timeout(fake, monkeypatch):
    monkeypatch.setattr(ModelRouter, "TOTAL_TIMEOUT", 0.3)
    release = threading.Event()
    fake.scripts["groq"] = [[lambda: release.wait(5)]]
    with pytest.raises(AIUnavailable):
        generate("chat", "s", HELLO)
    release.set()


# Privacy
@pytest.mark.parametrize("text,expected", [
    ("mail me at a@b.com", True), ("my number is +1 555 010 0000", True), ("my password is x", True),
    ("card 4111 1111 1111 1111", True), ("weather in 2026?", False), ("tell me a joke", False)])
def test_sensitive_detection(text, expected):
    assert is_sensitive(text) is expected


def test_sensitive_request_asks_before_fallback(fake, replies):
    fake.scripts["groq"] = [[ProviderError("request")]]
    Assistant.RunMainExecution("my password is hunter2, is it strong")
    assert fake.names == ["groq"] and 'Reply "allow"' in replies()[-1]
    Assistant.RunMainExecution("allow")
    assert fake.names[-1] == "gemini" and replies()[-1] == "ok"
    assert fake.calls[-1][2][-1]["content"].startswith("my password")


def test_permission_expires_with_the_next_request(fake, replies):
    fake.scripts["groq"] = [[ProviderError("request")]]
    Assistant.RunMainExecution("my password is hunter2")
    Assistant.RunMainExecution("tell me a joke")  # not sensitive and the failure is not context
    Assistant.RunMainExecution("allow")
    assert not any("password" in m["content"] for c in fake.calls if c[0] == "gemini" for m in c[2])


def test_sensitive_context_also_blocks_fallback(fake):
    fake.scripts["groq"] = [[ProviderError("request")]]
    with pytest.raises(PermissionNeeded):
        generate("chat", "s", history(("my email is a@b.com", "ok")) + HELLO)
    configure(allow_sensitive_fallback=True)
    assert generate("chat", "s", history(("my email is a@b.com", "ok")) + HELLO)


def test_sensitive_query_is_not_searched(fake, monkeypatch):
    configure(serp_api_key="k")
    monkeypatch.setattr(ai, "SerpApiSearch", lambda q: pytest.fail("searched"))
    ai.RealtimeSearchEngine("what is my password a@b.com")


def test_search_results_do_not_count_as_sensitive(fake, monkeypatch):
    configure(serp_api_key="k")
    monkeypatch.setattr(ai, "SerpApiSearch", lambda q: "Call +1 555 010 0000 now")
    fake.scripts["groq"] = [[ProviderError("request")]]
    assert ai.RealtimeSearchEngine("what is the weather").call.provider == "Gemini"
    assert "<search_results>" in fake.calls[-1][2][-1]["content"]


# Stop, regenerate, duplicates
def test_regenerate_replaces_answer(fake):
    fake.scripts["groq"] = [["first"], ["second"]]
    Assistant.RunMainExecution("hi")
    Assistant.RunRegenerate()
    assert [m["content"] for m in ChatStore.get_messages()] == ["hi", "second"]
    assert fake.calls[1][2] == [{"role": "user", "content": "hi"}]


def test_failed_regenerate_keeps_answer(fake, notices, replies):
    Assistant.RunMainExecution("hi")
    fake.scripts = {n: [["partial", ProviderError("request")]] for n in fake.scripts}
    Assistant.RunRegenerate()
    assert ChatStore.get_messages()[-1]["content"] == "ok" == replies()[-1]
    assert "previous answer was kept" in notices()[-1]


def test_regenerate_never_repeats_actions(notices):
    Assistant.RunMainExecution("call mom")
    Assistant.RunRegenerate()
    assert "no chat or document answer" in notices()[-1] and len(ChatStore.get_messages()) == 2


def test_stop_keeps_partial_answer(fake, replies):
    release = threading.Event()
    fake.scripts["groq"] = [["Once upon", lambda: release.wait(5)]]
    threading.Timer(0.3, Assistant._cancel.set).start()
    Assistant.RunMainExecution("tell me a story")
    release.set()
    assert replies()[-1] == "Once upon [stopped]"


def test_repeated_submission_is_dropped():
    for text in ("hello", "hello", "other"):
        Assistant.submit(text)
    assert [Assistant.bus.next_command(0.1).text for _ in range(2)] == ["hello", "other"]
    assert Assistant.bus.next_command(0) is None


def test_document_text_is_available_to_follow_ups(fake):
    fake.scripts["groq"] = [["Rain is wet."], ["Shorter."]]
    Assistant.RunMainExecution("write an essay about rain")
    Assistant.RunMainExecution("reject")
    Assistant.RunMainExecution("shorten it please")
    assert "Rain is wet." in fake.calls[1][2][1]["content"]


# Metrics
def test_metrics_report_only_known_values(fake, events, tmp_path):
    fake.scripts["groq"] = [["ok", Usage(10, 5)], ["ok"]]
    Assistant.RunMainExecution("hi")
    Assistant.RunMainExecution("more")
    shown = [e[1] for e in events if e[0] == "metrics"]
    assert "10 in / 5 out tokens" in shown[0] and "tokens not reported" in shown[1]
    assert "15 tokens (reported for 1 of 2 calls)" in Metrics.session_summary()
    stored = (tmp_path / "Data" / "metrics.jsonl").read_text()
    assert json.loads(stored.splitlines()[1])["prompt_tokens"] is None and "hi" not in stored


def test_failures_are_counted(fake):
    fake.scripts["groq"] = [[ProviderError("transient")]]
    generate("chat", "s", HELLO)
    assert "Groq: 2 calls, 2 failed, latency n/a" in Metrics.session_summary()
    Metrics.reset()
    assert "no metrics" in Metrics.session_summary()
