"use client";

import { Minus, X } from "lucide-react";
import { useEffect, useState } from "react";

interface TauriInternals {
  invoke: (command: string, args?: Record<string, unknown>) => Promise<unknown>;
}

function tauri(): TauriInternals | undefined {
  return (window as unknown as { __TAURI_INTERNALS__?: TauriInternals }).__TAURI_INTERNALS__;
}

/** True inside the desktop app, false in a browser tab. */
export function useIsDesktopApp(): boolean {
  const [isDesktop, setIsDesktop] = useState(false);
  useEffect(() => setIsDesktop(Boolean(tauri())), []);
  return isDesktop;
}

const windowAction = (action: "minimize" | "hide") =>
  void tauri()?.invoke(`plugin:window|${action}`, { label: "main" }).catch((err) => console.error(err));

/** The desktop window has no title bar, so the empty space along the top moves it (double-click maximizes). */
export function DragStrip() {
  return <div data-tauri-drag-region className="absolute inset-x-0 top-0 z-[25] h-[68px] cursor-grab active:cursor-grabbing" />;
}

export function WindowButtons() {
  return (
    <div className="hud-glass flex h-11 items-center gap-0.5 rounded-2xl px-1.5">
      <button type="button" onClick={() => windowAction("minimize")} aria-label="Minimize" title="Minimize" className="hud-icon-btn">
        <Minus className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={() => windowAction("hide")}
        aria-label="Hide the HUD"
        title="Hide. Bring it back with Alt+Space or the tray icon"
        className="hud-icon-btn"
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
