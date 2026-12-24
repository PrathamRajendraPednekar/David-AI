"""The registered tools. Nothing outside this list can be run."""
import hashlib
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from Backend import Automation, Memory, Ocr
from Backend.Config import get_settings
from Backend.Documents.Answer import CannotAnswer
from Backend.ImageGeneration import GenerateImages
from Backend.ModelRouter import iterate
from Backend.Privacy import is_sensitive
from Backend.RealtimeSearchEngine import SerpApiSearch, SummarizeText
from Backend.Safety import require_permission

ALLOW, CONFIRM, DISABLED = "allow", "confirm", "disabled"
LEVELS = (ALLOW, CONFIRM, DISABLED)


class ToolError(RuntimeError):
    """A step failed. The message is safe to show to the user."""


@dataclass(frozen=True)
class Param:
    type: type
    max_length: int = 200
    pattern: str = ""
    optional: bool = False


@dataclass
class Context:
    """What tools may use from the assistant. Set up by Assistant.py."""
    cancel: threading.Event
    generate: Callable[[str, dict], str]          # (prompt, step state)
    ask_documents: Callable[[str, dict], Any]     # (query, step state)


@dataclass(frozen=True)
class Result:
    text: str = ""          # output that later steps can use
    message: str = ""       # what happened, in words
    verified: bool = True   # False when the outcome cannot be checked
    path: str = ""


@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    level: str
    params: Dict[str, Param]
    run: Callable[[dict, Context, dict], Result]
    preview: Callable[[dict], str] = lambda args: ""
    # True = the user cannot switch off the confirmation
    locked: Callable[[dict], bool] = lambda args: False
    # State the approval depends on; if it changes, the approval is void
    fingerprint: Callable[[dict], str] = lambda args: ""
    prepare: Callable[[dict], dict] = lambda args: args
    external: bool = False  # an attempt may have had an effect even if it failed


# File helpers
_FILENAME = r"[\w][\w \-]{0,80}(\.[\w\-]+)*\.(txt|md)"
_RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10))}
OPENABLE = {".txt", ".md", ".png", ".jpg", ".jpeg"}


def folders() -> List[Path]:
    s = get_settings()
    return [s.content_dir.resolve(), s.images_dir.resolve()]


def find_file(name: str) -> Optional[Path]:
    """Find one of David's own files by name."""
    for folder in folders():
        path = (folder / name).resolve()
        if path.parent == folder and path.is_file():
            return path
    return None


def _own_file(raw: str) -> Path:
    path = Path(raw).resolve()
    if path.parent not in folders() or path.suffix.lower() not in OPENABLE:
        raise ToolError("I can only use files that I saved myself.")
    if not path.is_file():
        raise ToolError(f"{path.name} no longer exists.")
    return path


def _state(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "missing"


def _target(args) -> Path:
    if args["filename"].split(".")[0].strip().lower() in _RESERVED:
        raise ToolError("That file name is reserved by Windows.")
    return get_settings().content_dir.resolve() / args["filename"]


def _prepare_write(args):
    """Choose a free name unless the user asked to overwrite."""
    path, number = _target(args), 2
    if not args.get("overwrite"):
        while path.exists():
            path = path.with_name(f"{Path(args['filename']).stem}_{number}{path.suffix}")
            number += 1
    return {**args, "filename": path.name}


def _write(args, ctx, state):
    path, data = _target(args), args["content"].encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if args.get("overwrite"):
        require_permission("write_file", filename=args["filename"], overwrite=True)
        backup = path.read_bytes() if path.exists() else None
        try:
            path.write_bytes(data)
        except OSError:
            if backup is not None:
                path.write_bytes(backup)
            raise
    else:
        with path.open("xb") as f:  # fails rather than replacing a file
            f.write(data)
    if path.read_bytes() != data:
        raise ToolError(f"{path.name} does not contain the expected text.")
    return Result(message=f"Saved {path.parent.name}/{path.name}", path=str(path))


def _preview_write(args):
    path = _target(args)
    head = "OVERWRITE an existing file" if path.exists() else "Save a new file"
    return f"{head}\nPath: {path}\nContent: {len(args['content'])} characters\n---\n{args['content']}\n---"


def _delete(args, ctx, state):
    path = _own_file(args["path"])
    require_permission("delete_file", path=args["path"])
    path.unlink()
    if path.exists():
        raise ToolError(f"{path.name} could not be deleted.")
    return Result(message=f"Deleted {path.name}")


def _open(args, ctx, state):
    _own_file(args["path"])
    Automation.open_path(args["path"])
    return Result(message=f"Asked Windows to open {Path(args['path']).name}", verified=False)


# Other tools
def _launch(args, ctx, state):
    Automation.launch_app(args["name"])
    return Result(message=f"Started {args['name']}")


def _send(args, ctx, state):
    Automation.send_whatsapp(args["number"], args["message"])
    return Result(message=f"Handed the message for {args['contact']} to WhatsApp. "
                          "Please check there that it was sent", verified=False)


def _call(args, ctx, state):
    Automation.start_whatsapp_call(args["number"], args["video"], ctx.cancel)
    return Result(message=f"Pressed the call button for {args['contact']} in WhatsApp. "
                          "I can't confirm that it connected", verified=False)


def _image(args, ctx, state):
    try:
        path = next(iterate(lambda: iter([GenerateImages(args["prompt"])]), ctx.cancel, 150))
    except (OSError, RuntimeError) as e:
        raise ToolError("The image service did not return an image.") from e
    if not path.is_file() or not path.stat().st_size:
        raise ToolError("The image was not saved.")
    return Result(message=f"Saved {path.parent.name}/{path.name}", path=str(path))


def _search(args, ctx, state):
    if not get_settings().serp_api_key:
        raise ToolError("Web search needs SERP_API_KEY in your .env file.")
    if is_sensitive(args["query"]):
        raise ToolError("That search looks sensitive, so I did not send it.")
    text = next(iterate(lambda: iter([SerpApiSearch(args["query"])]), ctx.cancel, 15), "")
    if not text:
        raise ToolError("The web search returned nothing.")
    return Result(SummarizeText(text, 6) or text[:1000], "Searched the web")


def _ocr(args, ctx, state):
    try:
        text = next(iterate(lambda: iter([Ocr.read_text(args["path"])]), ctx.cancel, 300))
    except Ocr.OcrUnavailable as e:
        raise ToolError(str(e)) from e
    if not text:
        raise ToolError("No legible text was found in this image.")
    return Result(text, "Read the text in the image")


def _generate(args, ctx, state):
    return Result(ctx.generate(args["prompt"], state), "Wrote the text")


def _documents(args, ctx, state):
    try:
        text = ctx.ask_documents(args["query"], state)
    except CannotAnswer as e:
        raise ToolError(str(e)) from e
    return Result(text, "Answered from the selected documents")


def _clear_memories(args, ctx, state):
    Memory.clear()
    if Memory.everything():
        raise ToolError("The memories could not be deleted.")
    return Result(message="Deleted all saved memories")


_TEXT = 200_000
_PHONE = Param(str, 20, r"\+\d{8,15}")
always = lambda args: True

REGISTRY = {t.name: t for t in (
    # Read-only: no change on the computer and nothing sent on the user's behalf
    Tool("web_search", "Search the web", ALLOW, {"query": Param(str, 300)}, _search,
         lambda a: f"Search the web for: {a['query']}"),
    Tool("ask_documents", "Analyse documents", ALLOW, {"query": Param(str, 2000)}, _documents,
         lambda a: f"Answer from the selected documents: {a['query']}"),
    Tool("read_image", "Read image text", ALLOW, {"path": Param(str, 1000)}, _ocr,
         lambda a: f"Read the text in {a['path']}"),
    Tool("generate_text", "Write text", ALLOW, {"prompt": Param(str, 8000)}, _generate,
         lambda a: f"Ask the AI provider to write: {a['prompt']}"),
    # Creates new files only; the user may switch these to "allow"
    Tool("write_file", "Save a file", CONFIRM,
         {"filename": Param(str, 100, _FILENAME), "content": Param(str, _TEXT),
          "overwrite": Param(bool, optional=True)},
         _write, _preview_write, lambda a: bool(a.get("overwrite")),
         lambda a: _state(_target(a)), _prepare_write),
    Tool("generate_image", "Generate an image", CONFIRM, {"prompt": Param(str, 1000)}, _image,
         lambda a: "Generate an image and save it to "
                   f"{get_settings().images_dir}\nThis text is sent to pollinations.ai: {a['prompt']}"),
    # Always need confirmation
    Tool("open_file", "Open a file", CONFIRM, {"path": Param(str, 1000)}, _open,
         lambda a: f"Open this file in its default program\nPath: {a['path']}", always,
         lambda a: _state(_own_file(a["path"])), external=True),
    Tool("delete_file", "Delete a file", CONFIRM, {"path": Param(str, 1000)}, _delete,
         lambda a: f"PERMANENTLY DELETE this file\nPath: {a['path']}\n"
                   f"Size: {_own_file(a['path']).stat().st_size} bytes", always,
         lambda a: _state(_own_file(a["path"]))),
    Tool("launch_app", "Start an application", CONFIRM, {"name": Param(str, 100)}, _launch,
         lambda a: f"Start {a['name']}\nProgram: {Automation.apps().get(a['name'], 'not registered')}", always,
         lambda a: Automation.apps().get(a["name"], ""), external=True),
    Tool("send_message", "Send a WhatsApp message", CONFIRM,
         {"contact": Param(str, 100), "number": _PHONE, "message": Param(str, 4000)}, _send,
         lambda a: f"Send a WhatsApp message\nTo: {a['contact']} ({a['number']})\nMessage:\n---\n"
                   f"{a['message']}\n---", always, external=True),
    Tool("start_call", "Start a WhatsApp call", CONFIRM,
         {"contact": Param(str, 100), "number": _PHONE, "video": Param(bool)}, _call,
         lambda a: f"Start a WhatsApp {'video' if a['video'] else 'voice'} call\n"
                   f"To: {a['contact']} ({a['number']})", always, external=True),
    Tool("clear_memories", "Delete all memories", CONFIRM, {}, _clear_memories,
         lambda a: f"PERMANENTLY DELETE all {len(Memory.everything())} saved memories", always,
         lambda a: str([(m.id, m.text) for m in Memory.everything()])),
)}


def validate(tool: str, args: dict) -> dict:
    """Check a call against the registry. Unknown tools and arguments are refused."""
    if tool not in REGISTRY:
        raise ToolError("That tool is not registered.")
    params = REGISTRY[tool].params
    if set(args) - set(params):
        raise ToolError(f"{REGISTRY[tool].label}: unexpected argument.")
    for name, param in params.items():
        if name not in args:
            if param.optional:
                continue
            raise ToolError(f"{REGISTRY[tool].label}: {name} is missing.")
        value = args[name]
        if type(value) is not param.type:
            raise ToolError(f"{REGISTRY[tool].label}: {name} has the wrong type.")
        if param.type is str and (not value.strip() or len(value) > param.max_length or "\0" in value
                                  or (param.pattern and not re.fullmatch(param.pattern, value, re.I))):
            raise ToolError(f"{REGISTRY[tool].label}: {name} is not valid.")
    if tool == "launch_app" and args["name"] not in Automation.apps():
        raise ToolError(f"I can only start: {', '.join(sorted(Automation.apps()))}.")
    return dict(args)


def level(tool: str, args: Optional[dict] = None) -> str:
    """The permission level that applies to a call."""
    entry = REGISTRY[tool]
    chosen = get_settings().permissions.get(tool, entry.level)
    if chosen == ALLOW and entry.level != ALLOW and entry.locked(args or {}):
        return CONFIRM
    return chosen if chosen in LEVELS else CONFIRM
