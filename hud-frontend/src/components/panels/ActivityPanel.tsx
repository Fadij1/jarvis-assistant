"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, Bell, CheckCircle2, CircleDashed, ExternalLink, Loader2, XCircle } from "lucide-react";
import type { LiveSessionPayload, SessionStepItem } from "@/hooks/useJarvisSocket";
import { fileName, formatSeconds, modelName } from "@/lib/labels";
import { PanelMessage } from "@/components/SideRail";

export interface ReminderItem {
  id: string;
  message: string;
  due_local?: string;
}

export interface ActivityPanelProps {
  session: LiveSessionPayload | null;
  reminders: ReminderItem[];
}

const STATUS_TEXT: Record<LiveSessionPayload["status"], string> = {
  RUNNING: "Working",
  AWAITING_CONFIRMATION: "Waiting for your approval",
  WAITING_FOR_ANTIGRAVITY: "Waiting for Antigravity",
  COMPLETED: "Done",
  ERROR: "Stopped by an error",
  CANCELLED: "Stopped by you",
};

function StepIcon({ status }: { status: SessionStepItem["status"] }) {
  const base = "h-4 w-4 shrink-0";
  switch (status) {
    case "completed":
      return <CheckCircle2 className={`${base} text-hud-emerald`} />;
    case "active":
      return <Loader2 className={`${base} animate-spin text-hud-cyan`} />;
    case "warning":
      return <AlertTriangle className={`${base} text-hud-amber`} />;
    case "error":
      return <XCircle className={`${base} text-hud-crimson`} />;
    default:
      return <CircleDashed className={`${base} text-slate-500`} />;
  }
}

export function ActivityPanel({ session, reminders }: ActivityPanelProps) {
  const [elapsedSec, setElapsedSec] = useState(0);
  const active = session ? !["COMPLETED", "ERROR", "CANCELLED"].includes(session.status) : false;
  const startedAt = session?.started_at ?? 0;
  const endedAt = session?.steps[session.steps.length - 1]?.timestamp ?? startedAt;

  useEffect(() => {
    if (!active) {
      setElapsedSec(Math.max(0, endedAt - startedAt));
      return;
    }
    const update = () => setElapsedSec(Math.max(0, Date.now() / 1000 - startedAt));
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [active, startedAt, endedAt]);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto pr-1">
      {session ? (
        <section>
          <p dir="auto" className="text-[15px] font-semibold leading-snug text-white">
            {session.prompt}
          </p>
          <p className="mt-1 text-[13px] text-slate-300">
            {STATUS_TEXT[session.status] || "Working"} <span className="tabular-nums">({formatSeconds(elapsedSec)})</span>, using{" "}
            {modelName(session.model_used)}
          </p>

          <ol className="mt-4">
            {session.steps.map((step, idx) => (
              <li key={step.id} className="relative flex gap-3 pb-4 last:pb-0">
                {idx < session.steps.length - 1 && (
                  <span className="absolute left-[7.5px] top-5 h-[calc(100%-20px)] w-px bg-slate-600/60" />
                )}
                <span className="mt-0.5">
                  <StepIcon status={step.status} />
                </span>
                <div className="min-w-0 flex-1">
                  <p className={`text-[13px] ${step.status === "active" ? "font-semibold text-white" : "text-slate-100"}`}>
                    {step.title}
                  </p>
                  <p dir="auto" className="mt-0.5 break-words text-[13px] leading-snug text-slate-400">
                    {step.detail}
                  </p>
                </div>
              </li>
            ))}
          </ol>

          {session.changed_files && session.changed_files.length > 0 && (
            <div className="mt-4">
              <h3 className="text-[13px] font-semibold text-slate-200">Changed files</h3>
              <ul className="mt-1 space-y-0.5 font-code text-xs text-emerald-200">
                {session.changed_files.map((f) => (
                  <li key={f} className="truncate" title={f}>
                    {fileName(f)}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {session.output_preview && (
            <pre className="mt-4 max-h-40 overflow-auto whitespace-pre-wrap rounded-xl bg-black/40 p-3 font-code text-xs text-slate-200">
              {session.output_preview}
            </pre>
          )}
          {session.result_url && /^https?:\/\//i.test(session.result_url) && (
            <a href={session.result_url} target="_blank" rel="noreferrer" className="hud-btn mt-4">
              <ExternalLink className="h-4 w-4" />
              Open result
            </a>
          )}
        </section>
      ) : (
        <PanelMessage>
          Nothing running. When JARVIS opens apps, searches or works on files, you can follow each step here.
        </PanelMessage>
      )}

      <section>
        <h3 className="mb-2 text-[15px] font-semibold text-white">Reminders</h3>
        {reminders.length === 0 ? (
          <PanelMessage>None set. Try &ldquo;Remind me to call Omar in 20 minutes.&rdquo;</PanelMessage>
        ) : (
          <ul className="space-y-2">
            {reminders.map((r) => (
              <li key={r.id} className="hud-row flex items-start gap-3 px-3 py-2.5">
                <Bell className="mt-0.5 h-4 w-4 shrink-0 text-hud-amber" />
                <div className="min-w-0">
                  <p dir="auto" className="break-words text-[13px] text-white">
                    {r.message}
                  </p>
                  {r.due_local && <p className="mt-0.5 text-xs text-slate-400">{r.due_local}</p>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
