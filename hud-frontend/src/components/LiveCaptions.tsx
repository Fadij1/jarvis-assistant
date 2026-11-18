"use client";

import { useEffect, useState } from "react";
import type { AssistantState, WordBoundaryItem } from "@/hooks/useJarvisSocket";

export interface LiveCaptionsProps {
  state: AssistantState;
  userTranscript: string;
  assistantText: string;
  wordBoundaries: WordBoundaryItem[];
  getPlaybackElapsedMs: () => number;
}

/**
 * Word-level synchronized subtitle renderer driven by TTS_WORD_BOUNDARY events
 * and AudioContext currentTime, with RTL/LTR bilingual user transcript display.
 */
export function LiveCaptions({
  state,
  userTranscript,
  assistantText,
  wordBoundaries,
  getPlaybackElapsedMs,
}: LiveCaptionsProps) {
  const [elapsedMs, setElapsedMs] = useState(0);

  useEffect(() => {
    if (state !== "SPEAKING" && wordBoundaries.length === 0) {
      setElapsedMs(0);
      return;
    }
    let rafId = 0;
    const update = () => {
      setElapsedMs(getPlaybackElapsedMs());
      rafId = window.requestAnimationFrame(update);
    };
    rafId = window.requestAnimationFrame(update);
    return () => window.cancelAnimationFrame(rafId);
  }, [state, wordBoundaries.length, getPlaybackElapsedMs]);

  if (!userTranscript && !assistantText && wordBoundaries.length === 0) {
    return null;
  }

  let activeIdx = -1;
  if (wordBoundaries.length > 0 && elapsedMs > 0) {
    for (let i = 0; i < wordBoundaries.length; i++) {
      const wb = wordBoundaries[i];
      if (elapsedMs >= wb.offset_ms && elapsedMs <= wb.offset_ms + wb.duration_ms + 90) {
        activeIdx = i;
        break;
      }
      if (elapsedMs >= wb.offset_ms) {
        activeIdx = i;
      }
    }
  }

  return (
    <div className="pointer-events-auto mx-auto w-full max-w-3xl px-4">
      <div className="rounded-2xl border border-hud-cyan/30 bg-[#050e1d]/80 px-6 py-3.5 backdrop-blur-xl shadow-hud-cyan transition-all duration-300">
        {userTranscript && (
          <div className="mb-1.5 flex items-center gap-2 text-xs text-cyan-300/80">
            <span className="shrink-0 rounded bg-hud-cyan/15 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-hud-cyan">
              YOU
            </span>
            <p
              dir="auto"
              className="truncate font-medium text-cyan-100/90"
            >
              {userTranscript}
            </p>
          </div>
        )}

        {(wordBoundaries.length > 0 || assistantText) && (
          <div className="flex items-start gap-2.5">
            <span className="mt-1 shrink-0 rounded bg-amber-400/15 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-amber-300">
              J.A.R.V.I.S.
            </span>
            <p className="text-base leading-relaxed tracking-wide text-slate-100">
              {wordBoundaries.length > 0
                ? wordBoundaries.map((item, idx) => {
                    const isActive = idx === activeIdx && state === "SPEAKING";
                    const isPast = activeIdx !== -1 && idx < activeIdx;
                    return (
                      <span
                        key={`${idx}-${item.offset_ms}`}
                        className={`inline-block mr-1.5 transition-all duration-100 ${
                          isActive
                            ? "text-hud-cyan font-semibold scale-105 drop-shadow-[0_0_10px_rgba(0,240,255,0.85)]"
                            : isPast
                              ? "text-slate-100"
                              : "text-slate-300/75"
                        }`}
                      >
                        {item.word}
                      </span>
                    );
                  })
                : assistantText}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
