"use client";

import React, { useEffect, useState } from "react";
import { BellRing, Cpu, Globe, SlidersHorizontal } from "lucide-react";

interface DashboardWidgetsProps {
  vramSummary: string;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

/**
 * Toggleable HUD widget strip (expanded/configured via the WIDGETS button, persisted in localStorage).
 */
export function DashboardWidgets({ vramSummary }: DashboardWidgetsProps) {
  const [widgetsExpanded, setWidgetsExpanded] = useState(false);
  const [configOpen, setConfigOpen] = useState(false);
  const [visibleWidgets, setVisibleWidgets] = useState<{
    reminders: boolean;
    monitors: boolean;
    telemetry: boolean;
  }>({
    reminders: true,
    monitors: true,
    telemetry: true,
  });
  const [pendingReminders, setPendingReminders] = useState(0);
  const [monitoredSites, setMonitoredSites] = useState(0);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem("jarvis_dashboard_widgets_v2");
      if (saved) {
        const parsed = JSON.parse(saved);
        if (typeof parsed.expanded === "boolean") setWidgetsExpanded(parsed.expanded);
        if (parsed.visible && typeof parsed.visible === "object") setVisibleWidgets(parsed.visible);
      }
    } catch {
      // ignore storage errors
    }
  }, []);

  const persistState = (
    expanded: boolean,
    visible: { reminders: boolean; monitors: boolean; telemetry: boolean }
  ) => {
    try {
      window.localStorage.setItem("jarvis_dashboard_widgets_v2", JSON.stringify({ expanded, visible }));
    } catch {
      // ignore storage errors
    }
  };

  const toggleWidget = (key: "reminders" | "monitors" | "telemetry") => {
    setVisibleWidgets((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      persistState(widgetsExpanded, next);
      return next;
    });
  };

  useEffect(() => {
    if (!widgetsExpanded) return;
    const load = async () => {
      try {
        const [remResp, agResp] = await Promise.all([
          fetch(`${BACKEND_HTTP}/api/reminders`),
          fetch(`${BACKEND_HTTP}/api/agents`),
        ]);
        if (remResp.ok) {
          const d = await remResp.json();
          setPendingReminders(Number(d.pending_count || 0));
        }
        if (agResp.ok) {
          const d = await agResp.json();
          setMonitoredSites(Array.isArray(d.monitors) ? d.monitors.length : 0);
        }
      } catch {
        // ignore offline backend
      }
    };
    void load();
    const timer = window.setInterval(load, 25000);
    return () => window.clearInterval(timer);
  }, [widgetsExpanded]);

  return (
    <div className="pointer-events-auto relative z-20 mx-auto flex flex-wrap items-center justify-center gap-2 px-4">
      {widgetsExpanded && visibleWidgets.reminders && (
        <div className="glass-panel flex items-center gap-1.5 rounded-xl border border-hud-amber/35 px-3 py-1 font-mono text-[11px] text-amber-100">
          <BellRing className="h-3.5 w-3.5 text-hud-amber" />
          <span>{pendingReminders} reminder(s)</span>
        </div>
      )}

      {widgetsExpanded && visibleWidgets.monitors && (
        <div className="glass-panel flex items-center gap-1.5 rounded-xl border border-hud-emerald/35 px-3 py-1 font-mono text-[11px] text-emerald-100">
          <Globe className="h-3.5 w-3.5 text-hud-emerald" />
          <span>{monitoredSites} site monitor(s)</span>
        </div>
      )}

      {widgetsExpanded && visibleWidgets.telemetry && (
        <div className="glass-panel flex items-center gap-1.5 rounded-xl border border-hud-cyan/30 px-3 py-1 font-mono text-[11px] text-cyan-100">
          <Cpu className="h-3.5 w-3.5 text-hud-cyan" />
          <span>{vramSummary || "System Ready"}</span>
        </div>
      )}

      <div className="relative flex items-center gap-1">
        <button
          type="button"
          onClick={() => {
            const nextExp = !widgetsExpanded;
            setWidgetsExpanded(nextExp);
            persistState(nextExp, visibleWidgets);
          }}
          className={`flex items-center gap-1 rounded-xl border px-2.5 py-1 font-mono text-[11px] transition ${
            widgetsExpanded
              ? "border-hud-cyan/60 bg-hud-cyan/15 text-cyan-200"
              : "border-slate-700 bg-slate-900/70 text-slate-300 hover:border-hud-cyan/40"
          }`}
          title="Toggle HUD Mini Widgets"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          WIDGETS
        </button>

        {widgetsExpanded && (
          <button
            type="button"
            onClick={() => setConfigOpen((prev) => !prev)}
            className="rounded-xl border border-slate-700 bg-slate-900/70 px-2 py-1 font-mono text-[10px] text-slate-300 hover:border-hud-cyan/40"
            title="Choose which widgets to show"
          >
            {configOpen ? "HIDE" : "FILTER"}
          </button>
        )}

        {widgetsExpanded && configOpen && (
          <div className="glass-panel absolute bottom-full right-0 mb-2 w-48 rounded-xl border border-hud-cyan/40 p-2.5 font-mono text-xs text-slate-200 shadow-xl">
            <div className="mb-1.5 text-[10px] text-cyan-300">TOGGLE WIDGETS</div>
            {(["reminders", "monitors", "telemetry"] as const).map((k) => (
              <label key={k} className="flex cursor-pointer items-center justify-between py-1 capitalize">
                <span>{k}</span>
                <input
                  type="checkbox"
                  checked={visibleWidgets[k]}
                  onChange={() => toggleWidget(k)}
                  className="accent-cyan-400"
                />
              </label>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
