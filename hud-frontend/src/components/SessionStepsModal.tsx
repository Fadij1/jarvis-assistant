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
  ExternalLink,
  FolderOpen,
  Loader2,
  Terminal,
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
    label: "AWAITING APPROVAL",
    style: "border-hud-crimson/60 bg-hud-crimson/20 text-rose-200 animate-pulse",
  },
  WAITING_FOR_ANTIGRAVITY: {
    label: "BUILDING IN ANTIGRAVITY",
    style: "border-hud-amber/60 bg-hud-amber/15 text-amber-200 animate-pulse",
  },
  COMPLETED: {
    label: "COMPLETED",
    style: "border-hud-emerald/60 bg-hud-emerald/15 text-emerald-200",
  },
  ERROR: {
    label: "ERROR",
    style: "border-rose-500/60 bg-rose-950/60 text-rose-200",
  },
};

function StepStatusIcon({ status }: { status: SessionStepItem["status"] }) {
  switch (status) {
    case "completed":
      return <CheckCircle2 className="h-4 w-4 shrink-0 text-hud-emerald" />;
    case "active":
      return <Loader2 className="h-4 w-4 shrink-0 animate-spin text-hud-cyan" />;
    case "warning":
      return <AlertTriangle className="h-4 w-4 shrink-0 text-hud-amber" />;
    case "error":
      return <XCircle className="h-4 w-4 shrink-0 text-hud-crimson" />;
    default:
      return <CircleDashed className="h-4 w-4 shrink-0 text-slate-500" />;
  }
}

/**
 * Interactive holographic live-session popup displaying all steps, current LLM model,
 * what happened, and what is next for Antigravity IDE and desktop app tasks.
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
    <div className="pointer-events-auto fixed left-6 top-20 z-30 w-[min(92vw,460px)] rounded-2xl border border-hud-cyan/45 bg-[#040d1a]/92 shadow-hud-cyan backdrop-blur-xl transition-all duration-300">
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-hud-cyan/25 px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded-md border border-hud-cyan/35 bg-hud-cyan/10 px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-widest text-hud-cyan">
              <Bot className="h-3 w-3" />
              LIVE SESSION // {session.app_target}
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider ${badge.style}`}
            >
              {badge.label}
            </span>
          </div>
          <p className="mt-1.5 truncate text-xs font-medium text-white" title={session.prompt}>
            {session.prompt}
          </p>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setMinimized((m) => !m)}
            title={minimized ? "Expand session steps" : "Minimize session"}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"
          >
            {minimized ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={onClose}
            title="Close session popup"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Model & Telemetry Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-black/30 px-4 py-2 font-mono text-[11px]">
        <div className="flex items-center gap-1.5 text-cyan-200">
          <Cpu className="h-3.5 w-3.5 text-hud-cyan" />
          <span className="text-slate-400">Model:</span>
          <strong className="text-white">
            {session.backend_used} / {session.model_used}
          </strong>
        </div>
        <div className="flex items-center gap-3 text-slate-400">
          <span>
            Steps <strong className="text-slate-200">{completedCount}/{session.steps.length}</strong>
          </span>
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3 text-hud-amber" />
            {elapsedSec}s
          </span>
        </div>
      </div>

      {!minimized && (
        <div className="flex flex-col gap-3 p-4">
          {/* What Happened & What Is Next */}
          <div className="grid grid-cols-1 gap-2">
            <div className="rounded-xl border border-hud-emerald/30 bg-emerald-950/25 px-3 py-2">
              <span className="block font-mono text-[10px] uppercase tracking-widest text-hud-emerald">
                What Happened
              </span>
              <p className="mt-0.5 text-xs leading-relaxed text-slate-100">
                {session.what_happened}
              </p>
            </div>

            <div className="rounded-xl border border-hud-amber/35 bg-amber-950/20 px-3 py-2">
              <span className="flex items-center gap-1 font-mono text-[10px] uppercase tracking-widest text-hud-amber">
                <ArrowRight className="h-3 w-3" />
                What Is Next
              </span>
              <p className="mt-0.5 text-xs leading-relaxed text-amber-100">
                {session.what_is_next}
              </p>
            </div>
          </div>

          {/* Step-by-Step Timeline */}
          <div>
            <span className="mb-1.5 block font-mono text-[10px] uppercase tracking-widest text-slate-400">
              Execution Steps
            </span>
            <div
              ref={scrollRef}
              className="max-h-56 space-y-2 overflow-y-auto pr-1"
            >
              {session.steps.map((step) => {
                const borderStyle =
                  step.status === "active"
                    ? "border-hud-cyan/50 bg-hud-cyan/10"
                    : step.status === "completed"
                    ? "border-emerald-500/25 bg-emerald-950/15"
                    : step.status === "warning"
                    ? "border-amber-500/35 bg-amber-950/20"
                    : step.status === "error"
                    ? "border-rose-500/45 bg-rose-950/25"
                    : "border-white/10 bg-black/25 opacity-70";
                return (
                  <div
                    key={step.id}
                    className={`rounded-xl border px-3 py-2 transition-colors ${borderStyle}`}
                  >
                    <div className="flex items-start gap-2.5">
                      <div className="mt-0.5">
                        <StepStatusIcon status={step.status} />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                          <span className="text-xs font-semibold text-white">
                            {String(step.index).padStart(2, "0")}. {step.title}
                          </span>
                          <div className="flex items-center gap-1">
                            {step.tool && (
                              <span className="inline-flex items-center gap-1 rounded bg-white/10 px-1.5 py-0.5 font-mono text-[9px] text-slate-300">
                                <Terminal className="h-2.5 w-2.5 text-hud-emerald" />
                                {step.tool}
                              </span>
                            )}
                            {step.model && (
                              <span className="rounded bg-hud-cyan/15 px-1.5 py-0.5 font-mono text-[9px] text-hud-cyan">
                                {step.model}
                              </span>
                            )}
                          </div>
                        </div>
                        <p className="mt-0.5 text-[11px] leading-snug text-slate-300 break-words">
                          {step.detail}
                        </p>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Workspace / Created Files / Result Output */}
          {(session.workspace ||
            (session.changed_files?.length ?? 0) > 0 ||
            session.output_preview ||
            session.result_url) && (
            <div className="space-y-2 border-t border-white/10 pt-2.5">
              {session.workspace && (
                <div className="flex items-center gap-1.5 font-mono text-[10px] text-slate-400">
                  <FolderOpen className="h-3.5 w-3.5 shrink-0 text-hud-cyan" />
                  <span className="truncate" title={session.workspace}>
                    {session.workspace}
                  </span>
                </div>
              )}

              {(session.changed_files?.length ?? 0) > 0 && (
                <div className="flex flex-wrap gap-1">
                  {session.changed_files!.slice(0, 8).map((file) => (
                    <span
                      key={file}
                      className="rounded border border-hud-emerald/30 bg-emerald-950/50 px-1.5 py-0.5 font-mono text-[10px] text-emerald-200"
                    >
                      {file}
                    </span>
                  ))}
                </div>
              )}

              {session.output_preview && (
                <pre className="max-h-20 overflow-auto rounded-lg border border-white/10 bg-black/50 p-2 font-mono text-[10px] text-slate-200">
                  {session.output_preview}
                </pre>
              )}

              {session.result_url && (
                <a
                  href={session.result_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-hud-cyan/45 bg-hud-cyan/15 px-3 py-1.5 font-mono text-[11px] font-semibold text-hud-cyan hover:bg-hud-cyan/25"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  Open Result ({session.result_url})
                </a>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
