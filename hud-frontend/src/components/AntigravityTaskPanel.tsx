"use client";

import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileCode2,
  FolderGit2,
  Loader2,
} from "lucide-react";
import { formatSeconds } from "@/lib/labels";
import type { AntigravitySessionPayload, AntigravityTaskItem } from "@/hooks/useJarvisSocket";

export interface AntigravityTaskPanelProps {
  session: AntigravitySessionPayload | null;
  onCloseSession: () => void;
}

/**
 * Dynamic glassmorphic left-side HUD partition displaying the active Antigravity session
 * (project, Gemini model/effort, conversation ID) and live task checklist.
 * Updates silently over WebSockets and disappears automatically when the session closes.
 */
export function AntigravityTaskPanel({ session, onCloseSession }: AntigravityTaskPanelProps) {
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);

  if (!session || !session.active) {
    return null;
  }

  const tasks: AntigravityTaskItem[] = Array.isArray(session.tasks) ? session.tasks : [];
  const totalCount = tasks.length;
  const completedCount = tasks.filter(
    (t) => String(t.status || "").toUpperCase() === "COMPLETED"
  ).length;
  const runningCount = tasks.filter(
    (t) => String(t.status || "").toUpperCase() === "RUNNING"
  ).length;
  const errorCount = tasks.filter(
    (t) => String(t.status || "").toUpperCase() === "ERROR"
  ).length;

  const progressPct = totalCount > 0 ? Math.round((completedCount / totalCount) * 100) : 0;
  const hasRunning = runningCount > 0;
  const allComplete = totalCount > 0 && completedCount === totalCount && !hasRunning;

  const accent = hasRunning ? "#ffaa00" : errorCount > 0 ? "#ff3344" : allComplete ? "#00ff88" : "#00f0ff";

  const statusLabel = hasRunning
    ? "Working"
    : errorCount > 0
      ? "Needs attention"
      : allComplete
        ? "All done"
        : "Ready";

  return (
    <aside
      aria-label="Antigravity Active Session Checklist"
      className="hud-glass animate-hud-slide-left pointer-events-auto flex max-h-[58vh] w-[320px] max-w-[88vw] flex-col overflow-hidden rounded-2xl"
      style={{ ["--accent" as string]: accent }}
    >
      {/* Top animated progress hairline */}
      <div className="relative h-1 w-full bg-slate-900/90 overflow-hidden">
        <div
          className={`h-full transition-all duration-500 ease-out ${
            allComplete
              ? "bg-gradient-to-r from-emerald-400 to-cyan-300"
              : hasRunning
                ? "bg-gradient-to-r from-amber-400 via-cyan-300 to-hud-cyan"
                : "bg-gradient-to-r from-hud-cyan to-blue-400"
          }`}
          style={{ width: `${Math.max(hasRunning ? 18 : 0, progressPct)}%` }}
        />
        {hasRunning && (
          <div className="animate-hud-scan absolute inset-y-0 left-0 w-1/3 bg-gradient-to-r from-transparent via-white/70 to-transparent" />
        )}
      </div>

      {/* Header */}
      <div className="flex items-start justify-between gap-2 px-4 pb-2 pt-3">
        <div className="min-w-0 flex-1">
          <h3
            className="flex items-center gap-2 text-[15px] font-semibold text-white"
            title={session.workspace_path || session.project_name}
          >
            <FolderGit2 className="h-4 w-4 shrink-0" style={{ color: accent }} />
            <span className="truncate">{session.project_name || "Antigravity project"}</span>
          </h3>
          <p className="mt-0.5 text-[13px]" style={{ color: accent }}>
            {statusLabel}
            {totalCount > 0 ? `, ${completedCount} of ${totalCount} done` : ""}
          </p>
          <p className="mt-0.5 text-xs text-slate-400">
            Antigravity{session.model ? ` with ${session.model}` : ""}
            {session.effort ? `, ${session.effort} effort` : ""}
          </p>
        </div>

        <button
          type="button"
          onClick={onCloseSession}
          className="hud-btn"
          title="Close this project and hide its task list. Your files stay as they are."
        >
          End
        </button>
      </div>

      {/* Scrollable Checklist Items */}
      <div className="flex-1 overflow-y-auto px-3 py-2.5 space-y-2">
        {totalCount === 0 ? (
          <p className="px-1 py-2 text-[13px] leading-relaxed text-slate-300">
            Tell JARVIS what to build. Each task shows up here.
          </p>
        ) : (
          tasks.map((task, idx) => {
            const st = String(task.status || "RUNNING").toUpperCase();
            const isRunning = st === "RUNNING";
            const isDone = st === "COMPLETED";
            const isErr = st === "ERROR";
            const isExpanded = expandedTaskId === task.task_id;
            const hasDetails = Boolean(task.summary || (task.changed_files && task.changed_files.length > 0));

            return (
              <div
                key={task.task_id || `${idx}-${task.title}`}
                className={`rounded-xl border px-3 py-2.5 transition-colors duration-300 ${
                  isRunning
                    ? "border-hud-amber/45 bg-amber-500/[0.07]"
                    : isDone
                      ? "border-hud-emerald/35 bg-emerald-500/[0.06]"
                      : isErr
                        ? "border-hud-crimson/45 bg-rose-950/35"
                        : "border-white/10 bg-white/[0.03]"
                }`}
              >
                <div
                  onClick={() => {
                    if (hasDetails) {
                      setExpandedTaskId(isExpanded ? null : task.task_id);
                    }
                  }}
                  className={`flex items-start gap-2.5 ${hasDetails ? "cursor-pointer" : ""}`}
                >
                  <div className="mt-0.5 shrink-0">
                    {isRunning && <Loader2 className="h-4 w-4 text-hud-amber animate-spin" />}
                    {isDone && <CheckCircle2 className="h-4 w-4 text-hud-emerald" />}
                    {isErr && <AlertTriangle className="h-4 w-4 text-hud-crimson" />}
                    {!isRunning && !isDone && !isErr && (
                      <span className="block h-3.5 w-3.5 rounded-full border border-hud-cyan/50" />
                    )}
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <p
                        className={`text-[13px] leading-snug line-clamp-2 ${
                          isDone ? "text-emerald-100" : isErr ? "text-rose-200" : "text-slate-100"
                        }`}
                      >
                        {task.title || task.prompt || "Antigravity Task"}
                      </p>
                      {hasDetails && (
                        <span className="shrink-0 text-slate-400">
                          {isExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                        </span>
                      )}
                    </div>

                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
                      <span
                        className={
                          isRunning
                            ? "text-amber-300"
                            : isDone
                              ? "text-emerald-300"
                              : isErr
                                ? "text-rose-300"
                                : "text-slate-400"
                        }
                      >
                        {isRunning ? "Working" : isDone ? "Completed" : isErr ? "Failed" : st}
                      </span>
                      {typeof task.duration_seconds === "number" && task.duration_seconds > 0 && (
                        <span className="text-slate-400">in {formatSeconds(task.duration_seconds)}</span>
                      )}
                      {task.changed_files && task.changed_files.length > 0 && (
                        <span className="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 px-1.5 py-0.2 text-emerald-300">
                          <FileCode2 className="h-2.5 w-2.5" />
                          {task.changed_files.length} file{task.changed_files.length === 1 ? "" : "s"}
                        </span>
                      )}
                    </div>

                    {/* Expandable summary & modified files */}
                    {isExpanded && hasDetails && (
                      <div className="mt-2 border-t border-white/10 pt-2 text-[13px] text-slate-300 space-y-1.5">
                        {task.summary && (
                          <p className="leading-relaxed text-slate-200 line-clamp-5">{task.summary}</p>
                        )}
                        {task.changed_files && task.changed_files.length > 0 && (
                          <div className="flex flex-wrap gap-1 pt-0.5">
                            {task.changed_files.slice(0, 4).map((f) => (
                              <span
                                key={f}
                                className="rounded bg-slate-900/90 border border-hud-cyan/20 px-1.5 py-0.5 font-code text-xs text-cyan-200 truncate max-w-[240px]"
                              >
                                {f}
                              </span>
                            ))}
                            {task.changed_files.length > 4 && (
                              <span className="text-xs text-slate-400">
                                +{task.changed_files.length - 4} more
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
