"""Shared sliding-window and persistent SQLite memory across HUD, voice, and Telegram."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_KEY_CLEAN_RE = re.compile(r"[^a-z0-9_]+")


def _normalize_fact_key(raw_key: str) -> str:
    cleaned = _KEY_CLEAN_RE.sub("_", raw_key.strip().lower()).strip("_")
    return cleaned[:80]


class PersistentMemoryStore:
    """SQLite-backed long-term memory for durable user facts and conversation logs."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        if db_path is not None:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            target = str(db_path)
        else:
            target = ":memory:"

        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            if db_path is not None:
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_text TEXT NOT NULL,
                    assistant_text TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'voice',
                    timestamp REAL NOT NULL
                );
                """
            )

    def upsert_fact(self, key: str, value: str, category: str = "general") -> bool:
        """Insert or update a durable user fact. Returns True if persisted."""
        norm_key = _normalize_fact_key(key)
        clean_val = str(value).strip()
        clean_cat = _normalize_fact_key(category or "general") or "general"
        if not norm_key or not clean_val:
            return False
        now = round(time.time(), 3)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO user_facts (key, value, category, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    category = excluded.category,
                    updated_at = excluded.updated_at;
                """,
                (norm_key, clean_val, clean_cat, now),
            )
        return True

    def upsert_facts(self, items: Sequence[Any]) -> int:
        """Persist a batch of fact dicts or objects with key/value/category attributes."""
        count = 0
        for item in items:
            if isinstance(item, dict):
                key = str(item.get("key", ""))
                val = str(item.get("value", ""))
                cat = str(item.get("category", "general"))
            else:
                key = str(getattr(item, "key", ""))
                val = str(getattr(item, "value", ""))
                cat = str(getattr(item, "category", "general"))
            if self.upsert_fact(key, val, category=cat):
                count += 1
        return count

    def delete_fact(self, key: str) -> bool:
        """Remove a stored persistent fact by key. Returns True if a row was deleted."""
        norm_key = _normalize_fact_key(key)
        if not norm_key:
            return False
        with self._lock, self._conn:
            cursor = self._conn.execute("DELETE FROM user_facts WHERE key = ?;", (norm_key,))
            return cursor.rowcount > 0

    def delete_facts(self, keys: Sequence[str]) -> int:
        """Remove multiple persistent facts by key. Returns number deleted."""
        deleted = 0
        for key in keys:
            if self.delete_fact(str(key)):
                deleted += 1
        return deleted

    def get_all_facts(self) -> list[dict[str, Any]]:
        """Return all stored persistent user facts sorted by category and key."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value, category, updated_at FROM user_facts ORDER BY category ASC, key ASC;"
            ).fetchall()
        return [
            {
                "key": row["key"],
                "value": row["value"],
                "category": row["category"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def fact_count(self) -> int:
        """Return count of stored persistent user facts."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM user_facts;").fetchone()
        return int(row["cnt"]) if row is not None else 0

    def format_facts_for_prompt(self) -> str:
        """Format persistent SQLite facts as concise English lines for the system prompt."""
        facts = self.get_all_facts()
        if not facts:
            return ""
        return "\n".join(f"- [{f['category']}] {f['key']}: {f['value']}" for f in facts)

    def clear_facts(self) -> None:
        """Delete all stored persistent user facts."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM user_facts;")

    def append_turn(
        self,
        user_text: str,
        assistant_text: str,
        *,
        source: str = "voice",
        timestamp: float | None = None,
    ) -> None:
        """Append a conversation turn to the SQLite conversation_turns log."""
        ts = round(timestamp if timestamp is not None else time.time(), 3)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO conversation_turns (user_text, assistant_text, source, timestamp)
                VALUES (?, ?, ?, ?);
                """,
                (user_text, assistant_text, source, ts),
            )

    def get_recent_turns(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return up to `limit` most recent turns in chronological order."""
        safe_limit = max(1, int(limit))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT user_text, assistant_text, source, timestamp
                FROM conversation_turns
                ORDER BY id DESC
                LIMIT ?;
                """,
                (safe_limit,),
            ).fetchall()
        return [
            {
                "user": row["user_text"],
                "assistant": row["assistant_text"],
                "source": row["source"],
                "timestamp": row["timestamp"],
            }
            for row in reversed(rows)
        ]

    def clear_turns(self) -> None:
        """Delete short-term conversation_turns rows while preserving user_facts."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM conversation_turns;")

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()


class ConversationMemory:
    """Maintains a bounded sliding window of English user/assistant conversation turns."""

    def __init__(
        self,
        max_turns: int = 20,
        persist_path: Path | None = None,
        store: PersistentMemoryStore | None = None,
    ) -> None:
        self.max_turns = max(1, int(max_turns))
        self.persist_path = persist_path
        self.store = store
        self._turns: deque[dict[str, Any]] = deque(maxlen=self.max_turns)
        self._load()

    @property
    def turns(self) -> list[dict[str, Any]]:
        """Return a snapshot list of stored conversation exchanges."""
        return list(self._turns)

    def add_exchange(
        self,
        user_text: str,
        assistant_text: str,
        *,
        source: str = "voice",
    ) -> None:
        """Record a completed user -> assistant exchange."""
        u_clean = user_text.strip()
        a_clean = assistant_text.strip()
        if not u_clean and not a_clean:
            return
        ts = round(time.time(), 3)
        self._turns.append(
            {
                "user": u_clean,
                "assistant": a_clean,
                "source": source,
                "timestamp": ts,
            }
        )
        if self.store is not None:
            try:
                self.store.append_turn(u_clean, a_clean, source=source, timestamp=ts)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed appending conversation turn to SQLite store: %s", exc)
        self._save()

    def build_messages(self, system_prompt: str, current_user_text: str) -> list[dict[str, Any]]:
        """Build an OpenAI-compatible message list including system prompt, history, and current turn."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for item in self._turns:
            if item.get("user"):
                messages.append({"role": "user", "content": item["user"]})
            if item.get("assistant"):
                messages.append({"role": "assistant", "content": item["assistant"]})
        messages.append({"role": "user", "content": current_user_text.strip()})
        return messages

    def clear(self) -> None:
        """Clear short-term sliding-window conversation history (preserves persistent user facts)."""
        self._turns.clear()
        if self.store is not None:
            try:
                self.store.clear_turns()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed clearing SQLite conversation turns: %s", exc)
        self._save()

    def _load(self) -> None:
        if self.store is not None:
            try:
                for item in self.store.get_recent_turns(self.max_turns):
                    self._turns.append(item)
                if self._turns:
                    return
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed loading turns from SQLite store: %s", exc)

        if self.persist_path is None or not self.persist_path.is_file():
            return
        try:
            data = json.loads(self.persist_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for item in data[-self.max_turns :]:
                    if isinstance(item, dict) and "user" in item and "assistant" in item:
                        self._turns.append(item)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed loading conversation memory from %s: %s", self.persist_path, exc)

    def _save(self) -> None:
        if self.persist_path is None:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            self.persist_path.write_text(
                json.dumps(list(self._turns), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed saving conversation memory to %s: %s", self.persist_path, exc)
