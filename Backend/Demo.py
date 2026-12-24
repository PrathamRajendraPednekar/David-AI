"""Simulated responses for demo mode. Nothing here touches a network or device."""
import time

DEMO_LABEL = "[DEMO]"

_RESPONSES = {
    "document": "I would ask an AI provider to answer from these passages here. Nothing was sent.",
    "vision": "I would extract the text from your image here. No image was analysed.",
    "image": "I would generate an image from your description here. No image was created.",
    "content": "I would draft this document and save it as a text file here. No file was written.",
    "call": "I would ask to start a WhatsApp call here. No call was made.",
    "message": "I would ask to send a WhatsApp message here. Nothing was sent.",
    "chat": "I would send this question to an AI provider here. This is a canned reply, not a real answer.",
}


# Scripted answers for the starter prompts, so the demo shows formatting and code.
_CANNED = "This is a canned reply, not a real answer."
_SCRIPTED = (
    (("python", "code", "function", "script"), """Here is a small function that groups files by extension:

```python
from collections import defaultdict
from pathlib import Path

def group_files(folder: str) -> dict:
    groups = defaultdict(list)
    for path in Path(folder).iterdir():
        if path.is_file():
            groups[path.suffix or "none"].append(path.name)
    return dict(groups)  # {".pdf": ["report.pdf"], ...}
```

Call `group_files("C:/Reports")` to try it."""),
    (("plan", "week", "schedule", "study"), """A light plan with room for surprises:

| Day | Focus | Time |
|---|---|---|
| Monday | Outline the report | 2 h |
| Tuesday | Collect sources | 90 min |
| Thursday | First draft | 3 h |

**Tip:** keep Friday free for review."""),
    (("what can you do", "help", "introduce"), """I can help in five ways:

- **Answer questions** with Groq or Gemini
- **Read your documents** and cite the page
- **Do tasks**, after you approve each action
- **Create images** from a description
- **Remember** only what you ask me to"""),
)


def demo_response(intent: str, query: str = "") -> str:
    body = _RESPONSES[intent]
    words = query.lower()
    if intent == "chat":
        for keys, text in _SCRIPTED:
            if any(k in words for k in keys):
                body = f"{text}\n\n{_CANNED}"
                break
    return f"{DEMO_LABEL} Simulated response: {body}"


def demo_stream(intent: str, query: str = ""):
    """Yield the simulated response word by word."""
    for word in demo_response(intent, query).split(" "):
        yield word + " "
        time.sleep(0.02)
