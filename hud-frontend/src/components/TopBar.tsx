"use client";

import { Bell, TriangleAlert, VolumeX } from "lucide-react";
import type { ModelStatusPayload, SystemMetricsPayload } from "@/hooks/useJarvisSocket";
import { modelName } from "@/lib/labels";
import { DragStrip, useIsDesktopApp, WindowButtons } from "@/components/WindowFrame";

export interface TopBarProps {
  connected: boolean;
  audioUnlocked: boolean;
  onUnlockAudio: () => void;
  metrics: SystemMetricsPayload | null;
  modelStatus: ModelStatusPayload | null;
  pendingReminders: number;
  onOpenActivity: () => void;
  onOpenSystem: () => void;
}

const RADIUS = 15;
const TRACK = 2 * Math.PI * RADIUS * 0.75; // three-quarter dial

function Dial({ label, percent, detail }: { label: string; percent: number; detail: string }) {
  const pct = Math.max(0, Math.min(100, Math.round(percent)));
  const color = pct >= 90 ? "#ff3344" : pct >= 75 ? "#ffaa00" : "var(--accent)";
  return (
    <span className="flex items-center gap-1.5" title={detail}>
      <span className="relative h-9 w-9">
        <svg viewBox="0 0 36 36" className="h-9 w-9 rotate-[135deg]" aria-hidden="true">
          <circle
            cx="18"
            cy="18"
            r={RADIUS}
            fill="none"
            stroke="rgba(148,197,226,0.18)"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeDasharray={`${TRACK} 200`}
          />
          <circle
            cx="18"
            cy="18"
            r={RADIUS}
            fill="none"
            stroke={color}
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeDasharray={`${(TRACK * Math.max(pct, 1)) / 100} 200`}
            style={{ transition: "stroke-dasharray 600ms ease", filter: `drop-shadow(0 0 4px ${color})` }}
          />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center text-[11px] tabular-nums text-white">
          {pct}
        </span>
      </span>
      <span className="hidden text-xs text-slate-300 lg:inline">{label}</span>
    </span>
  );
}

/** Who JARVIS is and how the laptop is doing. Details live in the System panel, one click away. */
export function TopBar({
  connected,
  audioUnlocked,
  onUnlockAudio,
  metrics,
  modelStatus,
  pendingReminders,
  onOpenActivity,
  onOpenSystem,
}: TopBarProps) {
  const totalMb = metrics?.total_mb ?? 0;
  const usedMb = metrics?.used_mb ?? 0;
  const isDesktopApp = useIsDesktopApp();

  return (
    <>
    {isDesktopApp && <DragStrip />}
    <header className="pointer-events-none relative z-30 flex items-start justify-between gap-3 px-4 pt-3 sm:px-6 sm:pt-4">
      <div className="pointer-events-auto flex flex-wrap items-center gap-2">
        <div className="hud-glass flex h-11 items-center gap-3 rounded-2xl px-4">
          <span className="text-[15px] font-semibold tracking-[0.18em] text-white">J.A.R.V.I.S.</span>
          <span className="flex items-center gap-1.5 text-[13px]" role="status">
            <span
              className={`h-2 w-2 rounded-full ${connected ? "bg-hud-emerald shadow-hud-emerald" : "animate-pulse bg-rose-400"}`}
            />
            <span className={connected ? "text-emerald-200" : "text-rose-200"}>
              {connected ? "Online" : "Reconnecting"}
            </span>
          </span>
        </div>
        {!audioUnlocked && (
          <button type="button" onClick={onUnlockAudio} className="hud-btn !min-h-[44px] !border-hud-amber/60 !text-amber-100">
            <VolumeX className="h-4 w-4" />
            Turn on his voice
          </button>
        )}
      </div>

      <div className="pointer-events-auto flex flex-wrap items-center justify-end gap-2">
        {modelStatus?.is_fallback && (
          <button
            type="button"
            onClick={onOpenSystem}
            className="hud-btn !min-h-[44px] !border-hud-amber/60 !text-amber-100"
            title={`${modelName(modelStatus.primary_model)} didn't answer, so JARVIS is using ${modelName(modelStatus.active_model)}`}
          >
            <TriangleAlert className="h-4 w-4 text-hud-amber" />
            <span className="hidden sm:inline">Using backup model</span>
          </button>
        )}
        {pendingReminders > 0 && (
          <button type="button" onClick={onOpenActivity} className="hud-btn !min-h-[44px]" title="Show reminders">
            <Bell className="h-4 w-4 text-hud-amber" />
            <span className="tabular-nums">{pendingReminders}</span>
            <span className="hidden sm:inline">{pendingReminders === 1 ? "reminder" : "reminders"}</span>
          </button>
        )}
        {metrics && (
          <button
            type="button"
            onClick={onOpenSystem}
            aria-label="Laptop status. Open system details"
            className="hud-glass flex h-11 items-center gap-3 rounded-2xl px-3 transition hover:brightness-125"
          >
            {totalMb > 0 && (
              <Dial
                label="GPU memory"
                percent={(usedMb / totalMb) * 100}
                detail={`GPU memory: ${(usedMb / 1024).toFixed(1)} of ${(totalMb / 1024).toFixed(1)} GB`}
              />
            )}
            {typeof metrics.cpu_percent === "number" && (
              <Dial label="CPU" percent={metrics.cpu_percent} detail={`CPU: ${Math.round(metrics.cpu_percent)}%`} />
            )}
            {typeof metrics.ram_percent === "number" && (
              <Dial label="RAM" percent={metrics.ram_percent} detail={`RAM: ${Math.round(metrics.ram_percent)}%`} />
            )}
          </button>
        )}
        {isDesktopApp && <WindowButtons />}
      </div>
    </header>
    </>
  );
}
