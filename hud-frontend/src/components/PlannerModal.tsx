"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  Plus,
  RefreshCw,
  Repeat,
  Target,
  X,
} from "lucide-react";

interface EventItem {
  id: string;
  title: string;
  event_date: string;
  start_time: string;
  end_time: string;
  location: string;
  event_type: string;
}

interface TaskItem {
  id: string;
  title: string;
  priority: string;
  due_date: string;
  status: string;
  estimated_minutes: number;
}

interface GoalItem {
  id: string;
  title: string;
  target_date: string;
  progress_percent: number;
  status: string;
}

interface RoutineItem {
  id: string;
  name: string;
  trigger_time: string;
  days: string;
  auto_approved: boolean;
  steps: string[];
}

interface PlannerModalProps {
  open: boolean;
  onClose: () => void;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

export function PlannerModal({ open, onClose }: PlannerModalProps) {
  const [selectedDate, setSelectedDate] = useState<string>(() => new Date().toISOString().slice(0, 10));
  const [events, setEvents] = useState<EventItem[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [goals, setGoals] = useState<GoalItem[]>([]);
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [conflicts, setConflicts] = useState<Array<Record<string, string>>>([]);
  const [loading, setLoading] = useState(false);

  const [evTitle, setEvTitle] = useState("");
  const [evStart, setEvStart] = useState("10:00");
  const [evEnd, setEvEnd] = useState("11:00");
  const [taskTitle, setTaskTitle] = useState("");
  const [taskPriority, setTaskPriority] = useState("high");
  const [goalTitle, setGoalTitle] = useState("");
  const [goalPct, setGoalPct] = useState(25);

  const loadPlanner = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await fetch(`${BACKEND_HTTP}/api/planner?date=${encodeURIComponent(selectedDate)}`);
      if (resp.ok) {
        const data = await resp.json();
        setEvents(Array.isArray(data.events) ? data.events : []);
        setTasks(Array.isArray(data.tasks) ? data.tasks : []);
        setGoals(Array.isArray(data.goals) ? data.goals : []);
        setRoutines(Array.isArray(data.routines) ? data.routines : []);
        setConflicts(Array.isArray(data.conflicts) ? data.conflicts : []);
      }
    } catch {
      // ignore offline backend error
    } finally {
      setLoading(false);
    }
  }, [selectedDate]);

  useEffect(() => {
    if (open) {
      void loadPlanner();
    }
  }, [open, loadPlanner]);

  const handleAddEvent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!evTitle.trim()) return;
    await fetch(`${BACKEND_HTTP}/api/planner/events`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: evTitle.trim(),
        event_date: selectedDate,
        start_time: evStart,
        end_time: evEnd,
      }),
    });
    setEvTitle("");
    await loadPlanner();
  };

  const handleAddTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!taskTitle.trim()) return;
    await fetch(`${BACKEND_HTTP}/api/planner/tasks`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: taskTitle.trim(),
        priority: taskPriority,
        due_date: selectedDate,
      }),
    });
    setTaskTitle("");
    await loadPlanner();
  };

  const handleToggleTask = async (task: TaskItem) => {
    const nextStatus = task.status === "completed" ? "pending" : "completed";
    await fetch(`${BACKEND_HTTP}/api/planner/tasks/${encodeURIComponent(task.id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: nextStatus }),
    });
    await loadPlanner();
  };

  const handleRescheduleUnfinished = async () => {
    await fetch(`${BACKEND_HTTP}/api/planner/reschedule`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "Manual plan adjustment" }),
    });
    await loadPlanner();
  };

  const handleSaveGoal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!goalTitle.trim()) return;
    await fetch(`${BACKEND_HTTP}/api/planner/goals`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: goalTitle.trim(),
        progress_percent: goalPct,
        target_date: selectedDate,
      }),
    });
    setGoalTitle("");
    await loadPlanner();
  };

  if (!open) return null;

  const dayEvents = events.filter((ev) => ev.event_date === selectedDate);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-md">
      <div className="flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-hud-cyan/40 bg-slate-950/95 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <Calendar className="h-5 w-5 text-hud-cyan" />
            <div>
              <h2 className="font-mono text-sm font-semibold tracking-wider text-cyan-100">
                INTERACTIVE CALENDAR, TASKS, GOALS &amp; ROUTINES
              </h2>
              <p className="font-mono text-[11px] text-slate-400">
                {dayEvents.length} event(s) on {selectedDate} · {tasks.filter((t) => t.status === "pending").length} pending task(s) · {goals.length} goal(s)
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="date"
              value={selectedDate}
              onChange={(e) => setSelectedDate(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 font-mono text-xs text-slate-200"
            />
            <button
              type="button"
              onClick={() => void loadPlanner()}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-hud-cyan/50"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-rose-500/50 hover:text-rose-200"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {conflicts.length > 0 && (
          <div className="flex items-center gap-2 border-b border-amber-500/30 bg-amber-500/10 px-5 py-2 font-mono text-xs text-amber-200">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
            Scheduling conflict detected on {selectedDate}: {conflicts[0].event_a} overlaps {conflicts[0].event_b}
          </div>
        )}

        <div className="grid flex-1 gap-4 overflow-y-auto p-5 md:grid-cols-3">
          {/* Calendar Events */}
          <div className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <div className="font-mono text-xs font-semibold text-cyan-200">EVENTS &amp; MEETINGS ({selectedDate})</div>
            <form onSubmit={handleAddEvent} className="flex flex-col gap-2">
              <input
                type="text"
                value={evTitle}
                onChange={(e) => setEvTitle(e.target.value)}
                placeholder="Meeting or event title..."
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100"
              />
              <div className="flex gap-2">
                <input type="time" value={evStart} onChange={(e) => setEvStart(e.target.value)} className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-slate-100" />
                <input type="time" value={evEnd} onChange={(e) => setEvEnd(e.target.value)} className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-slate-100" />
                <button type="submit" className="rounded-lg bg-hud-cyan/20 px-2.5 py-1 font-mono text-xs text-cyan-200 ring-1 ring-hud-cyan/40">
                  <Plus className="h-3.5 w-3.5" />
                </button>
              </div>
            </form>
            <div className="flex max-h-64 flex-col gap-1.5 overflow-y-auto">
              {dayEvents.length === 0 ? (
                <p className="py-4 text-center font-mono text-xs text-slate-500">No events on {selectedDate}.</p>
              ) : (
                dayEvents.map((ev) => (
                  <div key={ev.id} className="rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-2 text-xs">
                    <div className="font-mono text-[11px] text-cyan-300">{ev.start_time} – {ev.end_time}</div>
                    <div className="font-medium text-slate-100">{ev.title}</div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Prioritized To-Do List */}
          <div className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <div className="flex items-center justify-between">
              <span className="font-mono text-xs font-semibold text-emerald-200">PRIORITIZED TASKS</span>
              <button
                type="button"
                onClick={() => void handleRescheduleUnfinished()}
                className="rounded border border-amber-400/40 bg-amber-400/10 px-2 py-0.5 font-mono text-[10px] text-amber-200 hover:bg-amber-400/20"
              >
                AUTO-RESCHEDULE
              </button>
            </div>
            <form onSubmit={handleAddTask} className="flex gap-1.5">
              <input
                type="text"
                value={taskTitle}
                onChange={(e) => setTaskTitle(e.target.value)}
                placeholder="Add prioritized task..."
                className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100"
              />
              <select value={taskPriority} onChange={(e) => setTaskPriority(e.target.value)} className="rounded-lg border border-slate-700 bg-slate-950 px-1.5 py-1 font-mono text-[11px] text-slate-200">
                <option value="critical">critical</option>
                <option value="high">high</option>
                <option value="medium">medium</option>
                <option value="low">low</option>
              </select>
              <button type="submit" className="rounded-lg bg-hud-emerald/20 px-2.5 py-1 text-emerald-200 ring-1 ring-hud-emerald/40">
                <Plus className="h-3.5 w-3.5" />
              </button>
            </form>
            <div className="flex max-h-64 flex-col gap-1.5 overflow-y-auto">
              {tasks.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => void handleToggleTask(t)}
                  className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-2 text-left text-xs hover:border-hud-emerald/40"
                >
                  <CheckCircle2 className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${t.status === "completed" ? "text-emerald-400" : "text-slate-600"}`} />
                  <div className="min-w-0 flex-1">
                    <div className={t.status === "completed" ? "text-slate-500 line-through" : "text-slate-100"}>{t.title}</div>
                    <div className="font-mono text-[10px] text-slate-400">{t.priority} · {t.due_date || "unscheduled"}</div>
                  </div>
                </button>
              ))}
            </div>
          </div>

          {/* Goals & Approved Routines */}
          <div className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-amber-200">
              <Target className="h-3.5 w-3.5 text-amber-300" />
              GOALS &amp; ROUTINES
            </div>
            <form onSubmit={handleSaveGoal} className="flex gap-1.5">
              <input
                type="text"
                value={goalTitle}
                onChange={(e) => setGoalTitle(e.target.value)}
                placeholder="Goal title..."
                className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100"
              />
              <input
                type="number"
                min={0}
                max={100}
                value={goalPct}
                onChange={(e) => setGoalPct(Number(e.target.value))}
                className="w-14 rounded-lg border border-slate-700 bg-slate-950 px-1.5 py-1 font-mono text-xs text-slate-100"
              />
              <button type="submit" className="rounded-lg bg-amber-400/20 px-2.5 py-1 text-amber-200 ring-1 ring-amber-400/40">
                <Plus className="h-3.5 w-3.5" />
              </button>
            </form>
            <div className="flex max-h-36 flex-col gap-1.5 overflow-y-auto">
              {goals.map((g) => (
                <div key={g.id} className="rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-1.5 text-xs">
                  <div className="flex justify-between">
                    <span className="text-slate-100">{g.title}</span>
                    <span className="font-mono text-amber-300">{g.progress_percent}%</span>
                  </div>
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div className="h-full bg-amber-400" style={{ width: `${g.progress_percent}%` }} />
                  </div>
                </div>
              ))}
            </div>

            <div className="mt-1 flex items-center gap-1.5 font-mono text-[11px] font-semibold text-cyan-200">
              <Repeat className="h-3.5 w-3.5 text-hud-cyan" />
              LEARNED &amp; APPROVED ROUTINES
            </div>
            <div className="flex max-h-28 flex-col gap-1 overflow-y-auto">
              {routines.length === 0 ? (
                <p className="font-mono text-[11px] text-slate-500">Ask JARVIS to save an approved daily routine.</p>
              ) : (
                routines.map((r) => (
                  <div key={r.id} className="rounded bg-slate-950/60 px-2 py-1 text-[11px] text-slate-300">
                    <span className="font-mono text-cyan-300">{r.trigger_time}</span> · {r.name} ({r.auto_approved ? "auto" : "manual"})
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
