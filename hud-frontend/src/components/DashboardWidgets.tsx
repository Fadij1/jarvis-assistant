"use client";

import React, { useEffect, useState } from "react";
import { Calendar, CheckSquare, Cpu, SlidersHorizontal } from "lucide-react";

interface DashboardWidgetsProps {
  visibleWidgets: {
    schedule: boolean;
    tasks: boolean;
    telemetry: boolean;
  };
  onToggleWidget: (key: "schedule" | "tasks" | "telemetry") => void;
  vramSummary: string;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

export function DashboardWidgets({
  visibleWidgets,
  onToggleWidget,
  vramSummary,
}: DashboardWidgetsProps) {
  const [configOpen, setConfigOpen] = useState(false);
  const [eventsCount, setEventsCount] = useState(0);
  const [topTasks, setTopTasks] = useState<Array<{ id: string; title: string; priority: string }>>([]);

  useEffect(() => {
    const load = async () => {
      try {
        const resp = await fetch(`${BACKEND_HTTP}/api/planner`);
        if (resp.ok) {
          const data = await resp.json();
          setEventsCount(Array.isArray(data.events) ? data.events.length : 0);
          const pending = Array.isArray(data.tasks)
            ? data.tasks.filter((t: { status: string }) => t.status === "pending").slice(0, 3)
            : [];
          setTopTasks(pending);
        }
      } catch {
        // ignore offline backend error
      }
    };
    void load();
    const timer = window.setInterval(load, 30000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="pointer-events-auto relative z-10 mx-auto mb-2 flex w-full max-w-5xl flex-wrap items-start justify-center gap-2.5 px-4">
      {visibleWidgets.schedule && (
        <div className="glass-panel flex items-center gap-2 rounded-xl border border-hud-cyan/30 px-3 py-1.5 font-mono text-[11px] text-cyan-100">
          <Calendar className="h-3.5 w-3.5 text-hud-cyan" />
          <span>{eventsCount} scheduled event(s)</span>
        </div>
      )}

      {visibleWidgets.tasks && (
        <div className="glass-panel flex items-center gap-2 rounded-xl border border-hud-emerald/30 px-3 py-1.5 font-mono text-[11px] text-emerald-100">
          <CheckSquare className="h-3.5 w-3.5 text-hud-emerald" />
          <span>
            {topTasks.length > 0
              ? `Next: ${topTasks[0].title} [${topTasks[0].priority}]`
              : "No pending tasks"}
          </span>
        </div>
      )}

      {visibleWidgets.telemetry && (
        <div className="glass-panel flex items-center gap-2 rounded-xl border border-slate-700 px-3 py-1.5 font-mono text-[11px] text-slate-300">
          <Cpu className="h-3.5 w-3.5 text-hud-cyan" />
          <span>{vramSummary || "System Ready"}</span>
        </div>
      )}

      <div className="relative">
        <button
          type="button"
          onClick={() => setConfigOpen((prev) => !prev)}
          className="flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-900/70 px-2.5 py-1.5 font-mono text-[11px] text-slate-300 hover:border-hud-cyan/50"
          title="Customize Dashboard Widgets"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          WIDGETS
        </button>
        {configOpen && (
          <div className="glass-panel absolute bottom-full right-0 mb-2 w-48 rounded-xl border border-hud-cyan/40 p-2.5 font-mono text-xs text-slate-200 shadow-xl">
            <div className="mb-1.5 text-[10px] text-cyan-300">TOGGLE HUD WIDGETS</div>
            {(["schedule", "tasks", "telemetry"] as const).map((k) => (
              <label key={k} className="flex cursor-pointer items-center justify-between py-1 capitalize">
                <span>{k}</span>
                <input
                  type="checkbox"
                  checked={visibleWidgets[k]}
                  onChange={() => onToggleWidget(k)}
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
