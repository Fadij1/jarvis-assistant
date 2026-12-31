"use client";

import { ReactNode, useEffect, useRef, useState } from "react";
import { Activity, Bot, Brain, FolderOpen, Layers, SlidersHorizontal, X } from "lucide-react";

export type PanelId = "activity" | "visuals" | "memory" | "agents" | "files" | "system";

const PANELS: { id: PanelId; label: string; icon: typeof Activity }[] = [
  { id: "activity", label: "Activity", icon: Activity },
  { id: "visuals", label: "Visuals", icon: Layers },
  { id: "memory", label: "Memory", icon: Brain },
  { id: "agents", label: "Agents", icon: Bot },
  { id: "files", label: "Files", icon: FolderOpen },
  { id: "system", label: "System", icon: SlidersHorizontal },
];

export interface SideRailProps {
  active: PanelId | null;
  onSelect: (id: PanelId) => void;
  working: boolean;
  hasVisual: boolean;
}

export function SideRail({ active, onSelect, working, hasVisual }: SideRailProps) {
  return (
    <nav
      aria-label="Panels"
      className="hud-glass pointer-events-auto z-30 flex w-full max-w-2xl justify-between rounded-2xl p-1.5 lg:fixed lg:right-4 lg:top-1/2 lg:w-[72px] lg:-translate-y-1/2 lg:flex-col lg:gap-1"
    >
      {PANELS.map(({ id, label, icon: Icon }) => {
        const isActive = active === id;
        const disabled = id === "visuals" && !hasVisual;
        return (
          <button
            key={id}
            data-rail={id}
            type="button"
            onClick={() => onSelect(id)}
            disabled={disabled}
            aria-expanded={isActive}
            title={disabled ? "Diagrams and charts JARVIS draws will show here" : undefined}
            className={`relative flex flex-1 flex-col items-center gap-1 rounded-xl px-1 py-2 text-xs transition-colors disabled:opacity-35 ${
              isActive ? "text-white" : "text-slate-300 enabled:hover:bg-white/[0.07] enabled:hover:text-white"
            }`}
            style={isActive ? { background: "color-mix(in srgb, var(--accent) 22%, transparent)" } : undefined}
          >
            <Icon className="h-5 w-5" style={isActive ? { color: "var(--accent)" } : undefined} />
            {label}
            {id === "activity" && working && (
              <span className="absolute right-3 top-1.5 h-2 w-2 animate-pulse rounded-full bg-hud-emerald shadow-hud-emerald" />
            )}
          </button>
        );
      })}
    </nav>
  );
}

export interface DrawerProps {
  id: PanelId;
  title: string;
  wide?: boolean;
  onClose: () => void;
  children: ReactNode;
}

/** The single side panel. Only one topic is open at a time, and the core stays visible beside it. */
export function Drawer({ id, title, wide, onClose, children }: DrawerProps) {
  const panelRef = useRef<HTMLElement | null>(null);
  const [opener] = useState(() => (typeof document === "undefined" ? null : document.activeElement));

  useEffect(() => {
    panelRef.current?.focus({ preventScroll: true });
    // Opened from the keyboard: hand focus back to the same button on close
    return () => {
      if (opener instanceof HTMLElement && opener.dataset.rail === id) opener.focus({ preventScroll: true });
    };
  }, [id, opener]);

  return (
    <section
      ref={panelRef}
      tabIndex={-1}
      aria-label={title}
      className={`hud-glass hud-edge-light animate-hud-slide-right pointer-events-auto fixed inset-x-3 bottom-[168px] top-[72px] z-30 flex flex-col rounded-2xl !outline-none lg:inset-x-auto lg:bottom-6 lg:right-[104px] lg:top-20 ${
        wide ? "lg:w-[min(600px,46vw)]" : "lg:w-[min(440px,42vw)]"
      }`}
    >
      <div className="flex items-center justify-between pb-2 pl-5 pr-3 pt-3">
        <h2 className="text-lg font-semibold text-white">{title}</h2>
        <button type="button" onClick={onClose} aria-label={`Close ${title}`} title="Close (Esc)" className="hud-icon-btn">
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col px-5 pb-5">{children}</div>
    </section>
  );
}

export interface TabsProps<T extends string> {
  tabs: { id: T; label: string }[];
  active: T;
  onChange: (id: T) => void;
}

export function Tabs<T extends string>({ tabs, active, onChange }: TabsProps<T>) {
  return (
    <div role="tablist" className="mb-3 flex gap-5 border-b border-slate-600/40">
      {tabs.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          aria-selected={active === t.id}
          onClick={() => onChange(t.id)}
          className={`-mb-px border-b-2 pb-2 pt-1 text-sm transition-colors ${
            active === t.id ? "text-white" : "border-transparent text-slate-400 hover:text-white"
          }`}
          style={active === t.id ? { borderColor: "var(--accent)" } : undefined}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function PanelMessage({ children, tone = "empty" }: { children: ReactNode; tone?: "empty" | "error" }) {
  return (
    <p
      role={tone === "error" ? "alert" : undefined}
      className={`rounded-xl px-4 py-3 text-[13px] leading-relaxed ${
        tone === "error" ? "bg-rose-500/15 text-rose-100 ring-1 ring-rose-400/50" : "bg-white/[0.04] text-slate-300"
      }`}
    >
      {children}
    </p>
  );
}
