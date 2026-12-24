"""Builds the bounded conversation context that is sent to AI providers."""
import re
from typing import Dict, List

from Backend.Config import get_settings

_REFERENCE = re.compile(
    r"\b(it|its|that|this|they|them|their|he|him|his|she|her|there|those|these|one)\b"
    r"|^\W*(and|what about|how about|why|more|also)\b", re.IGNORECASE)


def _exchanges(history: List[dict]) -> List[List[Dict[str, str]]]:
    """Group into [user, assistant] pairs, skipping failed or private exchanges."""
    result, question = [], None
    for message in history:
        if message.get("role") == "user":
            question = message
        elif question is not None:
            if question.get("context", True) and message.get("context", True):
                result.append([
                    {"role": m["role"], "content": m.get("context_text") or m.get("content", "")}
                    for m in (question, message)])
            question = None
    return result


def build_messages(history: List[dict], prompt: str) -> List[Dict[str, str]]:
    """Return the newest exchanges that fit the limits, followed by the prompt."""
    s = get_settings()
    chosen, count, chars = [], 0, 0
    for pair in reversed(_exchanges(history)):
        size = sum(len(m["content"]) for m in pair)
        if count + 2 > s.context_messages or chars + size > s.context_chars:
            break
        chosen.insert(0, pair)
        count, chars = count + 2, chars + size
    return [m for pair in chosen for m in pair] + [{"role": "user", "content": prompt}]


def search_query(messages: List[Dict[str, str]]) -> str:
    """Add the previous question when a short follow-up depends on it."""
    prompt = messages[-1]["content"]
    if len(messages) >= 3 and len(prompt.split()) <= 8 and _REFERENCE.search(prompt):
        return f"{messages[-3]['content'][:200]} {prompt}"
    return prompt
