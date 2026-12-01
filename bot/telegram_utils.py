from __future__ import annotations

import asyncio
from functools import wraps
from weakref import WeakValueDictionary


def chunks(text: str, n: int = 4000):
    """Split text within the limit, including emoji that use two UTF-16 code units."""
    while text:
        units = 0
        end = 0
        for char in text:
            size = 2 if ord(char) > 0xFFFF else 1
            if units + size > n:
                break
            units += size
            end += 1
        if end == 0:
            raise ValueError("Limite del messaggio troppo piccolo")
        cut = text.rfind("\n", 0, end) if end < len(text) else -1
        end = cut + 1 if cut > end // 2 else end
        yield text[:end]
        text = text[end:]


def serialized(callback):
    """Serialize each chat, allow concurrent chats, and ignore edits or updates without users."""
    @wraps(callback)
    async def wrapped(update, ctx):
        if not update.message or not update.effective_user or update.effective_user.is_bot:
            return
        locks = ctx.application.bot_data.setdefault("chat_locks", WeakValueDictionary())
        chat = update.effective_chat.id
        lock = locks.get(chat)
        if lock is None:
            lock = locks[chat] = asyncio.Lock()
        async with lock:
            return await callback(update, ctx)
    return wrapped
