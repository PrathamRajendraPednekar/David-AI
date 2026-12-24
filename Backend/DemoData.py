"""Sample content for demo mode. Written once, only to Data/demo, and labelled as sample data."""
import json
import time
from datetime import datetime, timedelta, timezone

from Backend import ChatStore, Memory
from Backend.Agent import History
from Backend.Agent.Engine import Task
from Backend.Agent.Planner import Step
from Backend.Config import get_settings
from Backend.Demo import demo_response
from Backend.Documents import Store
from Backend.Documents.Extract import DocumentError
from Backend.Logger import get_logger

log = get_logger("demo")

_DOCUMENTS = {
    "Sample - Travel policy.txt": """Travel policy (fictional sample document)

Bookings
Book flights at least 14 days before departure. Economy class applies to flights under six hours.

Expenses
Hotel costs are covered up to 140 euros per night. Meals are covered up to 45 euros per day.
Submit receipts within 30 days of the trip. Refunds are paid within 10 working days.

Remote work
Employees may work from another country for up to 20 days per year with approval from their manager.
""",
    "Sample - Solar energy notes.txt": """Solar energy notes (fictional sample document)

How panels work
Photovoltaic cells turn sunlight into direct current. An inverter converts it to alternating current.

Efficiency
Most home panels convert between 18 and 23 percent of sunlight. Heat lowers their output slightly.

Storage
Batteries store surplus energy for the evening. A typical home battery holds about 10 kilowatt hours.
""",
}
_MEMORIES = ("I prefer short answers", "My favorite travel destination is Lisbon", "I work in product design")
_TASKS = (
    ("Write essay", "done", (("generate_text", "done"), ("write_file", "done"), ("open_file", "skipped"))),
    ("Send a message to alex", "rejected", (("send_message", "skipped"),)),
    ("Search the web", "done", (("web_search", "done"),)),
)
_CHATS = ("Write a Python function that groups files", "Plan my week")


def seed() -> None:
    s = get_settings()
    marker = s.data_dir / "sample_data.json"
    if not s.demo_mode or marker.exists():
        return
    try:
        samples = s.data_dir / "samples"
        samples.mkdir(parents=True, exist_ok=True)
        for name, text in _DOCUMENTS.items():
            (samples / name).write_text(text, encoding="utf-8")
            Store.add(samples / name)
        for text in _MEMORIES:
            Memory.save(text)
        for title, status, steps in _TASKS:
            task = Task(title, [Step(tool, {}, status=state) for tool, state in steps],
                        simulated=True, status=status)
            History.save(task)
        folder = s.data_dir / "conversations"
        folder.mkdir(parents=True, exist_ok=True)
        for days, query in enumerate(_CHATS, 1):
            stamp = str(int(time.time()) - days * 86400)
            (folder / f"{stamp}.json").write_text(json.dumps({
                "id": stamp, "title": f"Sample: {query}",
                "date": (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),
                "messages": [{"role": "user", "content": query},
                             {"role": "assistant", "kind": "chat",
                              "content": demo_response("chat", query)}]}), encoding="utf-8")
        marker.write_text(json.dumps({"created": int(time.time())}), encoding="utf-8")
    except (OSError, DocumentError, Memory.MemoryRefused) as e:
        log.warning("Sample data is incomplete: %s", type(e).__name__)
