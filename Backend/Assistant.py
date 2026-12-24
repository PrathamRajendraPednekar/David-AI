"""Request handling: classify a query, run it, and publish the result."""
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from Backend import ChatStore, Memory, Metrics
from Backend.Agent import Engine, History, Planner, Tools
from Backend.Config import get_settings, save_preferences
from Backend.Demo import DEMO_LABEL, demo_response, demo_stream
from Backend.Documents import Answer, Embeddings, Store
from Backend.Documents.Extract import DocumentError
from Backend.EventBus import STATUS_LISTENING, STATUS_SPEAKING, bus
from Backend.Logger import get_logger
from Backend.ModelRouter import AIUnavailable, Cancelled, PermissionNeeded, Reply, iterate
from Backend.RealtimeSearchEngine import RealtimeSearchEngine, tidy
from Backend.SpeechToText import Listener, SpeechServiceError, SpeechUnavailable, push_to_talk
from Backend.TextToSpeech import IsEcho, IsSpeaking, SpokeSince, StopSpeech, TextToSpeech

log = get_logger("assistant")

_STOP = re.compile(
    r"^\W*(?:please\s+)?stop\W*$|\bstop (?:reading|speaking|talking|generating)\b", re.IGNORECASE)
# Decisions must be the whole message, so text inside a longer sentence never counts.
_ALLOW = re.compile(
    r"^\W*(?:yes,?\s+)?(?:allow|approve)(?: it| once)?"
    r"(?P<session> (?:it )?(?:for )?(?:this |the )?session)?\W*$", re.IGNORECASE)
_REJECT = re.compile(r"^\W*(?:no|reject|deny|don't|do not)(?: (?:it|allow|approve|allow it|approve it))?\W*$",
                     re.IGNORECASE)
_CANCEL = re.compile(r"^\W*cancel(?: (?:it|(?:the |this )?task))?\W*$", re.IGNORECASE)
_EDIT = re.compile(r"^\W*(?:change|edit) (?:the )?(message|text|file ?name|name) to:?\s+(.+)$",
                   re.IGNORECASE | re.DOTALL)
_RETRY = re.compile(r"^\W*(?:retry|try again)\W*$", re.IGNORECASE)
_TASKS = re.compile(r"^\W*(?:please )?(?P<verb>show|list|view|clear|delete)(?: me)?(?: my| the)? "
                    r"(?:task history|tasks|recent tasks)\W*$", re.IGNORECASE)
_CALL_COMMAND = re.compile(
    r"^\W*(?:please\s+)?(?:(?:make|start|place)\b.*\bcall|(?:video |voice )?call)\b", re.IGNORECASE)
_MESSAGE_COMMAND = re.compile(r"^\W*(?:please\s+)?(?:send|message|whatsapp|text)\b", re.IGNORECASE)
DUPLICATE_WINDOW = 1.0   # seconds in which an identical submission is a double press
STREAM_INTERVAL = 0.06   # seconds between partial updates
CONTEXT_DOCUMENT_CHARS = 4000
MAX_SERVICE_FAILURES = 3
_IMAGE = re.compile(r"\b(?:generate|create)\s+(?:an?\s+)?image\b(?:\s+of\b)?", re.IGNORECASE)
_CONTENT_VERB = re.compile(r"\b(write|create|draft|make|generate)", re.IGNORECASE)
_CONTENT_TYPE = re.compile(
    r"\b(essay|application|appilcation|routine|email|emil|emial|letter|poem|resume|article"
    r"|diet|exercise|content)", re.IGNORECASE)
_TYPOS = {"appilcation": "application", "emil": "email", "emial": "email",
          "content": "generated_content"}


def is_stop_command(query: str) -> bool:
    return bool(_STOP.search(query))


def classify(query: str) -> str:
    """Return image, content, call, message or chat. Matches whole words only."""
    q = query.lower()
    words = set(re.findall(r"[a-z']+", q))
    if _IMAGE.search(q):
        return "image"
    if (_CONTENT_VERB.search(q) and _CONTENT_TYPE.search(q)) or "leave application" in q:
        return "content"
    if "call" in words and not words & {"what", "how", "who", "why", "send", "message"}:
        return "call"
    if (({"send", "message"} <= words or "whatsapp" in words)
            and not re.search(r"\b(what is|how to|who is)\b", q)):
        return "message"
    return "chat"


def content_filename(query: str) -> str:
    q = query.lower()
    match = _CONTENT_TYPE.search(q)
    kind = _TYPOS.get(match.group(1), match.group(1)) if match else "generated_content"
    if kind == "application" and "leave" in q:
        kind = "leave_application"
    elif "routine" in q and kind in ("routine", "diet", "exercise"):
        kind = next((f"{k}_routine" for k in ("diet", "exercise") if k in q), "routine")
    return f"{kind}.txt"


def _on_speech_done() -> None:
    if not bus.busy.is_set():
        bus.set_idle()


def _respond(text: str, spoken: Optional[str] = None, **meta) -> None:
    ChatStore.append("assistant", text, **meta)
    bus.publish("meta", {"kind": meta.get("kind", "")})
    _show(text, spoken)


def _show(text: str, spoken: Optional[str] = None) -> None:
    bus.publish("message", "assistant", text)
    bus.set_status(STATUS_SPEAKING)
    TextToSpeech(spoken or text, on_done=_on_speech_done)


class _Stream:
    """Publishes partial answers at a rate the interface can draw."""

    def __init__(self, replace: bool = False):
        self.replace, self.started, self._last = replace, False, 0.0

    def __call__(self, text: str) -> None:
        now = time.monotonic()
        if now - self._last >= STREAM_INTERVAL:
            self._last, self.started = now, True
            bus.publish("stream", text, self.replace)


# The request being processed; set by the worker, cancelled from any thread.
_cancel = threading.Event()


@dataclass
class _Pending:
    """A request that waits for the user's decision."""
    intent: str
    query: str
    history: list
    request: Optional[Answer.DocumentRequest] = None
    provider: str = ""
    task: Optional[Engine.Task] = None
    digest: str = ""  # the exact action the user was shown
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


_awaiting_permission: Optional[_Pending] = None
_failed_task = None  # (task, query, history) that "retry" can continue


def _ask_user(pending: _Pending, text: str, spoken: str) -> None:
    """Show a request for a decision. Nothing happens until the user answers it."""
    global _awaiting_permission
    _awaiting_permission = pending
    _respond(text, spoken, kind="permission", context=False, unsaved=True)
    bus.publish("approval", {"id": pending.id, "title": pending.task.title if pending.task
                             else "Send content to an AI provider?", "text": text,
                             # A provider question can also be allowed for the session.
                             "documents": bool(pending.request), "task": bool(pending.digest),
                             "simulated": bool(pending.task and pending.task.simulated)})


def _generate(intent: str, query: str, history: list, stream: Optional[_Stream] = None,
              allow_alternative: bool = False) -> Reply:
    if get_settings().demo_mode:
        text = ""
        try:
            for part in iterate(lambda: demo_stream(intent, query), _cancel, 30):
                text += part
                if stream:
                    stream(text)
        except Cancelled:
            raise Cancelled(text.strip()) from None
        bus.publish("metrics", "Demo mode: no provider was used, so there are no metrics.")
        return Reply(text.strip())
    reply = RealtimeSearchEngine(query, as_document=intent == "content", history=history,
                                 cancel=_cancel, on_text=stream,
                                 allow_alternative=allow_alternative)
    bus.publish("metrics", Metrics.describe(reply.call) if reply.call
                else "Metrics unavailable: no AI provider produced this answer.")
    return reply


# Handlers
def _handle_chat(query: str, history: list, allow_alternative: bool = False) -> None:
    reply = _generate("chat", query, history, _Stream(), allow_alternative)
    _respond(reply.text, kind="chat")


# Documents
_state_lock = threading.Lock()
_selected = []            # ids of the documents that questions are answered from
_session_grants = set()   # (provider, document id) pairs approved until the app closes
_indexing = threading.Event()
_ON_SCREEN = "Please check the screen for the details."


class _DocumentPermission(Engine.ProviderPermission):
    """A provider would receive document text but the user has not approved it."""

    def __init__(self, request, provider, failure: str = ""):
        super().__init__()
        self.request, self.provider, self.failure = request, provider, failure


def selected_documents() -> list:
    with _state_lock:
        return list(_selected)


def select_documents(doc_ids) -> None:
    """Choose which indexed documents questions are answered from. Empty = normal chat."""
    known = [d.id for d in Store.documents()]
    with _state_lock:
        _selected[:] = [i for i in known if i in set(doc_ids)]
    bus.publish("documents")


def add_documents(paths) -> None:
    """Queue explicitly chosen files for local indexing."""
    if paths:
        bus.submit_task("index", tuple(map(str, paths)))


def remove_documents(doc_ids=None) -> None:
    """Remove documents from the index, or the whole index if no ids are given."""
    with _state_lock:  # stop using them at once; the worker then deletes the data
        gone = set(_selected if doc_ids is None else doc_ids)
        _selected[:] = [i for i in _selected if i not in gone]
        _session_grants.difference_update(
            [g for g in _session_grants if doc_ids is None or g[1] in gone])
    if _indexing.is_set():
        _cancel.set()
    if doc_ids is None:
        bus.submit_task("delete_index")
    elif doc_ids:
        bus.submit_task("remove_documents", tuple(doc_ids))


def _delete_documents(doc_ids=None) -> None:
    Store.delete_index() if doc_ids is None else Store.remove(doc_ids)
    bus.publish("documents")
    bus.publish("notice", "The document index was deleted." if doc_ids is None
                else f"Removed {len(doc_ids)} document(s) from the index.")


def RunIndexing(paths) -> None:
    if ChatStore.is_private():
        bus.publish("notice", "This is a private chat, so no documents were added to the saved index. "
                              "Documents that are already indexed can still be used.")
        return
    _cancel.clear()
    _indexing.set()
    added = []
    try:
        for path in paths:
            name = Path(path).name

            def progress(step: str) -> None:
                if _cancel.is_set():
                    raise Cancelled()
                if step == "preparing search" and Embeddings.available() and not Embeddings.is_loaded():
                    step = "loading the local search model (first use downloads about 90 MB)"
                bus.set_status(f"Indexing {name}: {step} ...")

            try:
                progress("reading")
                result = Store.add(path, progress, _cancel)
            except DocumentError as e:
                bus.publish("notice", f"Could not add {name}: {e}.")
                continue
            added.append(result.id)
            text = {"unchanged": f"{result.name} is already indexed.",
                    "updated": f"Updated {name} ({result.passages} passages).",
                    "indexed": f"Indexed {name} ({result.passages} passages)."}[result.status]
            if result.warnings:
                text += f" Note: {'; '.join(result.warnings)}."
            bus.publish("notice", text)
    except Cancelled:
        bus.publish("notice", "Indexing stopped. The current file was not added.")
    finally:
        _indexing.clear()
        select_documents([*selected_documents(), *added])


def _document_permission_text(e: _DocumentPermission) -> str:
    r = e.request
    earlier = " and your earlier exchanges about them" if len(r.messages) > 1 else ""
    return (f"{e.failure + ' ' if e.failure else ''}I found {len(r.passages)} matching passage(s) in "
            f"{', '.join(r.names)}. To write an answer, I need to send them (about {r.chars} "
            f"characters){earlier} to {e.provider.label}. They have not been sent to "
            f"{e.provider.label}.\n\nReply \"allow\" for this request only, or \"allow for this "
            f"session\" for these documents.\n\nBest matches, found on this computer:\n"
            f"{Answer.local_matches(r)}")


def _ask_permitted(request, provider_once: str, stream: _Stream):
    """Ask the providers the user approved. Returns (answer or None, reason for None)."""
    failure = ""
    for provider in Answer.providers(request):
        with _state_lock:
            granted = all((provider.name, i) in _session_grants for i in request.doc_ids)
        if not granted and provider.name != provider_once:
            raise _DocumentPermission(request, provider, failure)
        try:
            answer = Answer.ask(request, provider.name, _cancel, stream)
        except AIUnavailable as e:
            request.tried |= {provider.name}
            failure = str(e)
            continue
        if answer.call:
            bus.publish("metrics", Metrics.describe(answer.call))
        return answer, ""
    return None, failure or "No AI provider is configured, so I can't write an answer."


def _spoken_answer(answer) -> str:
    return answer.body if answer.body and get_settings().speak_document_text else _ON_SCREEN


def _document_meta(answer, request) -> dict:
    # context=False keeps document content out of ordinary chat requests, and unsaved
    # keeps it out of the chat log.
    return {"kind": "document" if answer.body else "notice", "context": False, "unsaved": True,
            "context_text": answer.body, "doc_ids": list(request.doc_ids)}


def _handle_document(request, provider_once: str = "", for_task: bool = False) -> str:
    """Answer from documents and return the text that was shown."""
    if request.task == "search":  # needs no provider
        text = ("Matching passages, found on this computer:\n"
                + Answer.local_matches(request, len(request.passages)))
        _respond(text, _ON_SCREEN, kind="notice", context=False, unsaved=True)
        return text
    if get_settings().demo_mode:
        text = (f"{demo_response('document')}\n\nReal matches found on this computer:\n"
                f"{Answer.local_matches(request)}")
        _respond(text, kind="demo", context=False, unsaved=True)
        return text
    answer, failure = _ask_permitted(request, provider_once, _Stream())
    if answer:
        _respond(answer.text, _spoken_answer(answer), **_document_meta(answer, request))
        if for_task and not answer.body:
            raise Tools.ToolError("The documents don't contain enough evidence.")
        return answer.text
    if for_task:
        raise Tools.ToolError(failure)
    _respond(f"{failure}\n\nBest matches, found on this computer:\n{Answer.local_matches(request)}",
             _ON_SCREEN, kind="error", context=False, unsaved=True)
    return ""


def route(query: str, has_documents: bool) -> str:
    """Like classify(), but questions go to the selected documents if there are any."""
    if Planner.is_draft(query):
        return "message"
    intent = classify(query)
    if not has_documents:
        if Answer.task_for(query) != "answer" and Answer.mentions_documents(query):
            return "document"  # explains that a document must be selected
        return intent
    if intent == "call" and not _CALL_COMMAND.search(query):
        intent = "chat"  # "explain the call option clause" is a question
    if intent == "message" and not _MESSAGE_COMMAND.search(query):
        intent = "chat"
    if intent == "chat" or (intent == "content" and (
            Answer.task_for(query) != "answer" or Answer.mentions_documents(query))):
        return "document"
    return intent


# Tasks
def _task_context(query: str, history: list) -> Tools.Context:
    def generate(prompt: str, state: dict) -> str:
        short = state.get("short")
        reply = _generate("chat" if short else "content", prompt, [] if short else history,
                          allow_alternative=state.get("allow_alternative", False))
        return tidy(reply.text).strip().strip('"') if short else reply.text

    def ask_documents(request_query: str, state: dict) -> str:
        if "request" not in state:  # kept, so the passages the user approves are the ones sent
            state["request"] = Answer.prepare(request_query, selected_documents(), history, _cancel)
        return _handle_document(_existing_request(state["request"]), state.pop("provider", ""), for_task=True)
    return Tools.Context(_cancel, generate, ask_documents)


def _show_step(task: Engine.Task, result: Tools.Result) -> None:
    """Publish the output of a finished step. on_step runs after the index has moved on."""
    step = task.steps[task.index - 1]
    if step.tool == "generate_text" and not step.state.get("short"):
        _respond(result.text, _ON_SCREEN, kind="content",
                 context_text=result.text[:CONTEXT_DOCUMENT_CHARS])
    elif step.tool == "read_image":
        spoken = "I extracted the text from the image. It is on the screen."
        if get_settings().speak_document_text:
            spoken = f"I found the following text: {result.text}"
        _respond(result.text, spoken, kind="notice", context=False, unsaved=True)
    elif step.tool == "web_search":
        _respond(f"From web search: {result.text}", kind="content")
    elif step.tool == "generate_image" and result.path:
        bus.publish("image", result.path)
    if len(task.steps) > 1:
        bus.publish("notice", f"Step {task.index} of {len(task.steps)} finished: "
                              f"{result.message or Tools.REGISTRY[step.tool].label}")


def _run_task(task: Engine.Task, query: str, history: list, approved: str = "") -> None:
    global _failed_task
    try:
        Engine.run(task, _task_context(query, history), approved, _show_step, bus.set_status)
    except Engine.ApprovalNeeded as e:
        _ask_user(_Pending("task", query, history, task=task, digest=e.digest), e.text,
                  f"Your approval is needed. {_ON_SCREEN}")
    except _DocumentPermission as e:
        _ask_user(_Pending("task", query, history, e.request, e.provider.name, task),
                  _document_permission_text(e), f"Your permission is needed. {_ON_SCREEN}")
    except PermissionNeeded as e:
        _ask_user(_Pending("task", query, history, task=task), str(e), str(e))
    except Engine.StepFailed as e:
        _failed_task = (task, query, history)
        _respond(f"{e}\n\n{Engine.report(task)}\n\nSay \"retry\" to try this step again.",
                 f"The task failed. {_ON_SCREEN}", kind="task", context=False)
    except Cancelled:
        running = task.step.status == "running" and Tools.REGISTRY[task.step.tool].external
        Engine.cancel(task)
        text = "Task cancelled."
        if running:
            text += " An action was already in progress, so please check whether it took effect."
        _respond(f"{text}\n\n{Engine.report(task)}", text, kind="task", context=False)
    else:
        external = any(s.status == "unverified" for s in task.steps)
        _respond(Engine.report(task), f"The task is finished. {_ON_SCREEN}" if external
                 else "The task is finished.", kind="task", context=False)


def _existing_request(request):
    if not set(request.doc_ids) <= {d.id for d in Store.documents()}:
        raise Answer.CannotAnswer("A document in that request has been removed, so nothing was sent.")
    return request


def _resume(pending: _Pending, session: bool) -> None:
    """Continue with exactly what the user was shown."""
    if pending.request:
        try:
            _existing_request(pending.request)
        except Answer.CannotAnswer:
            if pending.task:
                Engine.cancel(pending.task)
            raise
        if session:
            with _state_lock:
                _session_grants.update((pending.provider, i) for i in pending.request.doc_ids)
    if pending.task:
        state = pending.task.step.state
        if pending.request:
            state["provider"] = pending.provider
        elif not pending.digest:
            state["allow_alternative"] = True
        _run_task(pending.task, pending.query, pending.history, pending.digest)
    elif pending.request:
        _handle_document(pending.request, pending.provider)
    else:
        _handle_chat(pending.query, pending.history, allow_alternative=True)


def _decline(pending: _Pending, cancel: bool) -> None:
    if not pending.task:
        text = "OK, nothing was sent."
    elif cancel:
        Engine.cancel(pending.task)
        text = f"Task cancelled.\n\n{Engine.report(pending.task)}"
    else:
        Engine.reject(pending.task)
        text = Engine.report(pending.task)
    _respond(text, "OK.", kind="task", context=False)


def _edit(pending: _Pending, field_name: str, value: str) -> None:
    """Change a detail of the waiting action. The earlier approval request becomes void."""
    task = pending.task
    key = "message" if field_name.lower() in ("message", "text") else "filename"
    if not task or key not in task.step.args:
        problem = "That detail can't be changed here."
    else:
        old, task.step.args = task.step.args, {**task.step.args, key: value.strip()}
        try:
            Engine._arguments(task)
            problem = ""
        except Tools.ToolError as e:
            task.step.args, problem = old, str(e)
    if problem:
        bus.publish("notice", problem)
    if task:
        _run_task(task, pending.query, pending.history)
    else:
        _ask_user(pending, "Reply \"allow\" or \"reject\".", _ON_SCREEN)


# Memory
def _memory_command(action: Memory.Action, history: list) -> None:
    kind, label = action.kind, f"{DEMO_LABEL} " if get_settings().demo_mode else ""

    def say(text, spoken=None, **meta):
        _respond(label + text, spoken, kind=meta.pop("kind", "memory"), context=False,
                 unsaved=True, **meta)
    try:
        if kind == "remember":
            memory, status, old = Memory.save(action.value)
            say({"saved": f"I'll remember: {memory.text}",
                 "duplicate": f"I already remember that: {memory.text}",
                 "updated": f"Updated: {memory.text} (this replaces \"{old}\")"}[status])
        elif kind == "edit":
            say(f"Updated: {Memory.edit(action.number, action.value).text}")
        elif kind == "forget":
            found = [m for m in Memory.everything() if m.id == action.number] if action.number \
                else Memory.matching(action.value)
            if len(found) == 1:
                Memory.forget(found[0].id)
                say(f"Forgotten: {found[0].text}", "I have forgotten that.")
            elif found:
                say("Which one? Say \"forget\" and its number.\n" + _list(found), _ON_SCREEN)
            else:
                say("I have no saved memory about that.")
        elif kind == "forget_all":
            if Memory.everything():
                plan = Planner.Plan("Delete all memories", [Planner.Step("clear_memories", {})])
                _run_task(Engine.Task.from_plan(plan), "", history)
            else:
                say("I have no saved memories.")
        elif kind == "list":
            items = Memory.everything()
            state = "" if get_settings().memory_enabled else " Memory is turned off, so I'm not using them."
            say(f"You asked me to remember:\n{_list(items)}{state}" if items
                else f"You haven't asked me to remember anything.{state}", _ON_SCREEN)
        elif kind == "switch":
            save_preferences(memory_enabled=bool(action.value))
            say("Memory is on." if action.value else
                "Memory is off. Saved memories are kept but not used. Say \"forget everything\" to delete them.")
        elif kind == "search":
            found = ChatStore.search(action.value)
            lines = [f"- {f['date'] or f['title']}, {'you' if f['role'] == 'user' else 'David'}: "
                     f"{f['text'][:200]}" for f in found]
            say("Found in your saved conversations:\n" + "\n".join(lines) if found
                else "I found nothing about that in your saved conversations.",
                _ON_SCREEN, kind="search")
    except Memory.MemoryRefused as e:
        say(str(e))


def _list(memories) -> str:
    return "\n".join(f"{m.id}. {m.text}" for m in memories)


def set_private_chat(active: bool) -> None:
    """Queue the switch, so it never happens in the middle of a request."""
    bus.submit_task("private", ("on",) if active else ())


def _set_private(active: bool) -> None:
    global _failed_task
    _drop_pending()
    _failed_task = None
    if active == ChatStore.is_private():
        return
    StopSpeech()
    ChatStore.set_private(active)
    bus.publish("private", active)
    bus.publish("notice", "Private chat: messages, memories and task history are not saved. Files you "
                          "approve are still saved, and AI providers still receive what you ask."
                if active else "Private chat ended and its messages were discarded.")


def _drop_pending(silent: bool = False) -> None:
    """A new request never counts as consent: whatever was waiting is cancelled."""
    global _awaiting_permission
    pending, _awaiting_permission = _awaiting_permission, None
    if not pending:
        return
    bus.publish("approval", None)
    if pending.task:
        Engine.cancel(pending.task)
        if not silent:
            bus.publish("notice", f"\"{pending.task.title}\" was cancelled because it was not approved.")


def _task_history(verb: str) -> None:
    if verb.lower() in ("clear", "delete"):
        History.clear()
        _respond("The task history was cleared.", kind="task", context=False)
        return
    lines = [f"- {time.strftime('%d %b %H:%M', time.localtime(t['updated']))}: "
             f"{DEMO_LABEL + ' ' if t['simulated'] else ''}{t['title']} ({t['status']})"
             for t in History.recent(15)]
    _respond("Recent tasks:\n" + "\n".join(lines) if lines else "There are no tasks yet.",
             _ON_SCREEN, kind="task", context=False)


def _dispatch(intent: str, query: str, history: list, image_path) -> None:
    text = query
    if intent == "image":
        text = _IMAGE.sub("", query, count=1).strip(" .?!")
        if not text:
            _respond("Please describe what image I should generate.")
            return
    if intent == "vision" and get_settings().demo_mode:
        _respond(demo_response(intent))
        return
    if intent == "vision" and not Path(image_path).is_file():
        _respond("I could not find the image file. Please try attaching it again.")
        return
    try:
        plan = Planner.make_plan(intent, text, content_filename(query), image_path or "")
    except Tools.ToolError as e:
        _respond(str(e), kind="notice", context=False)
        return
    if plan:
        _run_task(Engine.Task.from_plan(plan), query, history)
    elif intent == "document":
        bus.set_status("Searching documents ...")
        _handle_document(Answer.prepare(query, selected_documents(), history, _cancel))
    else:
        _handle_chat(query, history)


def RunMainExecution(query: str, image_path: Optional[str] = None, approval_id: str = "") -> None:
    """Process one request. Runs on the worker thread, never on a UI thread.

    approval_id is set when the user pressed a button, and must match what is waiting.
    """
    global _awaiting_permission, _failed_task
    StopSpeech()  # a new request interrupts the previous answer
    if is_stop_command(query) and not image_path:
        return
    pending = _awaiting_permission
    if approval_id and (not pending or pending.id != approval_id):
        bus.publish("notice", "That request is no longer waiting, so nothing was done.")
        return
    _cancel.clear()
    history = ChatStore.get_messages()
    # A typed or spoken decision only counts right after the question was shown.
    asked = bool(pending and not image_path and (
        approval_id or history and history[-1].get("kind") == "permission"))
    allow, edit = _ALLOW.match(query), _EDIT.match(query)
    decided = asked and (allow or edit or _REJECT.match(query) or _CANCEL.match(query))
    if decided:
        _awaiting_permission = None  # used up, whatever happens next
        bus.publish("approval", None)
    else:
        _drop_pending()
    command = None if decided or image_path else Memory.parse(query)
    if command and command.kind == "private":
        _set_private(bool(command.value))
        return
    failed, _failed_task = _failed_task, None

    intent = "vision" if image_path else route(query, bool(selected_documents()))
    log.info("Processing request (intent=%s, %d chars)", "decision" if decided else intent, len(query))
    shown = f"{query} [Image: {Path(image_path).name}]".strip() if image_path else query
    # Kept out of the chat log: edited message text, and memories, so that forgetting works.
    hide = bool(edit and decided or command and command.kind != "search")
    ChatStore.append("user", shown, unsaved=hide,
                     **({"context_text": pending.query} if decided and allow else {}))
    bus.publish("message", "user", shown)
    bus.set_status("Thinking ...")
    try:
        if decided:
            if allow:
                _resume(pending, bool(allow.group("session")))
            elif edit:
                _edit(pending, *edit.groups())
            else:
                _decline(pending, cancel=bool(_CANCEL.match(query)))
        elif command:
            _memory_command(command, history)
        elif match := _TASKS.match(query):
            _task_history(match.group("verb"))
        elif allow or _CANCEL.match(query):
            _respond("Nothing is waiting for your approval.", kind="notice", context=False)
        elif failed and _RETRY.match(query):
            request = failed[0].step.state.get("request")
            if request:
                request.tried = frozenset()  # every provider gets another chance, and asks again
            _run_task(*failed)
        else:
            _dispatch(intent, query, history, image_path)
    except Cancelled as e:
        text = f"{e.partial} [stopped]" if e.partial else "[stopped]"
        ChatStore.append("assistant", text, kind="chat" if intent == "chat" else "notice",
                         context=bool(e.partial) and intent == "chat", unsaved=intent != "chat")
        bus.publish("message", "assistant", text)
    except PermissionNeeded as e:
        _ask_user(_Pending(intent, query, history), str(e), str(e))
    except _DocumentPermission as e:
        _ask_user(_Pending("document", pending.query if decided else query, history, e.request,
                           e.provider.name), _document_permission_text(e),
                  "I need your permission before I use an online AI service. " + _ON_SCREEN)
    except Answer.CannotAnswer as e:
        _respond(str(e), _ON_SCREEN, kind="notice", context=False)
    except AIUnavailable as e:
        _respond(str(e), kind="error", context=False)
    except Exception:
        log.exception("Request failed (intent=%s)", intent)
        _respond("Sorry, something went wrong while handling that request.",
                 kind="error", context=False)
    finally:
        _remove_upload(image_path)


def RunRegenerate() -> None:
    """Answer the last question again. Only chat and document answers qualify, never actions."""
    StopSpeech()
    _cancel.clear()
    messages = ChatStore.get_messages()
    if (len(messages) < 2 or messages[-1].get("kind") not in ("chat", "document")
            or messages[-2].get("role") != "user"):
        bus.publish("notice", "There is no chat or document answer to regenerate.")
        return
    question, old = messages[-2:]
    query = question.get("context_text") or question["content"]
    stream, problem = _Stream(replace=True), None
    bus.set_status("Thinking ...")
    try:
        if old["kind"] == "chat":
            text, spoken, meta = _generate("chat", query, messages[:-2], stream).text, None, {}
        else:
            if not set(old["doc_ids"]) <= {d.id for d in Store.documents()}:
                raise Answer.CannotAnswer("A document used for this answer has been removed.")
            request = Answer.prepare(query, old["doc_ids"], messages[:-2], _cancel)
            answer, failure = _ask_permitted(request, "", stream)
            if not answer or not answer.body:
                raise AIUnavailable(failure or "No answer was found this time.")
            text, spoken = answer.text, _spoken_answer(answer)
            meta = {"context_text": answer.body}
        if ChatStore.replace_answer(old, text, **meta):
            bus.publish("stream", text, True)
            _show(text, spoken)
        return
    except _DocumentPermission as e:
        # Approval for one request does not cover another one. The new answer is added below.
        _ask_user(_Pending("document", query, messages[:-2], e.request, e.provider.name),
                  _document_permission_text(e), f"Your permission is needed. {_ON_SCREEN}")
        return
    except Cancelled:
        problem = "Regeneration stopped. The previous answer was kept."
    except PermissionNeeded:
        problem = ("The preferred provider couldn't answer, and this conversation may contain "
                   "sensitive details, so no other provider was used. The previous answer was kept.")
    except (AIUnavailable, Answer.CannotAnswer) as e:
        problem = f"{e} The previous answer was kept."
    except Exception:
        log.exception("Regeneration failed")
        problem = "Something went wrong. The previous answer was kept."
    if stream.started:  # put the old answer back in place of the partial one
        bus.publish("message", "assistant", old["content"])
    bus.publish("notice", problem)


def _remove_upload(image_path: Optional[str]) -> None:
    """Delete images received over the WebSocket; never the user's own files."""
    if not image_path:
        return
    path = Path(image_path).resolve()
    if path.parent == get_settings().uploads_dir.resolve():
        try:
            os.remove(path)
        except OSError as e:
            log.warning("Could not remove uploaded image: %s", e)


# Entry points for frontends. None of them block.
_last_submission = ("", float("-inf"))
_submit_lock = threading.Lock()


def submit(text: str, image_path: Optional[str] = None) -> None:
    """Queue a request. Stop commands skip the queue; accidental repeats are dropped."""
    global _last_submission
    text = (text or "").strip()
    if not image_path and is_stop_command(text):
        stop_generation()
        return
    now = time.monotonic()
    with _submit_lock:
        previous, when = _last_submission
        if not image_path and text == previous and now - when < DUPLICATE_WINDOW:
            log.info("Ignored a repeated submission")
            return
        _last_submission = (text, now)
    bus.submit(text, image_path)


def stop_generation() -> None:
    """Stop the current answer and any speech."""
    StopSpeech()
    if bus.busy.is_set():
        _cancel.set()
    else:
        bus.set_idle()


def regenerate() -> None:
    if not bus.busy.is_set():
        bus.submit_task("regenerate")


def decide(approval_id: str, decision: str) -> None:
    """Answer an approval request from a button."""
    if decision in ("approve", "reject", "cancel", "allow for this session"):
        bus.submit_task("decide", (approval_id, decision))


def new_chat() -> None:
    """Archive the current conversation and start an empty one."""
    stop_generation()
    bus.submit_task("new_chat")


def open_chat(convo_id: str) -> None:
    stop_generation()
    bus.submit_task("open_chat", (convo_id,))


def delete_chat(convo_id: str) -> None:
    if ChatStore.active_id() == convo_id:
        stop_generation()
    bus.submit_task("delete_chat", (convo_id,))


def _change_chat(convo_id: str = "") -> None:
    """Runs on the worker, so it can't happen in the middle of a request."""
    global _failed_task
    if convo_id and ChatStore.is_private():
        bus.publish("notice", "End the private chat before opening a saved conversation.")
        return
    ChatStore.archive_current()
    if convo_id:
        ChatStore.load(convo_id)
    else:
        ChatStore.clear()
    _failed_task = None
    bus.publish("conversation")
    _drop_pending()


def set_push_to_talk(held: bool) -> None:
    if held:
        StopSpeech()  # never record our own voice
    bus.set_ptt(held)


class AssistantService:
    """Owns the worker thread and the microphone listener thread."""

    def __init__(self):
        self._stop = threading.Event()
        self._threads = []

    def start(self) -> None:
        for target, name in ((self._work, "worker"), (self._listen, "listener")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        _cancel.set()
        bus.set_ptt(False)
        bus.set_mic(False)
        StopSpeech()
        for thread in self._threads:
            thread.join(timeout)
            if thread.is_alive():  # blocked in a network or audio call; daemon, so exit is safe
                log.warning("Thread '%s' did not stop in time", thread.name)
        self._threads.clear()

    def _work(self) -> None:
        for prepare in (History.recover, Memory.apply_retention, ChatStore.apply_retention):
            try:
                prepare()
            except Exception:
                log.exception("Could not tidy up saved data")
        while not self._stop.is_set():
            command = bus.next_command()
            if command is None:
                continue
            bus.busy.set()
            try:
                if command.kind == "regenerate":
                    RunRegenerate()
                elif command.kind == "index":
                    RunIndexing(command.items)
                elif command.kind == "decide":
                    RunMainExecution(command.items[1], approval_id=command.items[0])
                elif command.kind == "private":
                    _set_private(bool(command.items))
                elif command.kind == "new_chat":
                    _change_chat()
                elif command.kind == "delete_chat":
                    if ChatStore.delete(command.items[0]):
                        _drop_pending()
                    bus.publish("conversation")
                elif command.kind == "open_chat":
                    _change_chat(command.items[0])
                elif command.kind == "remove_documents":
                    _delete_documents(command.items)
                elif command.kind == "delete_index":
                    _delete_documents()
                else:
                    RunMainExecution(command.text, command.image_path)
            except Exception:
                log.exception("Worker error")
            finally:
                bus.busy.clear()
                if not IsSpeaking():
                    bus.set_idle()

    def _listen(self) -> None:
        listener, failures, last_heard = Listener(), 0, None
        while not self._stop.is_set():
            if not bus.voice.wait(0.3):
                listener.reset()
                failures, last_heard = 0, None
                continue
            if bus.ptt.is_set():
                self._push_to_talk()
                continue
            if bus.busy.is_set():
                self._stop.wait(0.1)
                continue
            start = time.monotonic()
            last_heard = last_heard or start
            if not IsSpeaking():
                bus.set_status(STATUS_LISTENING)
            try:
                text = listener.listen(bus.mic_on.is_set)
                failures = 0
            except SpeechServiceError as e:
                failures += 1
                if failures >= MAX_SERVICE_FAILURES:
                    self._mic_off(str(e))
                elif failures == 1:
                    bus.publish("notice", f"{e} Trying again.")
                self._stop.wait(1)
                continue
            except SpeechUnavailable as e:
                self._mic_off(str(e))
                continue
            except Exception:
                log.exception("Voice input failed")
                self._mic_off("Voice input failed.")
                continue
            if not bus.mic_on.is_set() or self._stop.is_set():
                continue
            if SpokeSince(start):
                # Our own voice may be in this recording, so only a clear stop command counts.
                last_heard = time.monotonic()
                if is_stop_command(text) and len(text.split()) <= 5 and not IsEcho(text):
                    submit(text)
            elif text:
                last_heard = time.monotonic()
                submit(text)
            else:
                limit = get_settings().mic_idle_seconds
                if limit and time.monotonic() - last_heard >= limit:
                    self._mic_off("I haven't heard anything for a while, so I turned the "
                                  "microphone off.")

    def _push_to_talk(self) -> None:
        def captured():
            if not bus.busy.is_set():
                bus.set_status("Recognizing ...")
        if not bus.busy.is_set():
            bus.set_status(STATUS_LISTENING)
        try:
            text = push_to_talk(lambda: bus.ptt.is_set() and not self._stop.is_set(), captured)
            if text:
                submit(text)
            else:
                bus.publish("notice", "I didn't catch that. Hold the button while you speak.")
        except (SpeechUnavailable, SpeechServiceError) as e:
            bus.publish("notice", f"{e} You can still type your request.")
        except Exception:
            log.exception("Push-to-talk failed")
            bus.publish("notice", "Voice input failed. You can still type your request.")
        finally:
            bus.set_ptt(False)  # also ends a press that hit the time limit
            if not bus.busy.is_set() and not IsSpeaking():
                bus.set_idle()

    @staticmethod
    def _mic_off(reason: str) -> None:
        bus.set_mic(False)
        bus.publish("notice", f"{reason} You can still type your request.")
