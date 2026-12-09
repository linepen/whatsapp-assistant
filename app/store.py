"""SQLite storage: the numbered daily task list, chat log and a few flags.

Numbers are fixed for a day (1, 2, 3 ...), the same way the daily list works today,
so "done 5" always means the same task until midnight.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,              -- YYYY-MM-DD in the owner's time zone
    number INTEGER NOT NULL,        -- fixed number within the day
    text TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    source TEXT NOT NULL DEFAULT 'bot',   -- bot | feed | sheet
    sheet_row INTEGER,              -- row in the Daily Sync sheet, if any
    done INTEGER NOT NULL DEFAULT 0,
    done_at TEXT,
    created_at TEXT NOT NULL,
    announced INTEGER NOT NULL DEFAULT 0,       -- new task already sent to owner
    done_announced INTEGER NOT NULL DEFAULT 0,  -- completion already sent to owner
    UNIQUE(day, number)
);
CREATE TABLE IF NOT EXISTS chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,     -- user | assistant
    text TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_messages (
    wamid TEXT PRIMARY KEY,
    at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    # ---------- helpers ----------
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # ---------- tasks ----------
    def tasks_for(self, day: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM tasks WHERE day=? ORDER BY number", (day,))

    def get_task(self, day: str, number: int) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM tasks WHERE day=? AND number=?", (day, number))
        return rows[0] if rows else None

    def next_number(self, day: str) -> int:
        rows = self._all("SELECT COALESCE(MAX(number),0)+1 AS n FROM tasks WHERE day=?", (day,))
        return int(rows[0]["n"])

    def add_task(
        self,
        day: str,
        text: str,
        now: datetime,
        category: str = "General",
        source: str = "bot",
        sheet_row: int | None = None,
        number: int | None = None,
        done: bool = False,
        announced: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            n = number if number is not None else self.next_number(day)
            self._exec(
                "INSERT INTO tasks(day, number, text, category, source, sheet_row, done, done_at,"
                " created_at, announced, done_announced) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    day, n, text.strip(), category or "General", source, sheet_row,
                    1 if done else 0, now.isoformat() if done else None, now.isoformat(),
                    1 if announced else 0, 1 if (done and announced) else 0,
                ),
            )
            return self.get_task(day, n)  # type: ignore[return-value]

    def set_done(self, day: str, number: int, done: bool, now: datetime, announced: bool) -> dict | None:
        task = self.get_task(day, number)
        if not task:
            return None
        self._exec(
            "UPDATE tasks SET done=?, done_at=?, done_announced=? WHERE day=? AND number=?",
            (1 if done else 0, now.isoformat() if done else None, 1 if announced else 0, day, number),
        )
        return self.get_task(day, number)

    def update_task(self, day: str, number: int, **fields: Any) -> None:
        allowed = {"text", "category", "sheet_row", "source"}
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not sets:
            return
        cols = ", ".join(f"{k}=?" for k in sets)
        self._exec(f"UPDATE tasks SET {cols} WHERE day=? AND number=?", (*sets.values(), day, number))

    def mark_announced(self, ids: list[int]) -> None:
        for i in ids:
            self._exec("UPDATE tasks SET announced=1, done_announced=done WHERE id=?", (i,))

    def find_open_by_text(self, day: str, query: str) -> list[dict[str, Any]]:
        q = f"%{query.strip().lower()}%"
        return self._all(
            "SELECT * FROM tasks WHERE day=? AND done=0 AND lower(text) LIKE ? ORDER BY number", (day, q)
        )

    def carry_over_open(self, from_day: str, to_day: str, now: datetime) -> int:
        """Copy yesterday's open tasks into today's list (new numbers)."""
        if self.tasks_for(to_day):
            return 0
        count = 0
        for t in self.tasks_for(from_day):
            if not t["done"]:
                self.add_task(to_day, t["text"], now, t["category"], t["source"], t["sheet_row"], announced=True)
                count += 1
        return count

    # ---------- chat log ----------
    def log_chat(self, role: str, text: str, now: datetime) -> None:
        self._exec("INSERT INTO chat(role, text, at) VALUES (?,?,?)", (role, text, now.isoformat()))
        self._exec("DELETE FROM chat WHERE id NOT IN (SELECT id FROM chat ORDER BY id DESC LIMIT 200)")

    def recent_chat(self, limit: int = 12) -> list[dict[str, Any]]:
        rows = self._all("SELECT role, text, at FROM chat ORDER BY id DESC LIMIT ?", (limit,))
        return list(reversed(rows))

    # ---------- key/value ----------
    def get(self, key: str, default: Any = None) -> Any:
        rows = self._all("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set(self, key: str, value: Any) -> None:
        self._exec(
            "INSERT INTO kv(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    # ---------- webhook de-duplication ----------
    def first_time_seen(self, wamid: str, now: datetime) -> bool:
        try:
            self._exec("INSERT INTO seen_messages(wamid, at) VALUES (?,?)", (wamid, now.isoformat()))
            return True
        except sqlite3.IntegrityError:
            return False
