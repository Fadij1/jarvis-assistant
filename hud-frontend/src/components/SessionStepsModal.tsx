"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleDashed,
  Clock,
  Cpu,
  Terminal,
  Loader2,
  X,
  XCircle,
} from "lucide-react";
import type { LiveSessionPayload, SessionStepItem } from "@/hooks/useJarvisSocket";

export interface SessionStepsModalProps {
  session: LiveSessionPayload | null;
  open: boolean;
  onClose: () => void;
}

const SESSION_BADGE: Record<LiveSessionPayload["status"], { label: string; style: string }> = {
  RUNNING: {
    label: "RUNNING",
    style: "border-hud-cyan/50 bg-hud-cyan/15 text-hud-cyan",
  },
  AWAITING_CONFIRMATION: {
    label: "APPROVAL",
    style: "border-hud-crimson/60 bg-hud-crimson/20 text-rose-200 animate-pulse",
  },
  WAITING_FOR_ANTIGRAVITY: {
    label: "ANTIGRAVITY",
    style: "border-hud-amber/60 bg-hud-amber/15 text-amber-200 animate-pulse",
  },
  COMPLETED: {
    label: "DONE",
    style: "border-hud-emerald/60 bg-hud-emerald/15 text-emerald-200",
  },
  CANCELLED: {
    label: "STOPPED",
    style: "border-hud-amber/60 bg-hud-amber/15 text-amber-200",
  },
  ERROR: {
    label: "ERROR",
    style: "border-rose-500/60 bg-rose-950/60 text-rose-200",
  },
};

function StepStatusIcon({ status }: { status: SessionStepItem["status"] }) {
  switch (status) {
    case "completed":
      return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-hud-emerald" />;
    case "active":
      return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-hud-cyan" />;
    case "warning":
      return <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-hud-amber" />;
    case "error":
      return <XCircle className="h-3.5 w-3.5 shrink-0 text-hud-crimson" />;
    default:
      return <CircleDashed className="h-3.5 w-3.5 shrink-0 text-slate-500" />;
  }
}

/**
 * Compact floating background-activity mini-view showing what JARVIS is doing right now
 * without obstructing the 3D core or the left-side AntigravityTaskPanel.
 */
export function SessionStepsModal({ session, open, onClose }: SessionStepsModalProps) {
  const [minimized, setMinimized] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!session || !open) return;
    setMinimized(false);
  }, [session?.session_id, open]);

  useEffect(() => {
    if (!session) return;
    const isActive =
      session.status === "RUNNING" ||
      session.status === "AWAITING_CONFIRMATION" ||
      session.status === "WAITING_FOR_ANTIGRAVITY";
    const updateElapsed = () => {
      const start = session.started_at || Date.now() / 1000;
      setElapsedSec(Math.max(0, Math.round(Date.now() / 1000 - start)));
    };
    updateElapsed();
    if (!isActive) return;
    const timer = window.setInterval(updateElapsed, 1000);
    return () => window.clearInterval(timer);
  }, [session]);

  useEffect(() => {
    if (scrollRef.current && !minimized) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [session?.steps.length, session?.what_happened, minimized]);

  if (!session || !open) return null;

  const badge = SESSION_BADGE[session.status] || SESSION_BADGE.RUNNING;
  const completedCount = session.steps.filter((s) => s.status === "completed").length;

  return (
    <aside
      aria-label="Background Execution Steps"
      className="pointer-events-auto fixed right-6 bottom-24 z-30 w-[min(88vw,350px)] rounded-2xl border border-hud-cyan/40 bg-[#040d1a]/92 shadow-hud-cyan backdrop-blur-xl transition-all duration-300"
    >
      <div className="flex items-start justify-between gap-2 border-b border-hud-cyan/20 px-3.5 py-2.5">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 rounded border border-hud-cyan/35 bg-hud-cyan/10 px-1.5 py-0.5 font-mono text-[9px] font-bold uppercase tracking-wider text-hud-cyan">
              <Bot className="h-2.5 w-2.5" />
              BACKGROUND // {session.app_target}
            </span>
            <span className={`rounded-full border px-1.5 py-0.5 font-mono text-[9px] font-semibold uppercase ${badge.style}`}>
              {badge.label}
            </span>
          </div>
          <p className="mt-1 truncate text-[11px] font-medium text-white" title={session.prompt}>
            {session.prompt}
          </p>
        </div>

        <div className="flex items-center gap-0.5">
          <button
            type="button"
            onClick={() => setMinimized((m) => !m)}
            title={minimized ? "Expand steps" : "Minimize"}
            className="rounded-lg p-1 text-slate-400 hover:bg-white/10 hover:text-white"
          >
            {minimized ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>
          <button
            type="button"
            onClick={onClose}
            title="Hide background view"
            className="rounded-lg p-1 text-slate-400 hover:bg-white/10 hover:text-white"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-black/30 px-3.5 py-1.5 font-mono text-[10px]">
        <div className="flex items-center gap-1 text-cyan-200 truncate max-w-[205px]">
          <Cpu className="h-3 w-3 shrink-0 text-hud-cyan" />
          <span className="truncate text-white">
            {session.backend_used} / {session.model_used}
          </span>
        </div>
        <div className="flex items-center gap-2 text-slate-400">
          <span>
            {completedCount}/{session.steps.length}
          </span>
          <span className="inline-flex items-center gap-0.5">
            <Clock className="h-2.5 w-2.5 text-hud-amber" />
            {elapsedSec}s
          </span>
        </div>
      </div>

      {!minimized && (
        <div className="flex flex-col gap-2 p-3">
          <div className="rounded-xl border border-hud-emerald/25 bg-emerald-950/20 px-2.5 py-1.5">
            <span className="block font-mono text-[9px] uppercase tracking-widest text-hud-emerald">
              Current Activity
            </span>
            <p className="mt-0.5 text-[11px] leading-snug text-slate-100 line-clamp-2">
              {session.what_happened}
            </p>
            <span className="mt-1 flex items-center gap-1 font-mono text-[9px] text-amber-200/85 truncate">
              <ArrowRight className="h-2.5 w-2.5 shrink-0" />
              {session.what_is_next}
            </span>
          </div>

          <div ref={scrollRef} className="max-h-40 space-y-1.5 overflow-y-auto pr-1">
            {session.steps.map((step) => (
              <div
                key={step.id}
                className={`rounded-lg border px-2.5 py-1.5 transition-colors ${
                  step.status === "active"
                    ? "border-hud-cyan/45 bg-hud-cyan/10"
                    : step.status === "completed"
                      ? "border-emerald-500/20 bg-emerald-950/15"
                      : step.status === "warning"
                        ? "border-amber-500/30 bg-amber-950/20"
                        : step.status === "error"
                          ? "border-rose-500/40 bg-rose-950/25"
                          : "border-white/10 bg-black/25 opacity-70"
                }`}
              >
                <div className="flex items-start gap-2">
                  <div className="mt-0.5">
                    <StepStatusIcon status={step.status} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-1">
                      <span className="truncate text-[11px] font-semibold text-white">
                        {String(step.index).padStart(2, "0")}. {step.title}
                      </span>
                      {step.tool && (
                        <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-white/10 px-1 py-0.2 font-mono text-[9px] text-slate-300">
                          <Terminal className="h-2.5 w-2.5 text-hud-emerald" />
                          {step.tool}
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 text-[10px] leading-snug text-slate-300 line-clamp-2">
                      {step.detail}
                    </p>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </aside>
  );
}
