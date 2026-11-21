"""Proactive planner: SQLite calendar events, prioritized tasks, goals, conflicts, auto-rescheduling, routines, and notifications."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from backend.brain.memory import PersistentMemoryStore
from backend.brain.research_engine import llm_generate_with_fallback
from backend.config import REPO_ROOT, get_settings

_PLANNER_DB_PATH = REPO_ROOT / "backend" / "data" / "planner.db"

_PRIORITY_RANK = {"critical": 0, "urgent": 0, "high": 1, "medium": 2, "normal": 2, "low": 3}


class ProactivePlannerStore:
    """SQLite store managing events, meetings, tasks/todos, goals, routines, and notifications."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or _PLANNER_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS calendar_events (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '',
                    attendees TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL DEFAULT 'event',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'medium',
                    due_date TEXT NOT NULL DEFAULT '',
                    due_time TEXT NOT NULL DEFAULT '',
                    estimated_minutes INTEGER NOT NULL DEFAULT 30,
                    category TEXT NOT NULL DEFAULT 'general',
                    goal_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS goals (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    target_date TEXT NOT NULL DEFAULT '',
                    progress_percent INTEGER NOT NULL DEFAULT 0,
                    milestones_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS routines (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    trigger_time TEXT NOT NULL DEFAULT '08:30',
                    days TEXT NOT NULL DEFAULT 'daily',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    auto_approved INTEGER NOT NULL DEFAULT 0,
                    last_run_date TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'proactive',
                    read INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                """
            )

    # ---- Calendar Events & Meetings ----

    def add_event(
        self,
        title: str,
        event_date: str,
        start_time: str,
        end_time: str = "",
        *,
        location: str = "",
        attendees: str = "",
        event_type: str = "event",
        notes: str = "",
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()
        if not clean_title or not event_date.strip() or not start_time.strip():
            return {"status": "ERROR", "error": "Provide title, event_date (YYYY-MM-DD), and start_time (HH:MM)."}
        if not end_time.strip():
            try:
                st_dt = dt.datetime.strptime(start_time.strip()[:5], "%H:%M")
                end_time = (st_dt + dt.timedelta(hours=1)).strftime("%H:%M")
            except ValueError:
                end_time = start_time.strip()
        ev_id = f"ev_{uuid.uuid4().hex[:8]}"
        now = round(time.time(), 3)
        conflicts = self.detect_conflicts(event_date.strip(), start_time.strip()[:5], end_time.strip()[:5])
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO calendar_events (id, title, event_date, start_time, end_time, location, attendees, event_type, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (ev_id, clean_title, event_date.strip(), start_time.strip()[:5], end_time.strip()[:5], location.strip(), attendees.strip(), event_type.strip(), notes.strip(), now),
            )
        return {
            "status": "SUCCESS",
            "event_id": ev_id,
            "title": clean_title,
            "event_date": event_date.strip(),
            "start_time": start_time.strip()[:5],
            "end_time": end_time.strip()[:5],
            "conflicts": conflicts,
        }

    def list_events(self, start_date: str = "", end_date: str = "") -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_date.strip():
            clauses.append("event_date >= ?")
            params.append(start_date.strip())
        if end_date.strip():
            clauses.append("event_date <= ?")
            params.append(end_date.strip())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM calendar_events {where_sql} ORDER BY event_date ASC, start_time ASC;",
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_event(self, event_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM calendar_events WHERE id = ?;", (event_id.strip(),))
            return cur.rowcount > 0

    def detect_conflicts(self, target_date: str, start_hhmm: str = "", end_hhmm: str = "") -> list[dict[str, Any]]:
        """Detect overlapping calendar events or scheduled tasks on target_date."""
        day_events = self.list_events(target_date, target_date)
        overlaps: list[dict[str, Any]] = []
        if start_hhmm and end_hhmm:
            for ev in day_events:
                if max(start_hhmm, ev["start_time"]) < min(end_hhmm, ev["end_time"]):
                    overlaps.append({"event_a": "new_item", "event_b": ev["title"], "window": f"{ev['start_time']}-{ev['end_time']}"})
            return overlaps

        for i in range(len(day_events)):
            for j in range(i + 1, len(day_events)):
                a, b = day_events[i], day_events[j]
                if max(a["start_time"], b["start_time"]) < min(a["end_time"], b["end_time"]):
                    overlaps.append(
                        {
                            "event_a": a["title"],
                            "event_b": b["title"],
                            "window_a": f"{a['start_time']}-{a['end_time']}",
                            "window_b": f"{b['start_time']}-{b['end_time']}",
                        }
                    )
        return overlaps

    # ---- Tasks, Priorities & Rescheduling ----

    def add_task(
        self,
        title: str,
        *,
        priority: str = "medium",
        due_date: str = "",
        due_time: str = "",
        estimated_minutes: int = 30,
        category: str = "general",
        goal_id: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean:
            return {"status": "ERROR", "error": "Task title must not be empty."}
        tid = f"tsk_{uuid.uuid4().hex[:8]}"
        now = round(time.time(), 3)
        prio = priority.strip().lower() if priority.strip().lower() in _PRIORITY_RANK else "medium"
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO tasks (id, title, priority, due_date, due_time, estimated_minutes, category, goal_id, status, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?);
                """,
                (tid, clean, prio, due_date.strip(), due_time.strip(), max(5, int(estimated_minutes)), category.strip(), goal_id.strip(), notes.strip(), now, now),
            )
        return {"status": "SUCCESS", "task_id": tid, "title": clean, "priority": prio, "due_date": due_date.strip()}

    def update_task(self, task_id: str, *, status: str = "", priority: str = "", due_date: str = "", due_time: str = "") -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id.strip(),)).fetchone()
        if row is None:
            return {"status": "ERROR", "error": f"Task '{task_id}' not found."}
        new_status = status.strip().lower() or row["status"]
        new_prio = priority.strip().lower() or row["priority"]
        new_due = due_date.strip() if due_date.strip() else row["due_date"]
        new_time = due_time.strip() if due_time.strip() else row["due_time"]
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tasks SET status = ?, priority = ?, due_date = ?, due_time = ?, updated_at = ? WHERE id = ?;",
                (new_status, new_prio, new_due, new_time, round(time.time(), 3), task_id.strip()),
            )
        return {"status": "SUCCESS", "task_id": task_id, "status_now": new_status, "priority": new_prio, "due_date": new_due}

    def list_tasks(self, *, status_filter: str = "all") -> list[dict[str, Any]]:
        with self._lock:
            if status_filter and status_filter != "all":
                rows = self._conn.execute("SELECT * FROM tasks WHERE status = ?;", (status_filter,)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM tasks;").fetchall()
        items = [dict(r) for r in rows]
        items.sort(key=lambda t: (0 if t["status"] == "pending" else 1, _PRIORITY_RANK.get(t["priority"], 2), t["due_date"] or "9999"))
        return items

    def reschedule_unfinished_tasks(self, from_date: str = "", to_date: str = "", reason: str = "") -> dict[str, Any]:
        """Automatically move unfinished or overdue tasks to the next available target date."""
        today_iso = dt.date.today().isoformat()
        target_iso = to_date.strip() or (dt.date.today() + dt.timedelta(days=1)).isoformat()
        src_cutoff = from_date.strip() or today_iso
        pending = self.list_tasks(status_filter="pending")
        moved: list[dict[str, str]] = []
        for t in pending:
            d = t.get("due_date") or ""
            if (not d) or (d <= src_cutoff):
                self.update_task(t["id"], due_date=target_iso)
                moved.append({"id": t["id"], "title": t["title"], "old_date": d or "unscheduled", "new_date": target_iso})
        if moved:
            self.push_notification(
                "Tasks Automatically Rescheduled",
                f"Moved {len(moved)} unfinished task(s) to {target_iso}" + (f" ({reason})" if reason else "."),
                category="schedule",
            )
        return {"status": "SUCCESS", "moved_count": len(moved), "target_date": target_iso, "moved": moved}

    # ---- Goals ----

    def upsert_goal(self, title: str, *, target_date: str = "", progress_percent: int = 0, milestones: list[str] | None = None, goal_id: str = "") -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean:
            return {"status": "ERROR", "error": "Goal title must not be empty."}
        gid = goal_id.strip() or f"goal_{uuid.uuid4().hex[:8]}"
        pct = max(0, min(100, int(progress_percent)))
        status = "completed" if pct >= 100 else "active"
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO goals (id, title, target_date, progress_percent, milestones_json, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    target_date = excluded.target_date,
                    progress_percent = excluded.progress_percent,
                    milestones_json = excluded.milestones_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at;
                """,
                (gid, clean, target_date.strip(), pct, json.dumps(milestones or []), status, round(time.time(), 3)),
            )
        return {"status": "SUCCESS", "goal_id": gid, "title": clean, "progress_percent": pct, "goal_status": status}

    def list_goals(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM goals ORDER BY status ASC, progress_percent DESC;").fetchall()
        return [{**dict(r), "milestones": json.loads(r["milestones_json"] or "[]")} for r in rows]

    # ---- Routines ----

    def save_routine(
        self,
        name: str,
        steps: list[str],
        *,
        trigger_time: str = "08:30",
        days: str = "daily",
        auto_approved: bool = False,
    ) -> dict[str, Any]:
        clean = (name or "").strip()
        if not clean or not steps:
            return {"status": "ERROR", "error": "Provide routine name and non-empty steps list."}
        rid = f"rtn_{uuid.uuid4().hex[:8]}"
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO routines (id, name, trigger_time, days, steps_json, auto_approved, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    trigger_time = excluded.trigger_time,
                    days = excluded.days,
                    steps_json = excluded.steps_json,
                    auto_approved = excluded.auto_approved;
                """,
                (rid, clean, trigger_time.strip(), days.strip(), json.dumps([str(s) for s in steps]), 1 if auto_approved else 0, round(time.time(), 3)),
            )
        return {"status": "SUCCESS", "name": clean, "trigger_time": trigger_time.strip(), "auto_approved": auto_approved, "steps": steps}

    def list_routines(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM routines ORDER BY trigger_time ASC;").fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "trigger_time": r["trigger_time"],
                "days": r["days"],
                "steps": json.loads(r["steps_json"] or "[]"),
                "auto_approved": bool(r["auto_approved"]),
                "last_run_date": r["last_run_date"],
            }
            for r in rows
        ]

    def mark_routine_ran(self, routine_id: str, date_iso: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE routines SET last_run_date = ? WHERE id = ?;", (date_iso, routine_id))

    # ---- Notifications ----

    def push_notification(self, title: str, message: str, *, category: str = "proactive") -> dict[str, Any]:
        nid = f"ntf_{uuid.uuid4().hex[:8]}"
        now = round(time.time(), 3)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO notifications (id, title, message, category, read, created_at) VALUES (?, ?, ?, ?, 0, ?);",
                (nid, title.strip(), message.strip(), category.strip(), now),
            )
        return {"id": nid, "title": title.strip(), "message": message.strip(), "category": category.strip(), "read": False, "created_at": now}

    def list_notifications(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT ?;", (max(1, min(100, int(limit))),)).fetchall()
        return [{**dict(r), "read": bool(r["read"])} for r in rows]

    def unread_notifications_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM notifications WHERE read = 0;").fetchone()
        return int(row["cnt"]) if row else 0

    def mark_notifications_read(self, notification_id: str = "") -> int:
        with self._lock, self._conn:
            if notification_id.strip():
                cur = self._conn.execute("UPDATE notifications SET read = 1 WHERE id = ?;", (notification_id.strip(),))
            else:
                cur = self._conn.execute("UPDATE notifications SET read = 1 WHERE read = 0;")
            return cur.rowcount

    # ---- Daily/Weekly Plan & Insights ----

    async def build_schedule_plan(self, horizon: str = "daily", target_date: str = "") -> dict[str, Any]:
        """Build a conflict-free daily or weekly schedule from events, tasks, goals, and Study With Martin."""
        from backend.mcp_client.custom_servers import system_mcp

        base_date = dt.date.fromisoformat(target_date.strip()) if target_date.strip() else dt.date.today()
        days_cnt = 7 if "week" in (horizon or "").lower() else 1
        end_date = base_date + dt.timedelta(days=days_cnt - 1)
        events = self.list_events(base_date.isoformat(), end_date.isoformat())
        pending_tasks = self.list_tasks(status_filter="pending")
        goals = self.list_goals()
        study_today = system_mcp.study_get_schedule(0)

        plan_text, model_used = await llm_generate_with_fallback(
            f"Create an actionable, time-blocked {horizon} plan starting {base_date.isoformat()}.\n"
            f"Events: {json.dumps(events[:20])}\n"
            f"Prioritized Tasks: {json.dumps(pending_tasks[:15])}\n"
            f"Active Goals: {json.dumps(goals[:8])}\n"
            f"Study With Martin: {json.dumps(study_today.get('classes', []) + study_today.get('pending_tasks', [])[:5])}\n"
            "Identify any scheduling conflicts or overdue unfinished work cleanly."
        )
        conflicts = self.detect_conflicts(base_date.isoformat())
        return {
            "status": "SUCCESS",
            "horizon": horizon,
            "start_date": base_date.isoformat(),
            "end_date": end_date.isoformat(),
            "events": events,
            "pending_tasks": pending_tasks,
            "goals": goals,
            "conflicts": conflicts,
            "plan": plan_text or "Compiled events, prioritized tasks, and Study With Martin schedule.",
            "model_used": model_used,
        }

    async def analyze_routine_and_suggest_improvements(self) -> dict[str, Any]:
        """Analyze recent conversation turns, task completion rates, and routines to suggest workflow improvements."""
        mem = PersistentMemoryStore(db_path=get_settings().MEMORY_DB_PATH)
        try:
            recent = mem.get_recent_turns(30)
        finally:
            mem.close()
        tasks = self.list_tasks()
        routines = self.list_routines()
        overdue = [t for t in tasks if t["status"] == "pending" and t["due_date"] and t["due_date"] < dt.date.today().isoformat()]
        insights, model_used = await llm_generate_with_fallback(
            f"Analyze Martin's recent assistant interactions, pending/overdue tasks, and routines.\n"
            f"Suggest 3 concrete workflow or habit improvements and any automation routine he should save.\n"
            f"Recent turns: {json.dumps([t['user'][:120] for t in recent[-15:]])}\n"
            f"Overdue tasks: {json.dumps([t['title'] for t in overdue[:10]])}\n"
            f"Saved routines: {json.dumps(routines)}"
        )
        return {
            "status": "SUCCESS",
            "recent_turn_count": len(recent),
            "overdue_count": len(overdue),
            "routines_count": len(routines),
            "suggestions": insights or f"Found {len(overdue)} overdue task(s) ready to reschedule.",
            "model_used": model_used,
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
