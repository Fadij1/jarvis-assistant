"""Custom FastMCP server for Proactive Planning, Calendar, Todos, Goals, Routines, Notifications, and Study Assistant."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from backend.brain.planner_engine import ProactivePlannerStore
from backend.brain.study_engine import StudyAssistantStore
from backend.config import get_settings

mcp = FastMCP("planner-and-study")


def _open_planner() -> ProactivePlannerStore:
    return ProactivePlannerStore()


def _open_study() -> StudyAssistantStore:
    return StudyAssistantStore()


# ---- Calendar, Meetings, Tasks, Goals, Routines & Proactive Assistant ----

@mcp.tool()
def planner_add_event(
    title: str,
    event_date: str,
    start_time: str,
    end_time: str = "",
    location: str = "",
    attendees: str = "",
    event_type: str = "meeting",
) -> dict[str, Any]:
    """Schedule a local calendar event or meeting (YYYY-MM-DD, HH:MM) and check for scheduling conflicts."""
    store = _open_planner()
    try:
        return store.add_event(
            title,
            event_date,
            start_time,
            end_time,
            location=location,
            attendees=attendees,
            event_type=event_type,
        )
    finally:
        store.close()


@mcp.tool()
def planner_list_events(start_date: str = "", end_date: str = "") -> dict[str, Any]:
    """List upcoming scheduled events and meetings (optionally filtered by YYYY-MM-DD range)."""
    store = _open_planner()
    try:
        events = store.list_events(start_date, end_date)
        return {"status": "SUCCESS", "count": len(events), "events": events}
    finally:
        store.close()


@mcp.tool()
def planner_manage_todo(
    action: str,
    title: str = "",
    task_id: str = "",
    priority: str = "medium",
    due_date: str = "",
    status: str = "",
    estimated_minutes: int = 30,
) -> dict[str, Any]:
    """Manage prioritized to-do tasks. Actions: add, list, complete, update, reschedule_unfinished."""
    act = (action or "list").strip().lower()
    store = _open_planner()
    try:
        if act == "add":
            return store.add_task(title, priority=priority, due_date=due_date, estimated_minutes=estimated_minutes)
        if act == "complete":
            return store.update_task(task_id, status="completed")
        if act == "update":
            return store.update_task(task_id, status=status, priority=priority, due_date=due_date)
        if act == "reschedule_unfinished":
            return store.reschedule_unfinished_tasks(from_date=due_date, reason="User requested plan adjustment")
        tasks = store.list_tasks(status_filter=status or "all")
        return {"status": "SUCCESS", "count": len(tasks), "tasks": tasks}
    finally:
        store.close()


@mcp.tool()
def planner_manage_goal(
    action: str = "list",
    title: str = "",
    goal_id: str = "",
    target_date: str = "",
    progress_percent: int = 0,
    milestones: list[str] | None = None,
) -> dict[str, Any]:
    """Track personal or academic goals and milestone progress. Actions: list, upsert."""
    store = _open_planner()
    try:
        if (action or "list").strip().lower() == "upsert":
            return store.upsert_goal(title, target_date=target_date, progress_percent=progress_percent, milestones=milestones, goal_id=goal_id)
        goals = store.list_goals()
        return {"status": "SUCCESS", "count": len(goals), "goals": goals}
    finally:
        store.close()


@mcp.tool()
async def planner_schedule_and_conflicts(horizon: str = "daily", target_date: str = "") -> dict[str, Any]:
    """Plan a conflict-free daily or weekly schedule and detect overlapping events or unfinished deadlines."""
    store = _open_planner()
    try:
        return await store.build_schedule_plan(horizon=horizon, target_date=target_date)
    finally:
        store.close()


@mcp.tool()
async def planner_reschedule_plan(reason: str = "Plans changed", to_date: str = "") -> dict[str, Any]:
    """Automatically reschedule unfinished or overdue tasks cleanly to the next open day."""
    store = _open_planner()
    try:
        return store.reschedule_unfinished_tasks(to_date=to_date, reason=reason)
    finally:
        store.close()


@mcp.tool()
async def planner_briefing(period: str = "auto") -> dict[str, Any]:
    """Prepare a proactive morning or evening briefing covering events, prioritized tasks, unfinished work, Study With Martin, and weather."""
    from backend.mcp_client.custom_servers import system_mcp

    now = dt.datetime.now()
    resolved_period = ("morning" if now.hour < 15 else "evening") if period == "auto" else period.lower()
    base = await system_mcp.system_get_morning_briefing("")
    store = _open_planner()
    try:
        today_iso = dt.date.today().isoformat()
        events = store.list_events(today_iso, today_iso)
        pending = store.list_tasks(status_filter="pending")
        goals = store.list_goals()
        conflicts = store.detect_conflicts(today_iso)
        unread = store.unread_notifications_count()
        return {
            "status": "SUCCESS",
            "period": resolved_period,
            "local_time": base.get("local_time"),
            "weather": base.get("weather"),
            "study_with_martin": base.get("study_with_martin"),
            "events_today": events,
            "pending_tasks": pending[:10],
            "goals": goals[:6],
            "conflicts": conflicts,
            "unread_notifications": unread,
        }
    finally:
        store.close()


@mcp.tool()
def planner_manage_routine(
    action: str = "list",
    name: str = "",
    steps: list[str] | None = None,
    trigger_time: str = "08:30",
    days: str = "daily",
    auto_approved: bool = False,
) -> dict[str, Any]:
    """Save, approve, or list automated daily routines (which run automatically when auto_approved=True)."""
    store = _open_planner()
    try:
        if (action or "list").strip().lower() == "save":
            return store.save_routine(name, steps or [], trigger_time=trigger_time, days=days, auto_approved=auto_approved)
        routines = store.list_routines()
        return {"status": "SUCCESS", "count": len(routines), "routines": routines}
    finally:
        store.close()


@mcp.tool()
async def planner_suggest_improvements() -> dict[str, Any]:
    """Analyze user routines, overdue tasks, and recent patterns to identify bottlenecks and suggest workflow improvements."""
    store = _open_planner()
    try:
        return await store.analyze_routine_and_suggest_improvements()
    finally:
        store.close()


@mcp.tool()
def planner_notifications(action: str = "list", title: str = "", message: str = "", category: str = "proactive") -> dict[str, Any]:
    """Read, send, or mark read notifications in the JARVIS Notifications Center (actions: list, send, mark_read)."""
    act = (action or "list").strip().lower()
    store = _open_planner()
    try:
        if act == "send":
            ntf = store.push_notification(title or "JARVIS Notification", message, category=category)
            return {"status": "SUCCESS", "notification": ntf}
        if act == "mark_read":
            cnt = store.mark_notifications_read()
            return {"status": "SUCCESS", "marked_read": cnt}
        items = store.list_notifications(30)
        return {"status": "SUCCESS", "unread_count": store.unread_notifications_count(), "notifications": items}
    finally:
        store.close()


# ---- Personal Knowledge & University Study Assistant ----

@mcp.tool()
async def study_import_lecture(file_path: str, course_name: str = "", lecture_title: str = "") -> dict[str, Any]:
    """Import a university lecture (PDF, PPTX, DOCX, TXT), generate key takeaways, and index it for search."""
    p = Path(file_path).expanduser().resolve()
    allowed = get_settings().ALLOWLISTED_FOLDERS
    if not any(p == Path(r).expanduser().resolve() or p.is_relative_to(Path(r).expanduser().resolve()) for r in allowed):
        return {"status": "ERROR", "error": f"Path '{p}' is outside configured ALLOWLISTED_FOLDERS."}
    store = _open_study()
    try:
        return await store.import_lecture(str(p), course_name=course_name, lecture_title=lecture_title)
    finally:
        store.close()


@mcp.tool()
def study_search_lectures(query: str, course_name: str = "") -> dict[str, Any]:
    """Search across all imported university lectures and indexed study files."""
    store = _open_study()
    try:
        return store.search_lectures(query, course_name=course_name)
    finally:
        store.close()


@mcp.tool()
async def study_summarize_course(course_name: str) -> dict[str, Any]:
    """Synthesize a structured course summary across imported lectures and course materials."""
    store = _open_study()
    try:
        return await store.summarize_course(course_name)
    finally:
        store.close()


@mcp.tool()
async def study_generate_quiz(topic_or_course: str, num_questions: int = 5, mode: str = "quiz") -> dict[str, Any]:
    """Generate a study quiz or full practice exam ('quiz' or 'practice_exam') from course materials."""
    store = _open_study()
    try:
        return await store.generate_quiz_or_exam(topic_or_course, num_questions=num_questions, mode=mode)
    finally:
        store.close()


@mcp.tool()
async def study_create_flashcards(topic_or_course: str, count: int = 8) -> dict[str, Any]:
    """Create interactive study flashcards for a topic or course and save them locally."""
    store = _open_study()
    try:
        return await store.create_flashcards(topic_or_course, count=count)
    finally:
        store.close()


@mcp.tool()
async def study_explain_concept(concept: str, course_name: str = "") -> dict[str, Any]:
    """Explain a difficult technical or academic concept step by step (intuition, formalism, exam pitfalls)."""
    store = _open_study()
    try:
        return await store.explain_concept(concept, course_name=course_name)
    finally:
        store.close()


@mcp.tool()
def study_track_progress(
    action: str = "summary",
    course_name: str = "",
    topic: str = "",
    score_percent: float = 0.0,
    weak_points: list[str] | None = None,
) -> dict[str, Any]:
    """Track learning progress and automatically identify weak topics (actions: summary, log_score)."""
    store = _open_study()
    try:
        return store.track_progress_and_weak_topics(
            action=action,
            course_name=course_name,
            topic=topic,
            score_percent=score_percent,
            weak_points=weak_points,
        )
    finally:
        store.close()


@mcp.tool()
async def study_build_schedule(hours_per_day: float = 3.0, focus_courses: str = "") -> dict[str, Any]:
    """Build a conflict-free study schedule combining Study With Martin classes, exams, and identified weak topics."""
    from backend.brain.research_engine import llm_generate_with_fallback
    from backend.mcp_client.custom_servers import system_mcp

    sched = system_mcp.study_get_schedule(0)
    st = _open_study()
    try:
        prog = st.track_progress_and_weak_topics("summary")
    finally:
        st.close()

    plan, model = await llm_generate_with_fallback(
        f"Build a 7-day study schedule at ~{hours_per_day} hours/day.\n"
        f"Focus courses: {focus_courses or 'All active courses'}\n"
        f"Weak topics to prioritize: {json.dumps(prog.get('weak_topics', []))}\n"
        f"Study With Martin classes/tasks/exams: {json.dumps({'tasks': sched.get('pending_tasks', []), 'exams': sched.get('upcoming_exams', [])})}"
    )
    return {
        "status": "SUCCESS",
        "hours_per_day": hours_per_day,
        "weak_topics": prog.get("weak_topics", []),
        "study_schedule": plan,
        "model_used": model,
    }


@mcp.tool()
async def study_create_interactive_material(topic_or_course: str, output_path: str = "") -> dict[str, Any]:
    """Create an interactive HTML study lab (flip flashcards + self-grading quiz) openable in any browser."""
    if output_path.strip():
        p = Path(output_path).expanduser().resolve()
        allowed = get_settings().ALLOWLISTED_FOLDERS
        if not any(p == Path(r).expanduser().resolve() or p.is_relative_to(Path(r).expanduser().resolve()) for r in allowed):
            return {"status": "ERROR", "error": f"Path '{p}' is outside configured ALLOWLISTED_FOLDERS."}
    store = _open_study()
    try:
        return await store.create_interactive_study_html(topic_or_course, output_path=output_path)
    finally:
        store.close()


def main() -> None:
    """Run the Proactive Planner & Study Assistant MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
