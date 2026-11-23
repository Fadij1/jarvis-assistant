"use client";

import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  FileCode2,
  FolderGit2,
  Link2,
  ListChecks,
  Loader2,
  Power,
  Sparkles,
} from "lucide-react";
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

  const borderGlowClass = hasRunning
    ? "border-hud-amber/50 shadow-hud-amber"
    : allComplete
      ? "border-hud-emerald/55 shadow-hud-emerald"
      : "border-hud-cyan/45 shadow-hud-cyan";

  const statusLabel = hasRunning
    ? `EXECUTING (${runningCount})`
    : allComplete
      ? "ALL TASKS COMPLETE"
      : errorCount > 0
        ? "ATTENTION NEEDED"
        : "SESSION ARMED";

  const statusDotClass = hasRunning
    ? "bg-hud-amber animate-ping"
    : allComplete
      ? "bg-hud-emerald"
      : errorCount > 0
        ? "bg-hud-crimson"
        : "bg-hud-cyan animate-pulse";

  const shortConvId = session.conversation_id ? session.conversation_id.slice(0, 8) : "";

  return (
    <aside
      aria-label="Antigravity Active Session Checklist"
      className={`pointer-events-auto animate-hud-slide-left w-[360px] max-w-[88vw] max-h-[66vh] flex flex-col rounded-2xl border bg-[#040d1a]/88 backdrop-blur-2xl overflow-hidden transition-all duration-500 ${borderGlowClass}`}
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
      <div className="flex items-start justify-between gap-2 border-b border-hud-cyan/20 bg-hud-cyan/[0.04] px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="relative flex h-2 w-2">
              <span className={`absolute inline-flex h-full w-full rounded-full opacity-75 ${statusDotClass}`} />
              <span
                className={`relative inline-flex h-2 w-2 rounded-full ${
                  hasRunning
                    ? "bg-hud-amber"
                    : allComplete
                      ? "bg-hud-emerald"
                      : errorCount > 0
                        ? "bg-hud-crimson"
                        : "bg-hud-cyan"
                }`}
              />
            </span>
            <span className="font-mono text-[10px] font-semibold uppercase tracking-widest text-hud-cyan/90">
              ANTIGRAVITY // {statusLabel}
            </span>
          </div>

          <div className="mt-1 flex items-center gap-1.5">
            <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-cyan-300" />
            <h3 className="truncate text-sm font-semibold text-white" title={session.workspace_path || session.project_name}>
              {session.project_name || "Active Workspace"}
            </h3>
          </div>

          {/* Model, Effort & Session Pills */}
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {session.model ? (
              <span className="inline-flex items-center gap-1 rounded-md border border-hud-cyan/35 bg-hud-cyan/10 px-2 py-0.5 font-mono text-[10px] text-cyan-200">
                <Cpu className="h-2.5 w-2.5 text-hud-cyan" />
                {session.model}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900/70 px-2 py-0.5 font-mono text-[10px] text-slate-400">
                Model pending
              </span>
            )}

            {session.effort && (
              <span className="rounded-md border border-amber-400/35 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-amber-200">
                {session.effort}
              </span>
            )}

            {shortConvId && (
              <span
                className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300"
                title={`Active Antigravity session ID: ${session.conversation_id}`}
              >
                <Link2 className="h-2.5 w-2.5" />
                #{shortConvId}
              </span>
            )}
          </div>
        </div>

        <button
          type="button"
          onClick={onCloseSession}
          className="flex items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2 py-1 font-mono text-[10px] font-semibold text-rose-200 hover:border-rose-400/70 hover:bg-rose-500/25 hover:text-white transition"
          title="Close Antigravity Session & Hide Checklist"
        >
          <Power className="h-3 w-3" />
          END
        </button>
      </div>

      {/* Checklist Progress Counter */}
      <div className="flex items-center justify-between border-b border-white/5 px-4 py-2 font-mono text-[11px] text-slate-300">
        <div className="flex items-center gap-1.5">
          <ListChecks className="h-3.5 w-3.5 text-hud-cyan" />
          <span>TASK CHECKLIST</span>
        </div>
        <span className={allComplete ? "text-emerald-300 font-semibold" : "text-hud-cyan"}>
          {completedCount}/{totalCount} DONE
        </span>
      </div>

      {/* Scrollable Checklist Items */}
      <div className="flex-1 overflow-y-auto px-3 py-2.5 space-y-2">
        {totalCount === 0 ? (
          <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-hud-cyan/25 bg-hud-cyan/[0.03] px-4 py-6 text-center">
            <Sparkles className="h-5 w-5 text-hud-cyan/80 mb-2 animate-pulse" />
            <p className="text-xs font-medium text-slate-200">Workspace ready, Sir.</p>
            <p className="mt-1 text-[11px] text-slate-400 leading-relaxed">
              Every task you ask J.A.R.V.I.S. to send to Antigravity will track live right here.
            </p>
          </div>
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
                className={`animate-hud-item rounded-xl border px-3 py-2.5 transition-all duration-300 ${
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
                        className={`text-xs leading-snug line-clamp-2 ${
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

                    <div className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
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
                        {isRunning ? "Working..." : isDone ? "Completed" : isErr ? "Failed" : st}
                      </span>
                      {typeof task.duration_seconds === "number" && task.duration_seconds > 0 && (
                        <span className="text-slate-400">• {task.duration_seconds.toFixed(1)}s</span>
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
                      <div className="mt-2 border-t border-white/10 pt-2 text-[11px] text-slate-300 space-y-1.5">
                        {task.summary && (
                          <p className="leading-relaxed text-slate-200 line-clamp-5">{task.summary}</p>
                        )}
                        {task.changed_files && task.changed_files.length > 0 && (
                          <div className="flex flex-wrap gap-1 pt-0.5">
                            {task.changed_files.slice(0, 4).map((f) => (
                              <span
                                key={f}
                                className="rounded bg-slate-900/90 border border-hud-cyan/20 px-1.5 py-0.5 font-mono text-[9px] text-cyan-200 truncate max-w-[240px]"
                              >
                                {f}
                              </span>
                            ))}
                            {task.changed_files.length > 4 && (
                              <span className="font-mono text-[9px] text-slate-400">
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

      {/* Footer Micro-Status */}
      <div className="flex items-center justify-between border-t border-hud-cyan/15 bg-black/25 px-4 py-2 font-mono text-[10px] text-slate-400">
        <span>Silent sync active</span>
        <span className="text-emerald-300/80">Good news spoken aloud</span>
      </div>
    </aside>
  );
}
