from __future__ import annotations

import sqlite3
from pathlib import Path


class Store:
    """Storico chat, chat di gruppo (amici) e preferenze, per chat."""

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER, role TEXT, content TEXT);
            CREATE INDEX IF NOT EXISTS ix_chat ON messages(chat_id, id);
            CREATE TABLE IF NOT EXISTS prefs(chat_id INTEGER PRIMARY KEY, model TEXT);
            CREATE TABLE IF NOT EXISTS gmessages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER, speaker TEXT, content TEXT);
            CREATE INDEX IF NOT EXISTS ix_gchat ON gmessages(chat_id, id);
            CREATE TABLE IF NOT EXISTS kv(
                chat_id INTEGER, key TEXT, value TEXT, PRIMARY KEY(chat_id, key));
            """
        )

    # --- chat singola ---
    def add(self, chat_id: int, role: str, content: str) -> None:
        self.db.execute("INSERT INTO messages(chat_id, role, content) VALUES (?,?,?)", (chat_id, role, content))
        self.db.commit()

    def history(self, chat_id: int, n: int) -> list[dict]:
        rows = self.db.execute(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, n)
        ).fetchall()
        return [{"role": r, "content": c} for r, c in reversed(rows)]

    def drop_last(self, chat_id: int) -> None:
        self.db.execute(
            "DELETE FROM messages WHERE id=(SELECT MAX(id) FROM messages WHERE chat_id=?)", (chat_id,)
        )
        self.db.commit()

    def clear(self, chat_id: int) -> None:
        self.db.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
        self.db.execute("DELETE FROM gmessages WHERE chat_id=?", (chat_id,))
        self.db.commit()

    def get_model(self, chat_id: int) -> str | None:
        row = self.db.execute("SELECT model FROM prefs WHERE chat_id=?", (chat_id,)).fetchone()
        return row[0] if row else None

    def set_model(self, chat_id: int, model: str | None) -> None:
        self.db.execute(
            "INSERT INTO prefs(chat_id, model) VALUES (?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET model=excluded.model",
            (chat_id, model),
        )
        self.db.commit()

    # --- chat di gruppo (amici) ---
    def g_add(self, chat_id: int, speaker: str, content: str) -> None:
        self.db.execute("INSERT INTO gmessages(chat_id, speaker, content) VALUES (?,?,?)", (chat_id, speaker, content))
        self.db.commit()

    def g_history(self, chat_id: int, n: int) -> list[tuple[str, str]]:
        rows = self.db.execute(
            "SELECT speaker, content FROM gmessages WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, n)
        ).fetchall()
        return list(reversed(rows))

    # --- preferenze generiche ---
    def get_pref(self, chat_id: int, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM kv WHERE chat_id=? AND key=?", (chat_id, key)).fetchone()
        return row[0] if row else None

    def set_pref(self, chat_id: int, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO kv(chat_id, key, value) VALUES (?,?,?) "
            "ON CONFLICT(chat_id, key) DO UPDATE SET value=excluded.value",
            (chat_id, key, value),
        )
        self.db.commit()
