"use client";

import { useEffect, useRef, useState } from "react";
import type { WordBoundaryItem } from "@/hooks/useJarvisSocket";

export interface LiveCaptionsProps {
  speaking: boolean;
  userTranscript: string;
  assistantText: string;
  wordBoundaries: WordBoundaryItem[];
  getPlaybackElapsedMs: () => number;
}

/** Last word that has started, or -1 before the first one. */
function findActiveWord(words: WordBoundaryItem[], elapsedMs: number): number {
  let idx = -1;
  for (let i = 0; i < words.length && words[i].offset_ms <= elapsedMs; i++) idx = i;
  return idx;
}

/**
 * Word-level synchronized subtitles driven by TTS_WORD_BOUNDARY events
 * and AudioContext currentTime, with RTL/LTR bilingual user transcript display.
 */
export function LiveCaptions({
  speaking,
  userTranscript,
  assistantText,
  wordBoundaries,
  getPlaybackElapsedMs,
}: LiveCaptionsProps) {
  const [activeIdx, setActiveIdx] = useState(-1);
  const activeWordRef = useRef<HTMLSpanElement | null>(null);

  useEffect(() => {
    if (!speaking) {
      setActiveIdx(-1);
      return;
    }
    let rafId = 0;
    const update = () => {
      setActiveIdx(findActiveWord(wordBoundaries, getPlaybackElapsedMs()));
      rafId = window.requestAnimationFrame(update);
    };
    rafId = window.requestAnimationFrame(update);
    return () => window.cancelAnimationFrame(rafId);
  }, [speaking, wordBoundaries, getPlaybackElapsedMs]);

  // Long replies scroll along with his voice
  useEffect(() => {
    activeWordRef.current?.scrollIntoView({ block: "nearest" });
  }, [activeIdx]);

  if (!userTranscript && !assistantText) return null;

  const followVoice = speaking && wordBoundaries.length > 0;

  return (
    <div className="pointer-events-auto w-full max-w-2xl px-2 text-center">
      {userTranscript && (
        <p dir="auto" className="mb-1 truncate text-sm text-slate-300" title={userTranscript}>
          {userTranscript}
        </p>
      )}
      {(followVoice || assistantText) && (
        <p
          dir="auto"
          aria-live="polite"
          className="max-h-[4.9em] overflow-y-auto text-balance text-lg leading-relaxed text-white [text-shadow:0_1px_12px_#030812,0_0_3px_#030812]"
        >
          {followVoice
            ? wordBoundaries.map((item, idx) => (
                <span
                  key={`${idx}-${item.offset_ms}`}
                  ref={idx === activeIdx ? activeWordRef : undefined}
                  className="transition-colors duration-150"
                  style={
                    idx === activeIdx
                      ? { color: "var(--accent)", textShadow: "0 0 14px var(--accent)" }
                      : idx > activeIdx
                        ? { color: "#8fa9ba" }
                        : undefined
                  }
                >
                  {item.word}{" "}
                </span>
              ))
            : assistantText}
        </p>
      )}
    </div>
  );
}
