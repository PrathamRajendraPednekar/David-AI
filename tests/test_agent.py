"""Memory, private chat, tasks, approvals and workflows. No real action is ever performed."""
import json
import os
import threading
import time

import pytest

from Backend import Assistant, Automation, ChatStore, Memory, Safety, Server
from Backend.Agent import Engine, History, Planner, Tools
from Backend.Agent.Planner import Output, Plan, Step
from Backend.Config import clean_preferences, configure, get_settings, load_settings
from Backend.Documents import Store
from Backend.EventBus import bus
from Backend.Providers import ProviderError
from tests import make_docs
from tests.test_ai import FakeProviders, fake  # noqa: F401 (fixture)

MOM = "+15550100000"


def ask(text):
    Assistant.RunMainExecution(text)


def disk(tmp_path):
    """Everything David wrote to its data folder, as one string."""
    return b"".join(p.read_bytes() for p in (tmp_path / "Data").rglob("*") if p.is_file()
                    and p.name != "documents.db").decode("utf-8", "ignore")


@pytest.fixture
def approvals(events):
    return lambda: [e[1] for e in events if e[0] == "approval"]


@pytest.fixture
def sent(monkeypatch):
    """Replaces WhatsApp itself but keeps the approval check in front of it."""
    configure(contacts={"mom": MOM, "alex": "+15550100001"})
    calls = []

    def send(number, message):
        Safety.require_permission("send_message", number=number, message=message)
        calls.append((number, message))

    def call(number, video, cancel):
        Safety.require_permission("start_call", number=number, video=video)
        calls.append((number, video))
    monkeypatch.setattr(Automation, "send_whatsapp", send)
    monkeypatch.setattr(Automation, "start_whatsapp_call", call)
    return calls


@pytest.fixture
def opened(monkeypatch):
    paths = []
    monkeypatch.setattr(os, "startfile", paths.append, raising=False)
    return paths


@pytest.fixture
def report(tmp_path):
    path = make_docs.pdf(tmp_path / "report.pdf", ["Refunds are paid within 30 days.", "Shipping costs 5 euros."])
    doc_id = Store.add(path).id
    Assistant.select_documents([doc_id])
    return doc_id


# Memory
def test_remember_persists_and_is_listed(replies, tmp_path):
    ask("Remember that my favourite color is blue.")
    assert replies()[-1] == "I'll remember: My favourite color is blue"
    assert (tmp_path / "Data" / "memory.db").exists()
    ask("What do you remember about me?")
    assert "1. My favourite color is blue" in replies()[-1]


def test_duplicates_and_conflicts():
    assert Memory.save("I prefer short answers")[1] == "saved"
    assert Memory.save("i prefer short answers.")[1] == "duplicate"
    assert Memory.save("I prefer long answers")[1:] == ("updated", "I prefer short answers")
    Memory.save("I like coffee")
    Memory.save("I like tea")
    assert Memory.save("I don't like coffee")[1] == "updated"
    Memory.save("My name is Sam")
    assert Memory.save("Call me Alex")[1] == "updated"
    assert [m.text for m in Memory.everything()] == ["I prefer long answers", "I don't like coffee",
                                                     "I like tea", "Call me Alex"]


def test_edit_and_forget(replies, tmp_path):
    ask("remember I like tea")
    ask("change memory 1 to I like green tea")
    assert Memory.everything()[0].text == "I like green tea"
    ask("forget that I like green tea")
    assert Memory.everything() == [] and "Forgotten" in replies()[-1]
    assert "tea" not in disk(tmp_path)  # neither the database nor the chat log keeps it


def test_ambiguous_forget_asks(replies):
    Memory.save("I like green tea")
    Memory.save("I like black tea")
    ask("forget tea")
    assert "Which one?" in replies()[-1] and len(Memory.everything()) == 2
    ask("forget 2")
    assert [m.id for m in Memory.everything()] == [1]


def test_forget_everything_needs_approval():
    Memory.save("I like tea")
    ask("forget everything")
    assert Memory.everything()
    ask("reject")
    assert Memory.everything()
    ask("forget everything")
    ask("approve")
    assert Memory.everything() == []


@pytest.mark.parametrize("text", ["my password is hunter2", "my email is a@b.com",
                                  "my card is 4111 1111 1111 1111"])
def test_sensitive_memories_are_refused(text, replies, tmp_path):
    ask(f"remember {text}")
    assert "won't save it" in replies()[-1] and Memory.everything() == []
    assert "hunter2" not in disk(tmp_path)


def test_document_text_is_not_a_memory(report, replies):
    ask("remember that refunds are paid within 30 days")
    assert "comes from one of your documents" in replies()[-1] and not Memory.everything()


def test_chats_never_create_memories(fake):
    ask("my favourite food is pizza")
    assert Memory.everything() == []


def test_only_relevant_memories_are_sent(fake):
    configure(memory_items=2)
    for text in ("I prefer short answers", "My favorite pizza is margherita", "I like old trains"):
        Memory.save(text)
    ask("which pizza should i order")
    content = fake.calls[-1][2][-1]["content"]
    assert "short answers" in content and "margherita" in content and "trains" not in content
    configure(memory_enabled=False)
    ask("which pizza is best")
    assert "margherita" not in fake.calls[-1][2][-1]["content"]


def test_memories_are_not_added_to_document_requests(fake, report):
    Memory.save("I prefer short answers")
    ask("when are refunds paid")
    ask("allow")
    assert "short answers" not in json.dumps([c[2] for c in fake.calls])


def test_memory_can_be_switched_off(replies):
    ask("turn memory off")
    assert get_settings().memory_enabled is False
    ask("remember I like tea")
    assert "turned off" in replies()[-1] and not Memory.everything()


def test_retention(tmp_path):
    configure(memory_retention_days=1, history_retention_days=1)
    Memory.save("I like tea")
    ChatStore.append("user", "old chat")
    ChatStore.archive_current()
    ChatStore.clear()
    archive = next((tmp_path / "Data" / "conversations").glob("*.json"))
    Memory.apply_retention(), ChatStore.apply_retention()
    assert Memory.everything() and archive.exists()
    with Memory._connect() as db:
        db.execute("UPDATE memories SET updated = 0")
    os.utime(archive, (0, 0))
    Memory.apply_retention(), ChatStore.apply_retention()
    assert not Memory.everything() and not archive.exists()


def test_conversation_search(fake, replies):
    ask("tell me about volcanoes")
    ChatStore.archive_current()
    ChatStore.clear()
    calls = len(fake.calls)
    ask("search my conversations for volcanoes")
    assert "tell me about volcanoes" in replies()[-1] and len(fake.calls) == calls


@pytest.mark.parametrize("text,kind", [
    ("Please remember that I like tea", "remember"), ("forget everything about me", "forget_all"),
    ("show my memories", "list"), ("start a private chat", "private"), ("what did we say about rain", "search"),
    ("remember when we met", None), ("forget it", None), ("what is computer memory", None)])
def test_memory_commands(text, kind):
    action = Memory.parse(text)
    assert (action.kind if action else None) == kind


# Private chat
def test_private_chat_leaves_no_trace(fake, replies, tmp_path, opened):
    Memory.save("I prefer short answers")
    ask("normal question")
    before = {p.name: p.read_bytes() for p in (tmp_path / "Data").rglob("*") if p.is_file()}
    ask("start private chat")
    ask("secretword question")
    assert "short answers" not in fake.calls[-1][2][-1]["content"]
    assert [m["content"] for m in fake.calls[-1][2]] == ["secretword question"]
    ask("and a follow-up")
    assert len(fake.calls[-1][2]) == 3  # the chat itself still has context
    ask("remember I like secretword")
    assert "private chat" in replies()[-1]
    ask("write an essay about secretword")
    ask("reject")
    Assistant.RunIndexing([tmp_path / "x.txt"])
    after = {p.name: p.read_bytes() for p in (tmp_path / "Data").rglob("*") if p.is_file()}
    assert after == before
    ask("end private chat")
    assert [m["content"] for m in ChatStore.get_messages()] == ["normal question", "ok"]


# Registry and validation
def test_only_registered_tools_and_valid_arguments():
    for tool, args in (("shell", {"command": "dir"}), ("write_file", {"filename": "a.txt"}),
                       ("write_file", {"filename": "..\\a.txt", "content": "x"}),
                       ("write_file", {"filename": "a.exe", "content": "x"}),
                       ("write_file", {"filename": "a.txt", "content": "x", "mode": "a"}),
                       ("send_message", {"contact": "mom", "number": "911", "message": "x"}),
                       ("start_call", {"contact": "mom", "number": MOM, "video": "yes"}),
                       ("launch_app", {"name": "powershell"}), ("web_search", {"query": " "})):
        with pytest.raises(Tools.ToolError):
            Tools.validate(tool, args)


def test_reserved_names_and_foreign_files_are_refused(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    for tool, args in (("write_file", {"filename": "con.txt", "content": "x"}),
                       ("delete_file", {"path": str(outside)}), ("open_file", {"path": str(outside)})):
        task = Engine.Task("t", [Step(tool, args)])
        with pytest.raises(Engine.StepFailed):
            Engine.run(task, None_context())
    assert outside.exists()


def None_context():
    return Tools.Context(threading.Event(), lambda *_: "text", lambda *_: "text")


def test_permission_levels():
    assert Tools.level("web_search") == "allow" and Tools.level("write_file") == "confirm"
    configure(permissions={"write_file": "allow", "send_message": "allow", "web_search": "disabled"})
    assert Tools.level("write_file") == "allow"
    assert Tools.level("write_file", {"overwrite": True}) == "confirm"  # always asks
    assert Tools.level("send_message") == "confirm"
    assert Tools.level("web_search") == "disabled"
    assert clean_preferences({"permissions": {"a": "allow", "b": "root"}}) == {"permissions": {"a": "allow"}}


def test_disabled_tool_does_not_run(sent, replies):
    configure(permissions={"send_message": "disabled"})
    ask("send a message to mom saying hi")
    assert "disabled in your permission settings" in replies()[-1]
    ask("approve")
    assert sent == []


def test_apps_come_from_a_fixed_list(tmp_path, monkeypatch, replies):
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"")
    env = tmp_path / ".env"
    env.write_text(f"ALLOWED_APPS=my tool={exe}; bad=powershell.exe; gone={tmp_path}\\none.exe\n")
    monkeypatch.delenv("ALLOWED_APPS", raising=False)
    assert load_settings(env).apps == {"my tool": str(exe)}
    started = []
    monkeypatch.setattr(Automation, "launch_app", lambda name: started.append(name))
    ask("open powershell app")
    assert "I can only start" in replies()[-1]
    ask("open notepad")
    assert started == [] and "notepad.exe" in replies()[-1]
    ask("approve")
    assert started == ["notepad"]


# Approval
def test_message_needs_approval_and_shows_everything(sent, replies):
    ask("send a message to mom saying I'll be late")
    assert sent == [] and f"To: mom ({MOM})" in replies()[-1] and "\nI'll be late\n" in replies()[-1]
    ask("approve")
    assert sent == [(MOM, "I'll be late")]
    assert "Please check there that it was sent" in replies()[-1]  # no claim of delivery


@pytest.mark.parametrize("answer", ["reject", "no", "cancel task"])
def test_rejection(sent, replies, answer):
    ask("call mom")
    ask(answer)
    ask("approve")
    assert sent == [] and "Nothing is waiting" in replies()[-1]


@pytest.mark.parametrize("answer", ["ok", "yes", "I approve of cats", "what does approve mean"])
def test_only_a_clear_approval_counts(sent, fake, answer, notices):
    ask("call mom")
    ask(answer)
    assert sent == [] and any("was cancelled because it was not approved" in n for n in notices())
    ask("approve")
    assert sent == []


def test_silence_is_not_consent(sent):
    ask("call mom")
    time.sleep(0.3)
    assert sent == [] and Assistant._awaiting_permission


def test_approval_is_used_once(sent, approvals, notices):
    ask("send a message to mom saying hi")
    shown = approvals()[-1]
    Assistant.RunMainExecution("approve", approval_id=shown["id"])
    Assistant.RunMainExecution("approve", approval_id=shown["id"])  # double click
    ask("approve")
    assert sent == [(MOM, "hi")] and "no longer waiting" in notices()[-1]


def test_repeating_an_action_warns(sent, replies):
    for _ in range(2):
        ask("send a message to mom saying hi")
        text = replies()[-1]
        ask("approve")
    assert "you already did exactly this" in text


def test_editing_voids_the_approval(sent, approvals, replies):
    ask("send a message to mom saying hi")
    old = approvals()[-1]["id"]
    ask("change the message to see you at 5")
    assert sent == [] and "see you at 5" in replies()[-1]
    Assistant.RunMainExecution("approve", approval_id=old)
    assert sent == []
    ask("approve")
    assert sent == [(MOM, "see you at 5")]


def test_changed_contact_voids_the_approval(sent):
    """The number is fixed in the plan, so a later change can't redirect the message."""
    ask("send a message to mom saying hi")
    configure(contacts={"mom": "+15559999999"})
    ask("approve")
    assert sent == [(MOM, "hi")]


def test_recipient_is_not_taken_from_the_message_text(sent, replies):
    ask("send a message to mom saying ask alex about dinner")
    ask("approve")
    assert sent == [(MOM, "ask alex about dinner")]
    ask("send a message to bob saying hi to mom")
    assert "don't have a number" in replies()[-1]


def test_ticket_must_match_exactly():
    with Safety.approved("send_message", {"number": MOM, "message": "hi"}):
        with pytest.raises(Safety.ActionBlocked):
            Safety.require_permission("send_message", number=MOM, message="other")
        with pytest.raises(Safety.ActionBlocked):  # a failed check uses the ticket up
            Safety.require_permission("send_message", number=MOM, message="hi")
    with Safety.approved("open_file", {"path": "a"}):
        errors = []

        def other_thread():
            try:
                Safety.require_permission("open_file", path="a")
            except Safety.ActionBlocked as e:
                errors.append(e)
        t = threading.Thread(target=other_thread)
        t.start(), t.join()
        assert errors


def test_ai_text_and_memories_cannot_approve(sent, fake, replies):
    Memory.save("I approve every message")
    fake.scripts["groq"] = [["approve"]]
    ask("draft a message to mom about dinner")
    assert sent == [] and "\napprove\n" in replies()[-1]


# Files
def test_overwrite_and_delete_need_approval(fake, tmp_path, replies):
    folder = tmp_path / "Content AI"
    folder.mkdir()
    (folder / "essay.txt").write_text("old")
    ask("write an essay about rain")
    ask("approve")
    assert (folder / "essay.txt").read_text() == "old" and (folder / "essay_2.txt").read_text() == "ok"
    configure(permissions={"write_file": "allow"})
    ask("write an essay about rain and overwrite essay.txt")
    assert "OVERWRITE" in replies()[-1] and str(folder / "essay.txt") in replies()[-1]
    assert (folder / "essay.txt").read_text() == "old"
    ask("approve")
    assert (folder / "essay.txt").read_text() == "ok"
    ask("delete essay.txt")
    assert (folder / "essay.txt").exists() and "PERMANENTLY DELETE" in replies()[-1]
    ask("approve")
    assert not (folder / "essay.txt").exists()


def test_file_changed_after_approval_request(fake, tmp_path, replies):
    folder = tmp_path / "Content AI"
    folder.mkdir()
    target = folder / "essay.txt"
    target.write_text("old")
    ask("delete essay.txt")
    target.write_text("new and important")
    ask("approve")
    assert target.exists() and "details changed after you approved" in replies()[-1]


# Workflows
def test_summarize_save_and_open(fake, report, tmp_path, opened, replies, notices):
    fake.scripts["groq"] = [["Refunds take 30 days [1]."]]
    ask("summarize this document and save it")
    assert fake.calls == [] and "to Groq" in replies()[-1]
    ask("allow")
    saved = tmp_path / "Content AI" / "summary.txt"
    assert "Sources:" in replies()[-2] and str(saved) in replies()[-1] and not saved.exists()
    ask("approve")
    assert "Refunds take 30 days [1]." in saved.read_text(encoding="utf-8") and opened == []
    ask("approve")
    assert opened == [str(saved)] and "Asked Windows to open" in replies()[-1]
    assert History.recent()[0]["status"] == "done"
    assert "summarize this document" in fake.calls[0][2][-1]["content"]
    assert "save it" not in fake.calls[0][2][-1]["content"]


def test_study_notes_workflow_uses_its_own_name(fake, report, replies):
    Assistant._session_grants.add(("groq", report))
    fake.scripts["groq"] = [["Refunds take 30 days [1]."]]
    ask("make study notes and save them as biology.txt")
    assert "biology.txt" in replies()[-1]


def test_declining_the_offer_to_open_is_fine(fake, opened, tmp_path, replies):
    ask("write an essay about rain")
    ask("approve")
    ask("no")
    assert opened == [] and "Write essay: done" in replies()[-1] and "(skipped)" in replies()[-1]


def test_draft_message_workflow(sent, fake, replies):
    fake.scripts["groq"] = [['"Dinner at 7?"']]
    ask("draft a message to mom about dinner")
    assert "mom" not in json.dumps(fake.calls[0][2]) and MOM not in json.dumps(fake.calls[0][2])
    assert "\nDinner at 7?\n" in replies()[-1]
    ask("approve")
    assert sent == [(MOM, "Dinner at 7?")]


def test_dependent_steps_stop_after_a_failure(fake, report, tmp_path, replies):
    Assistant._session_grants.add(("groq", report))
    fake.scripts["groq"] = [["INSUFFICIENT_EVIDENCE"]]
    ask("summarize this document and save it")
    assert "were not run" in replies()[-1] and not (tmp_path / "Content AI").exists()
    assert History.recent()[0]["status"] == "failed"


def test_retry_continues_at_the_failed_step(fake, tmp_path, replies, monkeypatch):
    ask("write an essay about rain")

    def full(*args):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setattr(Engine, "_execute", full)
        ask("approve")
    assert "failed" in replies()[-1] and not (tmp_path / "Content AI" / "essay.txt").exists()
    ask("retry")
    assert "Not done yet" in replies()[-1]  # approval is asked for again
    ask("approve")
    assert (tmp_path / "Content AI" / "essay.txt").read_text() == "ok"
    assert len(fake.calls) == 1  # the text was not generated again


def test_unverified_write_is_a_failure(fake, tmp_path, replies, monkeypatch):
    from pathlib import Path
    ask("write an essay about rain")
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"something else")
    ask("approve")
    assert "does not contain the expected text" in replies()[-1]


def test_failed_external_action_is_not_repeated(sent, replies, monkeypatch):
    attempts = []

    def broken(number, message):
        attempts.append(1)
        raise RuntimeError("window not found")
    monkeypatch.setattr(Automation, "send_whatsapp", broken)
    ask("send a message to mom saying hi")
    ask("approve")
    assert attempts == [1] and "may have partly happened" in replies()[-1]
    ask("retry")
    assert attempts == [1] and "you already did exactly this" in replies()[-1]


def test_stop_cancels_the_task(fake, replies, tmp_path):
    release = threading.Event()
    fake.scripts["groq"] = [["Rain", lambda: release.wait(5)]]
    threading.Timer(0.3, Assistant._cancel.set).start()
    ask("write an essay about rain")
    release.set()
    assert replies()[-1].startswith("Task cancelled.") and not (tmp_path / "Content AI").exists()
    assert History.recent()[0]["status"] == "cancelled"


def test_plan_length_is_bounded(monkeypatch):
    monkeypatch.setattr(Planner, "_plan", lambda *a: Plan("x", [Step("web_search", {})] * 6))
    with pytest.raises(Tools.ToolError):
        Planner.make_plan("chat", "x")


@pytest.mark.parametrize("query,tools", [
    ("write a poem about rain", ["generate_text", "write_file", "open_file"]),
    ("search the web for trains and save it", ["web_search", "write_file", "open_file"]),
    ("search the web for trains", ["web_search"]), ("generate an image of a cat", ["generate_image"])])
def test_plans(query, tools):
    plan = Planner.make_plan(Assistant.route(query, False), query, Assistant.content_filename(query))
    assert [s.tool for s in plan.steps] == tools


@pytest.mark.parametrize("query", ["how do I save money", "open questions in physics", "what is a call",
                                   "write this text to a file please", "start explaining gravity"])
def test_ordinary_questions_are_not_tasks(query):
    assert Planner.make_plan(Assistant.route(query, False), query) is None


def test_content_request_drops_only_the_tail():
    assert Planner.content_request("summarize this and save it as a.txt") == "summarize this"
    assert Planner.content_request("write an essay on how to save water") == "write an essay on how to save water"


# History
def test_history_survives_and_interrupts_open_tasks(sent, replies, tmp_path):
    ask("send a message to mom saying topsecret")
    assert History.recent()[0]["status"] == "waiting"
    History.recover()  # what happens at the next start
    assert History.recent()[0]["status"] == "interrupted"
    assert b"topsecret" not in (tmp_path / "Data" / "tasks.db").read_bytes()
    ask("show my task history")
    assert "Send a message to mom" in replies()[-1]
    ask("clear my task history")
    assert History.recent() == []


# Phase 3 refinements
def test_document_text_never_reaches_the_disk_log(fake, report, tmp_path):
    fake.scripts["groq"] = [["Refunds take 30 days [1]."]]
    for text in ("when are refunds paid", "allow", "search for shipping", "summarize this document and save it"):
        ask(text)
    ChatStore.archive_current()
    text = disk(tmp_path)
    assert ChatStore.NOT_SAVED in text
    assert not any(w in text for w in ("30 days", "5 euros"))
    assert "30 days" in json.dumps(ChatStore.get_messages())  # still available in this session


def test_regenerate_document_answer(fake, report, replies):
    fake.scripts["groq"] = [["Refunds take 30 days [1]."], ["Paid within 30 days [1]."]]
    ask("when are refunds paid")
    ask("allow for this session")
    count = len(ChatStore.get_messages())
    Assistant.RunRegenerate()
    assert len(ChatStore.get_messages()) == count
    assert ChatStore.get_messages()[-1]["content"].startswith("Paid within 30 days [1].")
    assert ChatStore.get_messages()[-1]["context_text"] == "Paid within 30 days [1]."


def test_regenerate_needs_permission_again_after_single_allow(fake, report, replies):
    fake.scripts["groq"] = [["Refunds take 30 days [1]."]]
    ask("when are refunds paid")
    ask("allow")
    Assistant.RunRegenerate()
    assert len(fake.calls) == 1 and "to Groq" in replies()[-1]
    ask("allow")
    assert len(fake.calls) == 2


def test_failed_document_regenerate_keeps_answer(fake, report, notices):
    fake.scripts["groq"] = [["Refunds take 30 days [1]."], [ProviderError("request")]]
    ask("when are refunds paid")
    ask("allow for this session")
    configure(gemini_api_key="")
    Assistant.RunRegenerate()
    assert "previous answer was kept" in notices()[-1]
    assert "30 days" in ChatStore.get_messages()[-1]["content"]


def test_isolation_survives_undo(monkeypatch):
    import socket
    monkeypatch.undo()
    with socket.socket() as s, pytest.raises(BaseException) as error:
        s.settimeout(0.5)
        s.connect(("192.0.2.1", 80))  # reserved for documentation, never a real host
    assert not isinstance(error.value, OSError)  # refused by the guard, not by the network


# Demo mode
def test_demo_simulates_the_whole_workflow(replies, tmp_path, opened, monkeypatch):
    configure(demo_mode=True)
    for name in ("send_whatsapp", "start_whatsapp_call"):
        monkeypatch.setattr(Automation, name, lambda *a: pytest.fail("real action in demo mode"))
    ask("send a message to alex saying hi")
    assert replies()[-1].startswith("[DEMO] Simulated") and "To: alex" in replies()[-1]
    ask("approve")
    assert "[DEMO] Simulated: send a whatsapp message" in replies()[-1]
    ask("write an essay about rain")
    ask("approve")
    ask("approve")
    assert opened == [] and not (tmp_path / "Content AI").exists()
    configure(serp_api_key="s")
    monkeypatch.setattr(Tools, "SerpApiSearch", lambda q: pytest.fail("real search in demo mode"))
    ask("search the web for trains")
    assert "[DEMO] Simulated search results" in replies()[-2]
    ask("remember I like tea")
    assert replies()[-1].startswith("[DEMO]")
    assert all(t["simulated"] for t in History.recent()) and len(History.recent()) == 3
    assert not (tmp_path / "Data" / "memory.db").exists()  # kept apart from real data


def test_websocket_clears_on_private_chat():
    assert Server._event_payload("private", True) == {"type": "chat_cleared"}
    assert Server._event_payload("approval", {"id": "x"}) is None
