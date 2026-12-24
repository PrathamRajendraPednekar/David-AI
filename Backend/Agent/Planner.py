"""Turns a request into a short plan of registered tools, using fixed rules.

Plans come only from the user's own words. AI output can fill in text, but it can
never choose a tool, a recipient or a path.
"""
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from Backend import Automation
from Backend.Agent.Tools import ToolError, find_file
from Backend.Config import get_settings
from Backend.Documents import Answer

MAX_STEPS = 5


@dataclass(frozen=True)
class Output:
    """Placeholder for the text or path produced by an earlier step."""
    step: int
    field: str = "text"


@dataclass
class Step:
    tool: str
    args: Dict[str, Any]
    optional: bool = False  # an offer: declining it does not fail the task
    status: str = "pending"  # pending, waiting, running, done, unverified, failed, skipped
    message: str = ""
    state: dict = field(default_factory=dict)  # approvals and prepared data for this step


@dataclass
class Plan:
    title: str  # stored in the task history, so it never contains message or document text
    steps: List[Step]


_SAVE = re.compile(r"\b(?:save|store|export)\b|\b(?:to|in|into) (?:a|the) (?:text )?file\b", re.I)
_OPEN = re.compile(r"\bopen\b", re.I)
_OVERWRITE = re.compile(r"\b(?:overwrite|replace)\b", re.I)
_NAME = re.compile(r"\b(?:as|to|called|named|overwrite|replace)\s+\"?([\w][\w \-]*?\.(?:txt|md))\b", re.I)
_FILE = r"\"?([\w][\w \-]*\.(?:txt|md|png|jpe?g))\"?"
# The part that asks for saving or opening is not part of the content request.
_TAIL = re.compile(r"[,;]?\s*(?:\b(?:and|then)\b\s*)*\b(?:save|store|export|open|overwrite)\b(?=\s+(?:it|this|that|them"
                   r"|the\s+(?:result|summary|notes|answer|text|file)|as|to|in)\b|\s*[.!]?$).*$", re.I | re.S)
_DRAFT = re.compile(r"^\W*(?:please\s+)?(?:draft|write|compose)\b.*?\b(?:message|text|whatsapp)\s+to\s+(?!(?:a|the)\s+(?:text\s+)?file\b)", re.I)


def content_request(query: str) -> str:
    """The request without its saving and opening instructions."""
    return _TAIL.sub("", query).strip() or query


def _save_steps(query: str, default: str, source: int = 0) -> List[Step]:
    match = _NAME.search(query)
    args = {"filename": match.group(1).strip() if match else default, "content": Output(source)}
    if _OVERWRITE.search(query):
        args["overwrite"] = True
    return [Step("write_file", args),
            Step("open_file", {"path": Output(source + 1, "path")}, optional=True)]


def _recipient(query: str):
    # Only the words before the message text can name the recipient.
    head = re.split(r"\b(?:that|saying|about|asking|telling)\b", query, maxsplit=1, flags=re.I)[0]
    contact = Automation.find_contact(head)
    if not contact and get_settings().demo_mode:
        name = re.search(r"\b(?:to|call)\s+(?:my\s+)?([^\W\d_]+)", head, re.I)
        contact = (name.group(1) if name else "example contact", "+15550100000")
    if not contact:
        raise ToolError("I don't have a number for that contact. Add it to CONTACTS in your .env file.")
    return contact


def is_draft(query: str) -> bool:
    return bool(_DRAFT.search(query))


def make_plan(intent: str, query: str, filename: str = "", image_path: str = "") -> Optional[Plan]:
    """Return a plan, or None if the request needs no task."""
    plan = _plan(intent, query, filename, image_path)
    if plan and len(plan.steps) > MAX_STEPS:
        raise ToolError("That task has too many steps.")
    return plan


def _plan(intent, query, filename, image_path):
    text = query.strip().rstrip(".!?")
    if intent == "vision":
        steps = [Step("read_image", {"path": image_path})]
        if _SAVE.search(query):
            steps += _save_steps(query, "extracted_text.txt")
        return Plan("Read text from an image", steps)

    match = re.fullmatch(rf"\W*(?:please )?open (?:the )?(?:file )?{_FILE}", text, re.I)
    if match:
        return Plan(f"Open {match.group(1)}", [Step("open_file", {"path": _existing(match.group(1))})])
    match = re.fullmatch(rf"\W*(?:please )?(?:delete|remove|erase) (?:the )?(?:file )?{_FILE}", text, re.I)
    if match:
        return Plan(f"Delete {match.group(1)}", [Step("delete_file", {"path": _existing(match.group(1))})])
    match = re.fullmatch(r"\W*(?:please )?(?:open|launch|start|run) (?:the )?(.+?)(?P<app> app(?:lication)?| program)?",
                         text, re.I)
    if match and (match.group(1).lower() in Automation.apps() or match.group("app")):
        name = match.group(1).lower()
        return Plan(f"Start {name}", [Step("launch_app", {"name": name})])
    match = re.match(r"\W*(?:please )?search (?:the )?(?:web|internet|online|google) for (.+)", text, re.I)
    if match:
        steps = [Step("web_search", {"query": content_request(match.group(1))})]
        return Plan("Search the web", steps + (_save_steps(query, "search_results.txt")
                                               if _SAVE.search(query) else []))

    if is_draft(query):
        contact, number = _recipient(query)
        topic = re.split(r"\bto\b", query, maxsplit=1, flags=re.I)[1]
        topic = re.sub(rf"^\s*(?:my\s+)?{re.escape(contact)}\b", "", topic, flags=re.I).strip(" ,.:")
        if not topic:
            raise ToolError("What should the message say?")
        prompt = ("Write one short, friendly text message. Output only the message, without a "
                  f"greeting name. Content: {topic}")
        return Plan(f"Draft and send a message to {contact}", [
            Step("generate_text", {"prompt": prompt}, state={"short": True}),
            Step("send_message", {"contact": contact, "number": number, "message": Output(0)})])
    if intent == "message":
        contact, number = _recipient(query)
        message = Automation.extract_message(query)
        if not message:
            raise ToolError("What should the message say? For example: send a message to "
                            f"{contact} saying I'll be late.")
        return Plan(f"Send a message to {contact}", [
            Step("send_message", {"contact": contact, "number": number, "message": message})])
    if intent == "call":
        contact, number = _recipient(query)
        return Plan(f"Call {contact}", [Step("start_call", {
            "contact": contact, "number": number, "video": bool(re.search(r"\bvideo\b", query, re.I))})])
    if intent == "document" and _SAVE.search(query):
        request = content_request(query)
        name = {"notes": "study_notes.txt", "summary": "summary.txt", "questions": "practice_questions.txt",
                "points": "key_points.txt", "compare": "comparison.txt"}.get(Answer.task_for(request),
                                                                             "document_answer.txt")
        return Plan("Save an answer from the selected documents",
                    [Step("ask_documents", {"query": request}), *_save_steps(query, name)])
    if intent == "content":
        return Plan(f"Write {filename[:-4].replace('_', ' ')}",
                    [Step("generate_text", {"prompt": content_request(query)}),
                     *_save_steps(query, filename)])
    if intent == "image":
        return Plan("Generate an image", [Step("generate_image", {"prompt": query})])
    return None


def _existing(name: str) -> str:
    path = find_file(name)
    if not path:
        raise ToolError(f"I couldn't find {name} among the files I saved.")
    return str(path)
