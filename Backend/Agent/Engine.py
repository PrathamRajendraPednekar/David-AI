"""Runs a plan step by step, pausing for approval before each guarded action."""
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from Backend import Safety
from Backend.Agent import History, Tools
from Backend.Agent.Planner import Output, Plan, Step
from Backend.Agent.Tools import CONFIRM, DISABLED, REGISTRY, Context, Result, ToolError
from Backend.Config import get_settings
from Backend.Demo import DEMO_LABEL
from Backend.EventBus import bus
from Backend.Logger import get_logger
from Backend.ModelRouter import AIUnavailable, Cancelled, PermissionNeeded

log = get_logger("agent")


@dataclass
class Task:
    title: str
    steps: List[Step]
    simulated: bool = False
    status: str = "running"  # running, waiting, done, failed, rejected, cancelled, interrupted
    index: int = 0
    results: List[Result] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @classmethod
    def from_plan(cls, plan: Plan) -> "Task":
        return cls(plan.title, plan.steps, simulated=get_settings().demo_mode)

    @property
    def step(self) -> Step:
        return self.steps[self.index]


def _save(task: "Task") -> None:
    """Record the task's state and show it in the interface."""
    History.save(task)
    bus.publish("task", {
        "id": task.id, "title": task.title, "status": task.status, "simulated": task.simulated,
        "steps": [{"tool": s.tool, "label": REGISTRY[s.tool].label if s.tool in REGISTRY else s.tool,
                   "status": s.status, "message": s.message, "optional": s.optional}
                  for s in task.steps]})


class ApprovalNeeded(Exception):
    """The current step waits for the user."""

    def __init__(self, text: str, digest: str):
        super().__init__()
        self.text, self.digest = text, digest


class ProviderPermission(Exception):
    """Base for exceptions that ask whether content may go to a provider."""


class StepFailed(Exception):
    """The step failed and the steps after it were not run. Safe to show to the user."""


def digest(tool: str, args: dict, state: str = "") -> str:
    data = json.dumps([tool, args, state], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _arguments(task: Task) -> dict:
    """Fill in earlier results and validate, immediately before use."""
    step = task.step
    args = {k: getattr(task.results[v.step], v.field) if isinstance(v, Output) else v
            for k, v in step.args.items()}
    return Tools.validate(step.tool, REGISTRY[step.tool].prepare(Tools.validate(step.tool, args)))


def _approval(task: Task, args: dict, current: str, changed: bool) -> ApprovalNeeded:
    tool = REGISTRY[task.step.tool]
    lines = [DEMO_LABEL + " Simulated: nothing will really happen."] if task.simulated else []
    if len(task.steps) > 1:
        lines.append(f"Step {task.index + 1} of {len(task.steps)}: {tool.label}")
    if changed:
        lines.append("The details changed after you approved, so please check them again.")
    done = History.last_done(digest(task.step.tool, args)) if tool.external else None
    if done:
        lines.append(f"Warning: you already did exactly this on {time.strftime('%d %B at %H:%M', time.localtime(done))}.")
    lines += [tool.preview(args), "", "Not done yet. Reply \"approve\", \"reject\" or \"cancel task\"."]
    return ApprovalNeeded("\n".join(lines), current)


def run(task: Task, ctx: Context, approved: str = "",
        on_step: Optional[Callable[[Task, Result], None]] = None,
        on_status: Optional[Callable[[str], None]] = None) -> None:
    """Continue a task. `approved` is the digest the user agreed to; it covers one step."""
    while task.index < len(task.steps):
        step, tool = task.step, REGISTRY.get(task.step.tool)
        if ctx.cancel.is_set():
            raise Cancelled()
        try:
            if tool is None:
                raise ToolError("That tool is not registered.")
            args = _arguments(task)
            level = Tools.level(tool.name, args)
            if level == DISABLED:
                raise ToolError(f"\"{tool.label}\" is disabled in your permission settings.")
            if level == CONFIRM:
                try:
                    current = digest(tool.name, args, tool.fingerprint(args))
                except ToolError:
                    if not task.simulated:
                        raise
                    current = digest(tool.name, args)
                if approved != current:
                    _set(task, "waiting", "waiting")
                    raise _approval(task, args, current, bool(approved))
            approved = ""  # an approval is used once
            _set(task, "running", "running")
            if on_status:
                on_status(f"Step {task.index + 1}/{len(task.steps)}: {tool.label} ...")
            result = _execute(task, tool, args, ctx)
        except (ApprovalNeeded, ProviderPermission, PermissionNeeded):
            step.status = task.status = "waiting"
            _save(task)
            raise
        except Cancelled:
            raise
        except (ToolError, AIUnavailable) as e:
            raise _fail(task, str(e)) from e
        except Safety.ActionBlocked as e:
            raise _fail(task, "The action did not match your approval, so it was blocked.") from e
        except Exception as e:
            log.error("Step %s failed: %s", step.tool, type(e).__name__)
            detail = str(e) if tool and tool.external and type(e) is RuntimeError else "an unexpected error occurred"
            text = f"{tool.label if tool else 'Step'} failed: {detail}."
            if tool and tool.external:
                text += " It may have partly happened, so please check before trying again."
            raise _fail(task, text) from e
        step.message = result.message
        task.results.append(result)
        _set(task, "running", "done" if result.verified else "unverified")
        task.index += 1
        if on_step:
            on_step(task, result)
    task.status = "done"
    _save(task)


def _execute(task: Task, tool, args: dict, ctx: Context) -> Result:
    if task.simulated and tool.name == "web_search":
        return Result(f"{DEMO_LABEL} Simulated search results. Nothing was searched online.",
                      f"{DEMO_LABEL} Simulated: search the web")
    if task.simulated and tool.level == CONFIRM:
        path = str(get_settings().content_dir / args["filename"]) if tool.name == "write_file" else ""
        return Result(message=f"{DEMO_LABEL} Simulated: {tool.label.lower()}", path=path)
    if tool.external:
        # Recorded first: a crash during the action must not look like it never ran.
        History.record_action(digest(tool.name, args))
    with Safety.approved(tool.name, args):
        return tool.run(args, ctx, task.step.state)


def _set(task: Task, status: str, step_status: str) -> None:
    task.status, task.step.status = status, step_status
    _save(task)


def _fail(task: Task, text: str) -> StepFailed:
    _set(task, "failed", "failed")
    left = len(task.steps) - task.index - 1
    if left and not task.steps[task.index + 1].optional or left > 1:
        text += f" The remaining {left} step(s) were not run."
    return StepFailed(text)


def reject(task: Task) -> bool:
    """Skip the waiting step. Returns True if the task still counts as complete."""
    complete = task.step.optional
    for step in task.steps[task.index:]:
        step.status = "skipped"
    task.status = "done" if complete else "rejected"
    _save(task)
    return complete


def cancel(task: Task) -> None:
    for step in task.steps[task.index:]:
        step.status = "skipped"
    task.status = "cancelled"
    _save(task)


def report(task: Task) -> str:
    marks = {"done": "✓", "unverified": "?", "failed": "✗", "skipped": "–"}
    lines = [f"{marks.get(s.status, '·')} {s.message or REGISTRY[s.tool].label}"
             + (" (skipped)" if s.status == "skipped" else "") for s in task.steps]
    return "\n".join([f"{DEMO_LABEL + ' ' if task.simulated else ''}{task.title}: {task.status}", *lines])
