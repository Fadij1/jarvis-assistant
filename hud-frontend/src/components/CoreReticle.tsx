"use client";

import { useEffect, useRef } from "react";
import { STATE_ACCENT, type HudState } from "@/lib/labels";

export interface CoreReticleProps {
  state: HudState;
  getSpectrum: () => Uint8Array | null;
  getFollowupFraction: () => number;
}

const TICKS = 132;
/** Opening at the bottom of the ring where the state label sits. */
const GAP = (62 * Math.PI) / 180;
const START = Math.PI / 2 + GAP / 2;
const SWEEP = Math.PI * 2 - GAP;

/**
 * Instrument ring around the particle core. It is the HUD's main status display:
 * voice level while JARVIS speaks, a wave while he listens, a sweep while he works,
 * and a shrinking arc for the seconds left to reply without saying his name.
 */
export function CoreReticle({ state, getSpectrum, getFollowupFraction }: CoreReticleProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stateRef = useRef(state);
  const spectrumRef = useRef(getSpectrum);
  const followupRef = useRef(getFollowupFraction);
  stateRef.current = state;
  spectrumRef.current = getSpectrum;
  followupRef.current = getFollowupFraction;

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    const levels = new Float32Array(TICKS);
    let size = 0;
    let rafId = 0;
    let last = performance.now();
    let clock = 0;
    let spin = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      size = canvas.clientWidth;
      canvas.width = Math.round(size * dpr);
      canvas.height = Math.round(size * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);

    const arc = (radius: number, from: number, to: number, width: number, alpha: number) => {
      ctx.globalAlpha = alpha;
      ctx.lineWidth = width;
      ctx.beginPath();
      ctx.arc(size / 2, size / 2, radius, from, to);
      ctx.stroke();
    };

    const draw = (now: number) => {
      const dt = Math.min((now - last) / 1000, 0.1);
      last = now;
      if (!reduced.matches) clock += dt;

      const st = stateRef.current;
      const busy = st === "THINKING" || st === "EXECUTING_TOOL";
      if (!reduced.matches) spin += dt * (busy ? 1.5 : st === "LISTENING" ? 0.5 : 0.12);
      const spectrum = spectrumRef.current();
      const center = size / 2;
      const base = size * 0.43;
      const reach = size * 0.055;

      ctx.clearRect(0, 0, size, size);
      ctx.strokeStyle = STATE_ACCENT[st];
      ctx.lineCap = "round";

      // Voice ticks, mirrored so both sides of the ring rise together
      for (let i = 0; i < TICKS; i++) {
        const half = Math.abs(i / (TICKS - 1) - 0.5) * 2; // 1 at the bottom gap, 0 at the top
        let target = 0.05;
        if (spectrum) {
          target = 0.05 + (spectrum[Math.min(spectrum.length - 1, 1 + Math.floor(Math.pow(1 - half, 1.7) * 60))] / 255) * 0.95;
        } else if (st === "LISTENING") {
          target = 0.16 + 0.34 * Math.max(0, Math.sin(half * 9 + clock * 5));
        } else if (busy) {
          const head = (spin * 0.55) % 1;
          const behind = (head - i / TICKS + 1) % 1;
          target = 0.06 + 0.6 * Math.max(0, 1 - behind * 4.5);
        } else if (st === "PRE_EXECUTION_CONFIRM") {
          target = 0.2 + 0.25 * (0.5 + 0.5 * Math.sin(clock * 5));
        }
        levels[i] += (target - levels[i]) * Math.min(1, dt * 16);

        const angle = START + (i / (TICKS - 1)) * SWEEP;
        const cos = Math.cos(angle);
        const sin = Math.sin(angle);
        const major = i % 11 === 0;
        const from = base + 5;
        const to = from + (major ? 7 : 3) + levels[i] * reach;
        ctx.globalAlpha = Math.min(1, (major ? 0.55 : 0.28) + levels[i] * 0.9);
        ctx.lineWidth = major ? 1.8 : 1.3;
        ctx.beginPath();
        ctx.moveTo(center + cos * from, center + sin * from);
        ctx.lineTo(center + cos * to, center + sin * to);
        ctx.stroke();
      }

      // Bezel, plus three slow segments that speed up while he works
      arc(base, START, START + SWEEP, 1, 0.35);
      for (let k = 0; k < 3; k++) {
        const from = spin + (k * Math.PI * 2) / 3;
        arc(base - 9, from, from + 0.5, 2.2, busy ? 0.85 : 0.4);
      }
      arc(base - 17, -spin * 0.6, -spin * 0.6 + 1.1, 1, 0.3);

      // Seconds left to reply without saying "Jarvis"
      const followup = followupRef.current();
      if (followup > 0 && st === "IDLE") {
        ctx.shadowColor = STATE_ACCENT[st];
        ctx.shadowBlur = 14;
        const middle = START + SWEEP / 2;
        arc(base, middle - (SWEEP / 2) * followup, middle + (SWEEP / 2) * followup, 3.5, 0.95);
        ctx.shadowBlur = 0;
      }

      ctx.globalAlpha = 1;
      rafId = window.requestAnimationFrame(draw);
    };
    rafId = window.requestAnimationFrame(draw);

    return () => {
      window.cancelAnimationFrame(rafId);
      observer.disconnect();
    };
  }, []);

  return <canvas ref={canvasRef} aria-hidden="true" className="h-full w-full" />;
}
