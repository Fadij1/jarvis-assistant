"""Shared sliding-window and persistent SQLite memory with FTS5 history search, semantic vectors, project scopes, and daily summaries."""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

_KEY_CLEAN_RE = re.compile(r"[^a-z0-9_]+")
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _normalize_fact_key(raw_key: str) -> str:
    cleaned = _KEY_CLEAN_RE.sub("_", raw_key.strip().lower()).strip("_")
    return cleaned[:80]


def _normalize_project_name(raw_project: str | None) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "-", (raw_project or "").strip()).strip("-.")[:64]
    return "global" if clean.lower() in ("", "global", "general") else clean


def _fact_vector_id(key: str, project: str) -> str:
    return f"fact:{key}" if project == "global" else f"fact:{project.lower()}/{key}"


_USER_FACTS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS user_facts (
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'general',
        project TEXT NOT NULL COLLATE NOCASE DEFAULT 'global',
        updated_at REAL NOT NULL,
        PRIMARY KEY (project, key)
    );
"""


def _read_gemini_key() -> str:
    val = os.getenv("GEMINI_API_KEY", "").strip()
    if val and "your_" not in val.lower():
        return val
    env_file = _REPO_ROOT / ".env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if line.startswith("GEMINI_API_KEY="):
                cand = line.split("=", 1)[1].strip().strip('"').strip("'")
                if cand and "your_" not in cand.lower():
                    return cand
    return ""


def _embed_text_gemini(text: str) -> list[float] | None:
    """Compute a Gemini text embedding vector (returns None when offline or unconfigured)."""
    api_key = _read_gemini_key()
    clean = (text or "").strip()
    if not api_key or not clean:
        return None
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        for model_id in ("gemini-embedding-001", "text-embedding-004"):
            try:
                res = client.models.embed_content(model=model_id, contents=clean[:4000])
                embeddings = getattr(res, "embeddings", None) or []
                if embeddings and getattr(embeddings[0], "values", None):
                    return [float(x) for x in embeddings[0].values]
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        return None
    return None


def _cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 1e-8 else 0.0


class PersistentMemoryStore:
    """SQLite-backed long-term memory with project scopes, FTS5 conversation search, semantic recall, and daily summaries."""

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
            self._conn.execute(_USER_FACTS_SCHEMA)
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
            self._conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS conversation_fts USING fts5(
                    turn_id UNINDEXED,
                    user_text,
                    assistant_text,
                    source UNINDEXED,
                    tokenize = 'unicode61'
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_vectors (
                    item_id TEXT PRIMARY KEY,
                    item_type TEXT NOT NULL,
                    project TEXT NOT NULL DEFAULT 'global',
                    preview TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_summaries (
                    summary_date TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    highlights_json TEXT NOT NULL DEFAULT '[]',
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.execute("CREATE TABLE IF NOT EXISTS memory_state (name TEXT PRIMARY KEY, value TEXT NOT NULL);")
            self._backfill_conversation_fts()
        self._give_each_project_its_own_facts()

    def _give_each_project_its_own_facts(self) -> None:
        """Upgrade older databases, where a fact name could only exist once across all projects. Keeps every fact."""

        def _columns() -> dict[str, int]:
            return {r["name"]: int(r["pk"]) for r in self._conn.execute("PRAGMA table_info(user_facts);").fetchall()}

        if _columns().get("project"):
            return
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE;")
            cols = _columns()
            if cols.get("project"):
                return  # another JARVIS process upgraded it while we waited
            project_expr = "project" if "project" in cols else "'global'"
            self._conn.execute("ALTER TABLE user_facts RENAME TO user_facts_old;")
            self._conn.execute(_USER_FACTS_SCHEMA)
            self._conn.execute(
                "INSERT INTO user_facts (key, value, category, project, updated_at) "
                f"SELECT key, value, category, {project_expr}, updated_at FROM user_facts_old;"
            )
            self._conn.execute("DROP TABLE user_facts_old;")
            # Project facts are looked up under a new id; they are embedded again on the next search
            self._conn.execute("DELETE FROM memory_vectors WHERE item_type = 'fact' AND project <> 'global';")

    def _backfill_conversation_fts(self) -> None:
        indexed_cnt_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM conversation_fts;").fetchone()
        turns_cnt_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM conversation_turns;").fetchone()
        indexed_cnt = int(indexed_cnt_row["cnt"]) if indexed_cnt_row else 0
        turns_cnt = int(turns_cnt_row["cnt"]) if turns_cnt_row else 0
        if turns_cnt > indexed_cnt:
            rows = self._conn.execute(
                """
                SELECT id, user_text, assistant_text, source
                FROM conversation_turns
                WHERE CAST(id AS TEXT) NOT IN (SELECT turn_id FROM conversation_fts);
                """
            ).fetchall()
            for r in rows:
                self._conn.execute(
                    "INSERT INTO conversation_fts (turn_id, user_text, assistant_text, source) VALUES (?, ?, ?, ?);",
                    (str(r["id"]), r["user_text"], r["assistant_text"], r["source"]),
                )

    def _index_vector_if_possible(
        self,
        item_id: str,
        item_type: str,
        text: str,
        *,
        project: str = "global",
    ) -> None:
        if self.db_path is None:
            return
        vec = _embed_text_gemini(text)
        if not vec:
            return
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO memory_vectors (item_id, item_type, project, preview, embedding_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    project = excluded.project,
                    preview = excluded.preview,
                    embedding_json = excluded.embedding_json,
                    updated_at = excluded.updated_at;
                """,
                (item_id, item_type, project, text[:600], json.dumps(vec), round(time.time(), 3)),
            )

    def upsert_fact(
        self,
        key: str,
        value: str,
        category: str = "general",
        project: str | None = None,
        *,
        compute_embedding: bool = False,
    ) -> bool:
        """Insert or update a durable user fact (scoped to global or a specific project).

        Without a project, a fact that already exists is updated where it is; a new one is global.
        """
        norm_key = _normalize_fact_key(key)
        clean_val = str(value).strip()
        clean_cat = _normalize_fact_key(category or "general") or "general"
        if not norm_key or not clean_val:
            return False
        if project and project.strip():
            clean_proj = _normalize_project_name(project)
        else:
            clean_proj = self._find_fact_project(norm_key) or "global"
        now = round(time.time(), 3)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO user_facts (key, value, category, project, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project, key) DO UPDATE SET
                    value = excluded.value,
                    category = excluded.category,
                    updated_at = excluded.updated_at;
                """,
                (norm_key, clean_val, clean_cat, clean_proj, now),
            )
            # The old embedding describes the old value
            self._conn.execute(
                "DELETE FROM memory_vectors WHERE item_id = ?;", (_fact_vector_id(norm_key, clean_proj),)
            )
        if compute_embedding:
            self._index_vector_if_possible(
                _fact_vector_id(norm_key, clean_proj),
                "fact",
                f"[{clean_proj}/{clean_cat}] {norm_key}: {clean_val}",
                project=clean_proj,
            )
        return True

    def _find_fact_project(self, norm_key: str) -> str | None:
        """Where a fact named without its project lives: global first, else the only project that has it."""
        with self._lock:
            rows = self._conn.execute("SELECT project FROM user_facts WHERE key = ?;", (norm_key,)).fetchall()
        projects = [str(r["project"]) for r in rows]
        if "global" in projects:
            return "global"
        return projects[0] if len(projects) == 1 else None

    def upsert_facts(self, items: Sequence[Any]) -> int:
        """Persist a batch of fact dicts or objects with key/value/category/project attributes."""
        count = 0
        for item in items:
            if isinstance(item, dict):
                key = str(item.get("key", ""))
                val = str(item.get("value", ""))
                cat = str(item.get("category", "general"))
                proj = str(item.get("project") or "")
            else:
                key = str(getattr(item, "key", ""))
                val = str(getattr(item, "value", ""))
                cat = str(getattr(item, "category", "general"))
                proj = str(getattr(item, "project", None) or "")
            if self.upsert_fact(key, val, category=cat, project=proj):
                count += 1
        return count

    def delete_fact(self, key: str, project: str | None = None) -> bool:
        """Remove one fact by key, "project/key", or key and project. Returns True if it was deleted.

        A bare key that exists in several projects deletes nothing, because it isn't clear which one is meant.
        """
        if not (project and project.strip()) and "/" in key:
            project, key = key.split("/", 1)
        norm_key = _normalize_fact_key(key)
        if not norm_key:
            return False
        scope = _normalize_project_name(project) if project and project.strip() else self._find_fact_project(norm_key)
        if scope is None:
            return False
        with self._lock, self._conn:
            cursor = self._conn.execute("DELETE FROM user_facts WHERE key = ? AND project = ?;", (norm_key, scope))
            self._conn.execute("DELETE FROM memory_vectors WHERE item_id = ?;", (_fact_vector_id(norm_key, scope),))
            return cursor.rowcount > 0

    def delete_facts(self, keys: Sequence[str]) -> int:
        """Remove multiple persistent facts by key. Returns number deleted."""
        deleted = 0
        for key in keys:
            if self.delete_fact(str(key)):
                deleted += 1
        return deleted

    def get_all_facts(self, project: str | None = None) -> list[dict[str, Any]]:
        """Return stored persistent user facts (optionally filtered by project), sorted by project, category, key."""
        with self._lock:
            if project and project.strip() and project.strip().lower() != "all":
                norm_proj = _normalize_project_name(project)
                rows = self._conn.execute(
                    "SELECT key, value, category, project, updated_at FROM user_facts WHERE project = ? ORDER BY category ASC, key ASC;",
                    (norm_proj,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT key, value, category, project, updated_at FROM user_facts ORDER BY project ASC, category ASC, key ASC;"
                ).fetchall()
        return [
            {
                "key": row["key"],
                "value": row["value"],
                "category": row["category"],
                "project": row["project"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def get_projects(self) -> list[str]:
        """Return distinct memory project scopes present in user_facts."""
        with self._lock:
            rows = self._conn.execute("SELECT DISTINCT project FROM user_facts ORDER BY project ASC;").fetchall()
        projects = [str(r["project"]) for r in rows if r["project"]]
        if "global" not in projects:
            projects.insert(0, "global")
        return projects

    def fact_count(self) -> int:
        """Return count of stored persistent user facts."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM user_facts;").fetchone()
        return int(row["cnt"]) if row is not None else 0

    def format_facts_for_prompt(self, project: str | None = None) -> str:
        """Format persistent SQLite facts as concise English lines for the system prompt."""
        facts = self.get_all_facts(project=project)
        if not facts:
            return ""
        lines: list[str] = []
        for f in facts:
            proj = f.get("project", "global")
            prefix = f"[{f['category']}]" if proj == "global" else f"[{proj}/{f['category']}]"
            lines.append(f"- {prefix} {f['key']}: {f['value']}")
        return "\n".join(lines)

    def clear_facts(self) -> None:
        """Delete all stored persistent user facts."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM user_facts;")
            self._conn.execute("DELETE FROM memory_vectors WHERE item_type = 'fact';")

    def append_turn(
        self,
        user_text: str,
        assistant_text: str,
        *,
        source: str = "voice",
        timestamp: float | None = None,
    ) -> None:
        """Append a conversation turn to SQLite conversation_turns and FTS5 index."""
        ts = round(timestamp if timestamp is not None else time.time(), 3)
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO conversation_turns (user_text, assistant_text, source, timestamp)
                VALUES (?, ?, ?, ?);
                """,
                (user_text, assistant_text, source, ts),
            )
            turn_id = cur.lastrowid
            if turn_id is not None:
                self._conn.execute(
                    "INSERT INTO conversation_fts (turn_id, user_text, assistant_text, source) VALUES (?, ?, ?, ?);",
                    (str(turn_id), user_text, assistant_text, source),
                )

    def start_new_conversation(self) -> None:
        """Mark where a new conversation begins. Older turns stay saved and searchable."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO memory_state (name, value)
                SELECT 'conversation_start_id', CAST(COALESCE(MAX(id), 0) AS TEXT) FROM conversation_turns;
                """
            )

    def get_current_conversation(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return up to `limit` recent turns, going back no further than the last start_new_conversation()."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM memory_state WHERE name = 'conversation_start_id';"
            ).fetchone()
        return self.get_recent_turns(limit, after_id=int(row["value"]) if row else 0)

    def get_recent_turns(self, limit: int = 20, *, after_id: int = 0) -> list[dict[str, Any]]:
        """Return up to `limit` most recent turns in chronological order."""
        safe_limit = max(1, int(limit))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT user_text, assistant_text, source, timestamp
                FROM conversation_turns
                WHERE id > ?
                ORDER BY id DESC
                LIMIT ?;
                """,
                (after_id, safe_limit),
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

    def search_conversations(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Full-text search across stored conversation history via SQLite FTS5."""
        clean = (query or "").strip()
        if not clean:
            return []
        tokens = [
            f'"{tok}"'
            for tok in "".join(ch if ch.isalnum() or ch in ("_", "-") else " " for ch in clean).split()
            if len(tok) >= 2
        ]
        if not tokens:
            return []
        fts_query = " OR ".join(tokens)
        safe_limit = max(1, min(30, int(limit)))
        try:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT t.id, t.user_text, t.assistant_text, t.source, t.timestamp,
                           bm25(conversation_fts) AS rank
                    FROM conversation_fts f
                    JOIN conversation_turns t ON t.id = CAST(f.turn_id AS INTEGER)
                    WHERE conversation_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?;
                    """,
                    (fts_query, safe_limit),
                ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [
            {
                "id": int(r["id"]),
                "user": r["user_text"],
                "assistant": r["assistant_text"],
                "source": r["source"],
                "timestamp": r["timestamp"],
                "local_time": dt.datetime.fromtimestamp(float(r["timestamp"])).strftime("%Y-%m-%d %H:%M"),
            }
            for r in rows
        ]

    def ensure_fact_embeddings(self, max_to_embed: int = 25) -> int:
        """Backfill Gemini vector embeddings for stored user facts that are not yet embedded."""
        if self.db_path is None:
            return 0
        with self._lock:
            existing_ids = {
                str(r["item_id"])
                for r in self._conn.execute("SELECT item_id FROM memory_vectors WHERE item_type = 'fact';").fetchall()
            }
        facts = self.get_all_facts()
        embedded = 0
        for f in facts:
            item_id = _fact_vector_id(f["key"], f["project"])
            if item_id in existing_ids:
                continue
            self._index_vector_if_possible(
                item_id,
                "fact",
                f"[{f['project']}/{f['category']}] {f['key']}: {f['value']}",
                project=f["project"],
            )
            embedded += 1
            if embedded >= max_to_embed:
                break
        return embedded

    def semantic_search(
        self,
        query: str,
        *,
        project: str | None = None,
        include_conversations: bool = True,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Hybrid semantic search (Gemini embeddings cosine similarity + FTS5/token matching) across facts and conversation history."""
        clean = (query or "").strip()
        if not clean:
            return {"query": clean, "mode": "empty", "facts": [], "conversations": []}

        safe_limit = max(1, min(20, int(limit)))
        facts = self.get_all_facts(project=project if project and project.lower() != "all" else None)

        query_vec = _embed_text_gemini(clean) if self.db_path is not None else None
        mode = "keyword_fts5"
        scored_facts: list[tuple[float, dict[str, Any]]] = []

        if query_vec is not None:
            self.ensure_fact_embeddings(max_to_embed=15)
            with self._lock:
                vec_rows = {
                    str(r["item_id"]): json.loads(r["embedding_json"])
                    for r in self._conn.execute(
                        "SELECT item_id, embedding_json FROM memory_vectors WHERE item_type = 'fact';"
                    ).fetchall()
                }
            if vec_rows:
                mode = "hybrid_gemini_embeddings"
            q_tokens = set(re.findall(r"[a-z0-9_]+", clean.lower()))
            for f in facts:
                vec = vec_rows.get(_fact_vector_id(f["key"], f["project"]))
                sim = _cosine_similarity(query_vec, vec) if vec else 0.0
                text_tokens = set(
                    re.findall(r"[a-z0-9_]+", f"{f['key']} {f['value']} {f['category']} {f['project']}".lower())
                )
                overlap = (len(q_tokens & text_tokens) / max(1, len(q_tokens))) * 0.25 if q_tokens else 0.0
                score = sim + overlap
                if score > 0.25:
                    entry = dict(f)
                    entry["score"] = round(score, 4)
                    scored_facts.append((score, entry))
        else:
            q_tokens = set(re.findall(r"[a-z0-9_]+", clean.lower()))
            for f in facts:
                hay = f"{f['key']} {f['value']} {f['category']} {f['project']}".lower()
                text_tokens = set(re.findall(r"[a-z0-9_]+", hay))
                hits = len(q_tokens & text_tokens)
                if clean.lower() in hay:
                    hits += 2
                if hits > 0:
                    entry = dict(f)
                    entry["score"] = float(hits)
                    scored_facts.append((float(hits), entry))

        scored_facts.sort(key=lambda pair: pair[0], reverse=True)
        matched_facts = [item for _, item in scored_facts[:safe_limit]]
        conv_hits = self.search_conversations(clean, limit=safe_limit) if include_conversations else []
        return {
            "query": clean,
            "mode": mode,
            "facts": matched_facts,
            "conversations": conv_hits,
        }

    def list_turns_for_date(self, date_str: str | None = None) -> tuple[str, list[dict[str, Any]]]:
        """Return (YYYY-MM-DD, turns) for a given local date (defaults to today)."""
        target_day = dt.date.fromisoformat(date_str.strip()) if date_str and date_str.strip() else dt.date.today()
        start_dt = dt.datetime.combine(target_day, dt.time.min)
        end_dt = start_dt + dt.timedelta(days=1)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT user_text, assistant_text, source, timestamp
                FROM conversation_turns
                WHERE timestamp >= ? AND timestamp < ?
                ORDER BY timestamp ASC;
                """,
                (start_dt.timestamp(), end_dt.timestamp()),
            ).fetchall()
        turns = [
            {
                "user": r["user_text"],
                "assistant": r["assistant_text"],
                "source": r["source"],
                "timestamp": r["timestamp"],
                "time_str": dt.datetime.fromtimestamp(float(r["timestamp"])).strftime("%H:%M"),
            }
            for r in rows
        ]
        return target_day.isoformat(), turns

    def get_daily_summary(self, date_str: str | None = None) -> dict[str, Any] | None:
        iso_day = date_str.strip() if date_str and date_str.strip() else dt.date.today().isoformat()
        with self._lock:
            row = self._conn.execute(
                "SELECT summary_date, summary, highlights_json, turn_count, updated_at FROM daily_summaries WHERE summary_date = ?;",
                (iso_day,),
            ).fetchone()
        if row is None:
            return None
        return {
            "date": row["summary_date"],
            "summary": row["summary"],
            "highlights": json.loads(row["highlights_json"] or "[]"),
            "turn_count": int(row["turn_count"]),
            "updated_at": row["updated_at"],
        }

    def list_daily_summaries(self, limit: int = 14) -> list[dict[str, Any]]:
        safe_limit = max(1, min(60, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                "SELECT summary_date, summary, highlights_json, turn_count, updated_at FROM daily_summaries ORDER BY summary_date DESC LIMIT ?;",
                (safe_limit,),
            ).fetchall()
        return [
            {
                "date": r["summary_date"],
                "summary": r["summary"],
                "highlights": json.loads(r["highlights_json"] or "[]"),
                "turn_count": int(r["turn_count"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def generate_daily_summary(self, date_str: str | None = None, *, force_refresh: bool = True) -> dict[str, Any]:
        """Compile, persist, and return a daily activity summary for `date_str` (YYYY-MM-DD)."""
        iso_day, turns = self.list_turns_for_date(date_str)
        existing = self.get_daily_summary(iso_day)
        if not force_refresh and existing is not None and existing["turn_count"] == len(turns):
            return existing

        if not turns:
            summary_text = f"No JARVIS conversations or automated tool turns were recorded on {iso_day}."
            highlights: list[str] = []
        else:
            highlights = [f"[{t['time_str']}] {t['user'][:110]}" for t in turns[-8:]]
            summary_text = (
                f"On {iso_day}, JARVIS handled {len(turns)} interaction(s) across sources "
                f"({', '.join(sorted({t['source'] for t in turns}))}). "
                f"Recent requests included: {'; '.join(t['user'][:70] for t in turns[-4:])}."
            )
            transcript_lines = "\n".join(
                f"[{t['time_str']} | {t['source']}] User: {t['user'][:240]} | JARVIS: {t['assistant'][:240]}"
                for t in turns[-30:]
            )
            digest_prompt = (
                f"Summarize the user's laptop and assistant activity on {iso_day} in 3-5 concise bullet points "
                f"(apps used, projects worked on, tasks completed, and open reminders/follow-ups).\n\n{transcript_lines}"
            )
            ai_txt = ""
            api_key = _read_gemini_key()
            if api_key:
                try:
                    from google import genai

                    client = genai.Client(api_key=api_key)
                    resp = client.models.generate_content(model="gemini-2.5-flash", contents=digest_prompt)
                    ai_txt = (getattr(resp, "text", None) or "").strip()
                except Exception:  # noqa: BLE001
                    ai_txt = ""
            if not ai_txt:
                try:
                    from openai import OpenAI
                    from backend.config import get_settings, is_secret_configured

                    cfg = get_settings()
                    for key, base_url, mod in (
                        (cfg.GROQ_API_KEY, cfg.GROQ_BASE_URL, cfg.GROQ_MODEL),
                        (cfg.OPENROUTER_API_KEY, cfg.OPENROUTER_BASE_URL, cfg.OPENROUTER_MODEL),
                    ):
                        if not is_secret_configured(key):
                            continue
                        try:
                            cli = OpenAI(api_key=key, base_url=base_url, timeout=15.0)
                            comp = cli.chat.completions.create(
                                model=mod,
                                messages=[{"role": "user", "content": digest_prompt}],
                                temperature=0.2,
                                max_tokens=400,
                            )
                            cand = (comp.choices[0].message.content or "").strip()
                            if cand:
                                ai_txt = cand
                                break
                        except Exception:  # noqa: BLE001
                            continue
                except Exception:  # noqa: BLE001
                    pass
            if ai_txt:
                summary_text = ai_txt

        now = round(time.time(), 3)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO daily_summaries (summary_date, summary, highlights_json, turn_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(summary_date) DO UPDATE SET
                    summary = excluded.summary,
                    highlights_json = excluded.highlights_json,
                    turn_count = excluded.turn_count,
                    updated_at = excluded.updated_at;
                """,
                (iso_day, summary_text, json.dumps(highlights), len(turns), now),
            )
        return {
            "date": iso_day,
            "summary": summary_text,
            "highlights": highlights,
            "turn_count": len(turns),
            "updated_at": now,
        }

    def total_turns_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM conversation_turns;").fetchone()
        return int(row["cnt"]) if row else 0

    def clear_turns(self) -> None:
        """Permanently delete ALL saved conversations. To just start afresh, use start_new_conversation()."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM conversation_turns;")
            self._conn.execute("DELETE FROM conversation_fts;")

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
        """Start a new conversation. Saved history and facts are kept."""
        self._turns.clear()
        if self.store is not None:
            try:
                self.store.start_new_conversation()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not save where the new conversation starts: %s", exc)
        self._save()

    def _load(self) -> None:
        if self.store is not None:
            try:
                for item in self.store.get_current_conversation(self.max_turns):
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
