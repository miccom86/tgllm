"""Bound context without truncating the current message or the system prompt."""
from __future__ import annotations


class ContextTooLong(ValueError):
    pass


def bounded_messages(messages: list[dict], max_chars: int) -> list[dict]:
    system = [m for m in messages if m["role"] == "system"]
    history = [m for m in messages if m["role"] != "system"]
    budget = max_chars - sum(len(m["content"]) for m in system)
    if not history or len(history[-1]["content"]) > budget:
        raise ContextTooLong("Message is too long. Shorten it and try again.")
    chosen = []
    for message in reversed(history):
        size = len(message["content"])
        if size > budget:
            break
        chosen.append(message)
        budget -= size
    chosen.reverse()
    while chosen and chosen[0]["role"] != "user":
        chosen.pop(0)
    if not chosen:
        raise ContextTooLong("Message is too long. Shorten it and try again.")
    return system + chosen
