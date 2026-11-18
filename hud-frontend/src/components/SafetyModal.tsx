"use client";

import { useEffect, useState } from "react";
import { ShieldAlert, Check, X } from "lucide-react";
import type { ConfirmationPrompt } from "@/hooks/useJarvisSocket";

export interface SafetyModalProps {
  confirmation: ConfirmationPrompt | null;
  onDecision: (requestId: string, approved: boolean) => void;
}

/**
 * PRE_EXECUTION_CONFIRM approve/reject HUD modal card for high-risk MCP tool calls.
 */
export function SafetyModal({ confirmation, onDecision }: SafetyModalProps) {
  const [remainingSec, setRemainingSec] = useState<number>(120);

  useEffect(() => {
    if (!confirmation) return;
    setRemainingSec(confirmation.timeout_seconds || 120);

    const timer = window.setInterval(() => {
      setRemainingSec((prev) => Math.max(0, prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [confirmation]);

  useEffect(() => {
    if (!confirmation) return;
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        onDecision(confirmation.request_id, false);
      } else if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault();
        onDecision(confirmation.request_id, true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmation, onDecision]);

  if (!confirmation) return null;

  const totalSec = Math.max(1, confirmation.timeout_seconds || 120);
  const progressPct = Math.min(100, Math.max(0, (remainingSec / totalSec) * 100));

  return (
    <div className="pointer-events-auto fixed inset-0 z-50 flex items-center justify-center bg-black/55 backdrop-blur-md p-4">
      <div className="w-full max-w-lg rounded-2xl border border-hud-crimson/70 bg-[#120409]/95 p-6 shadow-hud-crimson">
        <div className="flex items-center justify-between border-b border-hud-crimson/30 pb-3">
          <div className="flex items-center gap-2.5">
            <ShieldAlert className="h-6 w-6 text-hud-crimson animate-pulse" />
            <div>
              <span className="block font-mono text-[10px] uppercase tracking-widest text-rose-400">
                SECURITY INTERCEPT // PRE_EXECUTION_CONFIRM
              </span>
              <h2 className="text-base font-bold text-white">
                High-Risk Action Authorization Required
              </h2>
            </div>
          </div>
          <span className="rounded-full border border-rose-500/40 bg-rose-950/60 px-2.5 py-1 font-mono text-xs font-semibold text-rose-300">
            {remainingSec}s
          </span>
        </div>

        <div className="mt-4 space-y-3">
          <div>
            <span className="font-mono text-[11px] uppercase tracking-wider text-rose-300/80">
              Tool Requested
            </span>
            <p className="mt-0.5 font-mono text-sm font-semibold text-hud-amber">
              {confirmation.tool_name}
            </p>
          </div>

          <div>
            <span className="font-mono text-[11px] uppercase tracking-wider text-rose-300/80">
              Arguments Payload
            </span>
            <pre className="mt-1 max-h-44 overflow-auto rounded-xl border border-rose-500/25 bg-black/50 p-3 font-mono text-xs text-slate-200">
              {JSON.stringify(confirmation.arguments, null, 2)}
            </pre>
          </div>

          {/* Countdown bar */}
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-rose-950">
            <div
              className="h-full bg-gradient-to-r from-hud-crimson to-hud-amber transition-all duration-1000"
              style={{ width: `${progressPct}%` }}
            />
          </div>
        </div>

        <div className="mt-5 flex items-center justify-end gap-3">
          <button
            type="button"
            onClick={() => onDecision(confirmation.request_id, false)}
            className="flex items-center gap-1.5 rounded-xl border border-rose-500/50 bg-rose-950/50 px-4 py-2 text-xs font-semibold uppercase tracking-wider text-rose-200 hover:bg-rose-900/70 transition"
          >
            <X className="h-4 w-4" />
            Reject (Esc)
          </button>
          <button
            type="button"
            onClick={() => onDecision(confirmation.request_id, true)}
            className="flex items-center gap-1.5 rounded-xl border border-emerald-400/60 bg-emerald-600/30 px-5 py-2 text-xs font-semibold uppercase tracking-wider text-emerald-200 hover:bg-emerald-500/40 shadow-hud-emerald transition"
          >
            <Check className="h-4 w-4" />
            Approve (Ctrl+Enter)
          </button>
        </div>
      </div>
    </div>
  );
}
