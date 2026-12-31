"use client";

import { FormEvent, KeyboardEvent, RefObject, useRef, useState } from "react";
import { ArrowUp, Mic, MicOff, Square } from "lucide-react";
import type { HudState } from "@/lib/labels";

export interface CommandBarProps {
  state: HudState;
  muted: boolean;
  /** True when no microphone or speech model is available, whatever the mute setting. */
  cannotHear: boolean;
  inputRef: RefObject<HTMLInputElement>;
  showSuggestions: boolean;
  onTalk: () => void;
  onToggleMute: () => void;
  onStop: () => void;
  /** Returns false when the message could not be sent, so the text stays in the box. */
  onSend: (text: string) => boolean;
}

const SUGGESTIONS = ["What's on my screen?", "What's running on my laptop?", "What's the weather today?"];
const HISTORY_LIMIT = 20;

/** The one place to give JARVIS a command, by voice or by typing. Always on screen. */
export function CommandBar({
  state,
  muted,
  cannotHear,
  inputRef,
  showSuggestions,
  onTalk,
  onToggleMute,
  onStop,
  onSend,
}: CommandBarProps) {
  const [text, setText] = useState("");
  const historyRef = useRef<string[]>([]);
  const historyPosRef = useRef(-1);

  const send = (value: string) => {
    const clean = value.trim();
    if (!clean || !onSend(clean)) return;
    historyRef.current = [clean, ...historyRef.current.filter((h) => h !== clean)].slice(0, HISTORY_LIMIT);
    historyPosRef.current = -1;
    setText("");
  };

  const handleSubmit = (ev: FormEvent) => {
    ev.preventDefault();
    send(text);
  };

  // Up and Down bring back earlier messages, as in a terminal
  const handleKeyDown = (ev: KeyboardEvent<HTMLInputElement>) => {
    if (ev.key !== "ArrowUp" && ev.key !== "ArrowDown") return;
    const history = historyRef.current;
    const next = historyPosRef.current + (ev.key === "ArrowUp" ? 1 : -1);
    if (next < -1 || next >= history.length) return;
    ev.preventDefault();
    historyPosRef.current = next;
    setText(next === -1 ? "" : history[next]);
  };

  const listening = state === "LISTENING";
  const speaking = state === "SPEAKING";
  const offline = state === "OFFLINE";

  return (
    <div className="pointer-events-auto flex w-full max-w-2xl flex-col items-center gap-2.5">
      {showSuggestions && !offline && (
        <div className="flex flex-wrap items-center justify-center gap-2">
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" onClick={() => send(s)} className="hud-btn !rounded-full !px-4">
              {s}
            </button>
          ))}
        </div>
      )}

      <form onSubmit={handleSubmit} className="hud-glass flex w-full items-center gap-2 rounded-[28px] p-2">
        <button
          type="button"
          onClick={onTalk}
          disabled={offline}
          title={muted ? "Unmute and talk (Space)" : "Talk (Space)"}
          aria-label={muted ? "Unmute and talk" : "Talk to JARVIS"}
          className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-full border text-white transition-colors disabled:opacity-40 ${
            listening ? "animate-hud-listen" : ""
          }`}
          style={{
            borderColor: "var(--accent)",
            background: `radial-gradient(circle at 50% 35%, color-mix(in srgb, var(--accent) ${
              listening ? 75 : 45
            }%, transparent), color-mix(in srgb, var(--accent) 12%, #041022))`,
            boxShadow: listening ? undefined : "0 0 18px color-mix(in srgb, var(--accent) 40%, transparent)",
          }}
        >
          <Mic className="h-5 w-5" />
        </button>

        <input
          ref={inputRef}
          type="text"
          dir="auto"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          aria-label="Message JARVIS"
          placeholder={listening ? "Listening. Go ahead." : "Ask JARVIS in English or Arabic"}
          className="min-w-0 flex-1 bg-transparent px-2 text-[15px] text-white placeholder-slate-400 !outline-none"
        />

        <button
          type="button"
          onClick={onToggleMute}
          disabled={offline || cannotHear}
          aria-pressed={muted}
          title={cannotHear ? "JARVIS can't hear right now" : muted ? "Microphone is off. Turn it on (M)" : "Microphone is on. Turn it off (M)"}
          className={`flex h-10 items-center gap-1.5 rounded-full px-3 text-[13px] transition-colors disabled:opacity-40 ${
            muted && !cannotHear
              ? "bg-rose-500/25 text-rose-100 ring-1 ring-rose-400/70"
              : "text-slate-300 hover:bg-white/10 hover:text-white"
          }`}
        >
          {muted || cannotHear ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
          <span className="hidden sm:inline">{cannotHear ? "No mic" : muted ? "Mic off" : "Mic on"}</span>
        </button>

        {speaking && !text.trim() ? (
          <button
            type="button"
            onClick={onStop}
            title="Stop talking (Esc)"
            className="flex h-10 items-center gap-1.5 rounded-full bg-hud-amber/25 px-4 text-[13px] font-semibold text-amber-50 ring-1 ring-hud-amber/70 hover:bg-hud-amber/40"
          >
            <Square className="h-3.5 w-3.5 fill-current" />
            Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={!text.trim()}
            aria-label="Send"
            title="Send (Enter)"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-slate-950 transition-opacity disabled:opacity-25"
            style={{ background: "var(--accent)" }}
          >
            <ArrowUp className="h-5 w-5" strokeWidth={2.6} />
          </button>
        )}
      </form>
    </div>
  );
}
