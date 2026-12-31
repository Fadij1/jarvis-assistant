"use client";

import { useEffect, useState } from "react";
import type { ModelStatusPayload, SystemMetricsPayload } from "@/hooks/useJarvisSocket";
import { backendJson, errorText, postJson } from "@/lib/backend";
import { modelName } from "@/lib/labels";
import { PanelMessage } from "@/components/SideRail";

export interface SystemPanelProps {
  metrics: SystemMetricsPayload | null;
  modelStatus: ModelStatusPayload | null;
  webglRenderer: string;
  showBackdrop: boolean;
  onToggleBackdrop: () => void;
  onClearConversation: () => boolean;
}

const SHORTCUTS: [string, string][] = [
  ["Space", "Talk"],
  ["/", "Type a message"],
  ["M", "Turn the mic on or off"],
  ["Esc", "Stop him talking, or close this panel"],
  ["Alt + Space", "Talk from anywhere (desktop app)"],
];

function Meter({ label, percent, value }: { label: string; percent: number; value: string }) {
  const pct = Math.max(0, Math.min(100, percent));
  const color = pct >= 90 ? "#ff3344" : pct >= 75 ? "#ffaa00" : "var(--accent)";
  return (
    <div>
      <div className="flex items-baseline justify-between text-[13px]">
        <span className="text-slate-300">{label}</span>
        <span className="tabular-nums text-white">{value}</span>
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-700/50">
        <div
          className="h-full rounded-full transition-[width] duration-500"
          style={{ width: `${pct}%`, background: color, boxShadow: `0 0 10px ${color}` }}
        />
      </div>
    </div>
  );
}

function Switch({ label, on, disabled, onChange }: { label: string; on: boolean; disabled?: boolean; onChange: () => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      disabled={disabled}
      onClick={onChange}
      className="flex w-full items-center justify-between gap-3 rounded-lg py-2 text-left text-sm text-white disabled:opacity-50"
    >
      {label}
      <span
        className="relative h-6 w-11 shrink-0 rounded-full transition-colors"
        style={{ background: on ? "var(--accent)" : "rgba(148,197,226,0.25)" }}
      >
        <span
          className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white transition-transform ${on ? "translate-x-5" : ""}`}
        />
      </span>
    </button>
  );
}

export function SystemPanel({
  metrics,
  modelStatus,
  webglRenderer,
  showBackdrop,
  onToggleBackdrop,
  onClearConversation,
}: SystemPanelProps) {
  const [autostart, setAutostart] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    backendJson<{ enabled?: boolean }>("/api/autostart")
      .then((d) => setAutostart(Boolean(d.enabled)))
      .catch(() => setAutostart(null));
  }, []);

  const toggleAutostart = async () => {
    setBusy(true);
    setError("");
    const wanted = !autostart;
    try {
      const res = await postJson<{ enabled?: boolean }>("/api/autostart/toggle", { enabled: wanted });
      setAutostart(Boolean(res.enabled));
      if (Boolean(res.enabled) !== wanted) {
        setError("Windows didn't allow that change. Start the backend as administrator, then try again.");
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const clearConversation = () => {
    if (!confirmClear) {
      setConfirmClear(true);
      return;
    }
    setConfirmClear(false);
    if (!onClearConversation()) setError("JARVIS is offline, so nothing was deleted.");
  };

  const totalMb = metrics?.total_mb ?? 0;
  const usedMb = metrics?.used_mb ?? 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto pr-1">
      {error && <PanelMessage tone="error">{error}</PanelMessage>}

      <section className="space-y-3">
        {metrics ? (
          <>
            {totalMb > 0 && (
              <Meter
                label="GPU memory"
                percent={(usedMb / totalMb) * 100}
                value={`${(usedMb / 1024).toFixed(1)} of ${(totalMb / 1024).toFixed(1)} GB`}
              />
            )}
            {typeof metrics.gpu_util_percent === "number" && totalMb > 0 && (
              <Meter label="GPU load" percent={metrics.gpu_util_percent} value={`${metrics.gpu_util_percent}%`} />
            )}
            {typeof metrics.cpu_percent === "number" && (
              <Meter label="CPU" percent={metrics.cpu_percent} value={`${Math.round(metrics.cpu_percent)}%`} />
            )}
            {typeof metrics.ram_percent === "number" && (
              <Meter label="RAM" percent={metrics.ram_percent} value={`${Math.round(metrics.ram_percent)}%`} />
            )}
            <p className="text-xs leading-relaxed text-slate-400">
              {metrics.gpu_name}
              {metrics.gpu_temp_c ? ` at ${metrics.gpu_temp_c}°C` : ""}
              {webglRenderer && !/nvidia|geforce|rtx/i.test(webglRenderer)
                ? ". This window is drawn by your slower built-in graphics."
                : ""}
            </p>
          </>
        ) : (
          <PanelMessage>Laptop stats appear here once JARVIS is online.</PanelMessage>
        )}
      </section>

      <section>
        <h3 className="mb-1.5 text-[15px] font-semibold text-white">AI model</h3>
        {modelStatus ? (
          <p className="text-[13px] leading-relaxed text-slate-300">
            <span className="text-white">{modelName(modelStatus.active_model)}</span>
            {modelStatus.latency_ms ? `, last answer in ${(modelStatus.latency_ms / 1000).toFixed(1)}s` : ""}
            {modelStatus.is_fallback && (
              <span className="mt-1 block text-amber-200">
                Backup in use because {modelName(modelStatus.primary_model)} didn&apos;t answer.
                {modelStatus.fallback_reason && (
                  <span className="mt-1 block break-words font-code text-xs text-slate-400">{modelStatus.fallback_reason}</span>
                )}
              </span>
            )}
          </p>
        ) : (
          <p className="text-[13px] text-slate-400">Not known yet.</p>
        )}
      </section>

      <section>
        <h3 className="mb-1 text-[15px] font-semibold text-white">Settings</h3>
        <Switch
          label="Start JARVIS with Windows"
          on={Boolean(autostart)}
          disabled={autostart === null || busy}
          onChange={() => void toggleAutostart()}
        />
        <Switch label="Dark grid background" on={showBackdrop} onChange={onToggleBackdrop} />
        <button
          type="button"
          data-keep-focus
          onClick={clearConversation}
          onBlur={() => setConfirmClear(false)}
          className={`hud-btn mt-2 w-full ${confirmClear ? "!border-rose-400/70 !text-rose-100" : ""}`}
        >
          {confirmClear ? "Delete all conversations for good" : "Clear conversations"}
        </button>
        <p className="mt-1.5 text-xs text-slate-400">Deletes every saved conversation. Facts in Memory are kept.</p>
      </section>

      <section>
        <h3 className="mb-2 text-[15px] font-semibold text-white">Shortcuts</h3>
        <dl className="space-y-2 text-[13px]">
          {SHORTCUTS.map(([keys, what]) => (
            <div key={keys} className="flex items-center justify-between gap-4">
              <dt className="text-slate-300">{what}</dt>
              <dd className="shrink-0 rounded-md border border-slate-500/50 bg-black/30 px-2 py-0.5 text-xs text-white">{keys}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}
