"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ShieldAlert, X } from "lucide-react";
import type { ConfirmationPrompt } from "@/hooks/useJarvisSocket";
import { approvalLabel } from "@/lib/labels";

export interface SafetyModalProps {
  confirmation: ConfirmationPrompt | null;
  onDecision: (requestId: string, approved: boolean) => void;
}

function formatValue(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

/**
 * PRE_EXECUTION_CONFIRM approve/reject HUD modal card for high-risk MCP tool calls.
 */
export function SafetyModal({ confirmation, onDecision }: SafetyModalProps) {
  const [remainingSec, setRemainingSec] = useState<number>(120);
  const rejectRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!confirmation) return;
    const total = confirmation.timeout_seconds || 120;
    const deadline = Date.now() + total * 1000;
    setRemainingSec(total);
    rejectRef.current?.focus();

    const timer = window.setInterval(() => {
      setRemainingSec(Math.max(0, Math.ceil((deadline - Date.now()) / 1000)));
    }, 500);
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
  const args = Object.entries(confirmation.arguments);

  return (
    <div className="pointer-events-auto fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-md">
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="safety-title"
        aria-describedby="safety-args"
        className="animate-hud-drop flex max-h-[86vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-hud-crimson/70 bg-[#120409]/95 shadow-hud-crimson"
      >
        <div className="h-1 w-full bg-rose-950">
          <div
            className="h-full bg-gradient-to-r from-hud-crimson to-hud-amber transition-[width] duration-500 ease-linear"
            style={{ width: `${progressPct}%` }}
          />
        </div>

        <div className="flex items-start gap-3 px-6 pt-5">
          <ShieldAlert className="mt-0.5 h-7 w-7 shrink-0 text-hud-crimson" />
          <div>
            <p className="text-sm text-rose-200">JARVIS needs your approval to</p>
            <h2 id="safety-title" className="text-xl font-semibold text-white">
              {approvalLabel(confirmation.tool_name)}
            </h2>
          </div>
        </div>

        <dl id="safety-args" className="mx-6 mt-4 min-h-0 space-y-3 overflow-y-auto rounded-xl bg-black/45 p-4">
          {args.length === 0 && <dd className="text-sm text-slate-300">No extra details.</dd>}
          {args.map(([key, value]) => (
            <div key={key}>
              <dt className="text-xs text-rose-200/80">{key.replace(/_/g, " ")}</dt>
              <dd dir="auto" className="mt-0.5 whitespace-pre-wrap break-words font-code text-[13px] text-slate-100">
                {formatValue(value)}
              </dd>
            </div>
          ))}
        </dl>

        <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-5">
          <p className="text-[13px] text-rose-200/90">
            Rejected automatically in <span className="tabular-nums text-white">{remainingSec}s</span>
          </p>
          <div className="flex items-center gap-2">
            <button
              ref={rejectRef}
              type="button"
              onClick={() => onDecision(confirmation.request_id, false)}
              title="Esc"
              className="hud-btn !min-h-[42px] !border-rose-400/60 !px-5 !text-rose-100"
            >
              <X className="h-4 w-4" />
              Reject
            </button>
            <button
              type="button"
              onClick={() => onDecision(confirmation.request_id, true)}
              title="Ctrl + Enter"
              className="hud-btn !min-h-[42px] !border-emerald-400/70 !bg-emerald-600/40 !px-5 !text-white hover:!bg-emerald-500/50"
            >
              <Check className="h-4 w-4" />
              Approve
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
