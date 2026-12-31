"use client";

import { Bell, CheckCircle2, Globe, Info, Loader2, TriangleAlert, X } from "lucide-react";
import type { AntigravityReportPayload, HudNotice } from "@/hooks/useJarvisSocket";

export interface NoticesProps {
  notices: HudNotice[];
  onDismiss: (id: number) => void;
  report: AntigravityReportPayload | null;
  onDismissReport: () => void;
}

const NOTICE_STYLE: Record<HudNotice["kind"], { icon: typeof Bell; color: string }> = {
  reminder: { icon: Bell, color: "#ffaa00" },
  monitor: { icon: Globe, color: "#00ff88" },
  error: { icon: TriangleAlert, color: "#ff5c6a" },
  info: { icon: Info, color: "#00f0ff" },
};

const cardClass =
  "hud-glass animate-hud-drop pointer-events-auto flex w-full items-start gap-3 rounded-2xl px-4 py-3";

/** Everything that needs attention appears here, in one place, and stays until dismissed. */
export function Notices({ notices, onDismiss, report, onDismissReport }: NoticesProps) {
  if (notices.length === 0 && !report) return null;

  const reportStatus = String(report?.status || "COMPLETED").toUpperCase();
  const reportRunning = reportStatus === "DISPATCHED";
  const reportFailed = reportStatus === "ERROR";
  const reportColor = reportRunning ? "#ffaa00" : reportFailed ? "#ff5c6a" : "#00ff88";
  const ReportIcon = reportRunning ? Loader2 : reportFailed ? TriangleAlert : CheckCircle2;
  const files = report?.changed_files?.length ? report.changed_files : report?.files_modified || [];

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed left-1/2 top-[72px] z-40 flex w-[min(92vw,520px)] -translate-x-1/2 flex-col gap-2 lg:left-[calc((100vw-var(--dock))/2)]"
    >
      {report && (
        <div className={cardClass} style={{ ["--accent" as string]: reportColor }}>
          <ReportIcon
            className={`mt-0.5 h-5 w-5 shrink-0 ${reportRunning ? "animate-spin" : ""}`}
            style={{ color: reportColor }}
          />
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-white">
              {reportRunning ? "Antigravity is working" : reportFailed ? "Antigravity hit a problem" : "Antigravity finished"}
              {report.workspace ? ` on ${report.workspace}` : ""}
            </p>
            {report.task_title && <p className="mt-0.5 truncate text-[13px] text-cyan-100">{report.task_title}</p>}
            <p className="mt-1 line-clamp-4 text-[13px] leading-relaxed text-slate-200">{report.summary}</p>
            {files.length > 0 && (
              <p className="mt-1 truncate font-code text-xs text-emerald-200">{files.slice(0, 6).join(", ")}</p>
            )}
          </div>
          <button type="button" onClick={onDismissReport} aria-label="Dismiss" className="hud-icon-btn -mr-2 -mt-1">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}
      {notices.map((n) => {
        const { icon: Icon, color } = NOTICE_STYLE[n.kind];
        return (
          <div key={n.id} className={cardClass} style={{ ["--accent" as string]: color }}>
            <Icon className="mt-0.5 h-5 w-5 shrink-0" style={{ color }} />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-white">{n.title}</p>
              {n.body && (
                <p dir="auto" className="mt-0.5 line-clamp-5 whitespace-pre-line text-[13px] leading-relaxed text-slate-200">
                  {n.body}
                </p>
              )}
            </div>
            <button type="button" onClick={() => onDismiss(n.id)} aria-label="Dismiss" className="hud-icon-btn -mr-2 -mt-1">
              <X className="h-4 w-4" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
