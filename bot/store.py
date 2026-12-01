from __future__ import annotations

import sqlite3
from pathlib import Path


class Store:
    """Store conversation history, friends-mode history, and preferences per chat."""

    def __init__(self, path: str, max_messages: int = 200):
        if max_messages < 1:
            raise ValueError("max_messages deve essere maggiore di zero")
        self.max_messages = max_messages
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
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

    # --- Single-model chat ---
    def add(self, chat_id: int, role: str, content: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO messages(chat_id, role, content) VALUES (?,?,?)", (chat_id, role, content))
            self._prune("messages", chat_id)

    def _prune(self, table: str, chat_id: int) -> None:
        # The table name is an internal constant, never input from Telegram.
        self.db.execute(
            f"DELETE FROM {table} WHERE chat_id=? AND id NOT IN "
            f"(SELECT id FROM {table} WHERE chat_id=? ORDER BY id DESC LIMIT ?)",
            (chat_id, chat_id, self.max_messages),
        )

    def close(self) -> None:
        self.db.close()

    def add_exchange(self, chat_id: int, question: str, answer: str) -> None:
        with self.db:
            self.db.executemany(
                "INSERT INTO messages(chat_id, role, content) VALUES (?,?,?)",
                [(chat_id, "user", question), (chat_id, "assistant", answer)],
            )
            self._prune("messages", chat_id)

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

    # --- Friends-mode chat ---
    def g_add(self, chat_id: int, speaker: str, content: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO gmessages(chat_id, speaker, content) VALUES (?,?,?)", (chat_id, speaker, content))
            self._prune("gmessages", chat_id)

    def g_history(self, chat_id: int, n: int) -> list[tuple[str, str]]:
        rows = self.db.execute(
            "SELECT speaker, content FROM gmessages WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, n)
        ).fetchall()
        return list(reversed(rows))

    # --- General preferences ---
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
