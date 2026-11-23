"use client";

import dynamic from "next/dynamic";
import { FormEvent, useEffect, useState } from "react";
import {
  Activity,
  Cpu,
  Eye,
  Layers,
  ListChecks,
  MessageSquare,
  Mic,
  MicOff,
  Radio,
  RotateCcw,
  Send,
  Sparkles,
  Square,
  Terminal,
  Volume2,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { useAudioAnalyzer } from "@/hooks/useAudioAnalyzer";
import { useJarvisSocket, type AssistantState } from "@/hooks/useJarvisSocket";
import { LiveCaptions } from "@/components/LiveCaptions";
import { VisualCanvas } from "@/components/VisualCanvas";
import { SafetyModal } from "@/components/SafetyModal";
import { AntigravityTaskPanel } from "@/components/AntigravityTaskPanel";

const ParticleCore3D = dynamic(
  () => import("@/components/ParticleCore3D").then((m) => m.ParticleCore3D),
  { ssr: false }
);

const STATE_BADGE_STYLES: Record<AssistantState, string> = {
  IDLE: "border-hud-cyan/50 bg-hud-cyan/10 text-hud-cyan shadow-hud-cyan",
  LISTENING: "border-blue-400/60 bg-blue-500/20 text-blue-200 shadow-hud-cyan",
  THINKING: "border-hud-amber/60 bg-hud-amber/15 text-amber-200 shadow-hud-amber",
  EXECUTING_TOOL: "border-hud-emerald/60 bg-hud-emerald/15 text-emerald-200 shadow-hud-emerald",
  PRE_EXECUTION_CONFIRM:
    "border-hud-crimson/70 bg-hud-crimson/20 text-rose-200 shadow-hud-crimson animate-pulse",
  SPEAKING: "border-amber-300/60 bg-cyan-500/15 text-cyan-100 shadow-hud-cyan",
};

export default function HudPage() {
  const audio = useAudioAnalyzer();
  const jarvis = useJarvisSocket(audio);

  const [showBackdrop, setShowBackdrop] = useState(true);
  const [promptOpen, setPromptOpen] = useState(false);
  const [promptInput, setPromptInput] = useState("");
  const [webglRenderer, setWebglRenderer] = useState<string>("");

  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      setShowBackdrop(false);
    }
  }, []);

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape" && jarvis.state === "SPEAKING") {
        jarvis.interruptSpeech();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [jarvis]);

  const handlePromptSubmit = (ev: FormEvent) => {
    ev.preventDefault();
    if (!promptInput.trim()) return;
    void audio.unlockAudio();
    jarvis.sendTextPrompt(promptInput);
    setPromptInput("");
  };

  const metrics = jarvis.systemMetrics;
  const vramUsed = metrics?.used_mb ?? 0;
  const vramTotal = metrics?.total_mb ?? 8192;
  const vramPct = vramTotal > 0 ? Math.min(100, Math.round((vramUsed / vramTotal) * 100)) : 0;

  const activeSession = jarvis.antigravitySession?.active ? jarvis.antigravitySession : null;
  const sessionTasks = activeSession?.tasks ?? [];
  const sessionDoneCount = sessionTasks.filter(
    (t) => String(t.status || "").toUpperCase() === "COMPLETED"
  ).length;
  const sessionRunningCount = sessionTasks.filter(
    (t) => String(t.status || "").toUpperCase() === "RUNNING"
  ).length;
  const showReportToast =
    Boolean(jarvis.antigravityReport) &&
    !(activeSession && jarvis.antigravityReport?.status === "DISPATCHED");

  return (
    <main
      onClick={() => void audio.unlockAudio()}
      className={`relative flex h-screen w-screen flex-col justify-between overflow-hidden select-none transition-colors duration-500 ${
        showBackdrop ? "hud-grid-backdrop" : "bg-transparent"
      }`}
    >
      {/* 3D Particle Core Canvas Layer */}
      <div className="pointer-events-none fixed inset-0 z-0">
        <ParticleCore3D
          state={jarvis.state}
          getFrequencyBands={audio.getFrequencyBands}
          onGpuRenderer={setWebglRenderer}
        />
      </div>

      {/* Top Holographic Telemetry Bar */}
      <header className="pointer-events-auto relative z-20 flex flex-wrap items-center justify-between gap-3 px-6 pt-4">
        {/* Left: Identity & Connection */}
        <div className="flex items-center gap-3 rounded-2xl border border-hud-cyan/30 bg-[#040d1a]/80 px-4 py-2 backdrop-blur-xl shadow-hud-cyan">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-hud-cyan" />
            <span className="font-mono text-xs font-bold tracking-widest text-white">
              J.A.R.V.I.S.
            </span>
          </div>
          <span className="h-3.5 w-px bg-hud-cyan/25" />
          <div className="flex items-center gap-1.5 font-mono text-[11px]">
            {jarvis.connected ? (
              <>
                <Wifi className="h-3.5 w-3.5 text-hud-emerald" />
                <span className="text-emerald-300">ONLINE</span>
              </>
            ) : (
              <>
                <WifiOff className="h-3.5 w-3.5 text-rose-400 animate-pulse" />
                <span className="text-rose-300">RECONNECTING</span>
              </>
            )}
          </div>
          {!audio.audioUnlocked && (
            <>
              <span className="h-3.5 w-px bg-hud-cyan/25" />
              <button
                type="button"
                onClick={() => void audio.unlockAudio()}
                className="flex items-center gap-1 rounded-md bg-amber-500/20 px-2 py-0.5 font-mono text-[10px] text-amber-200 hover:bg-amber-500/30"
              >
                <Volume2 className="h-3 w-3" />
                Click to arm Web Audio
              </button>
            </>
          )}
        </div>

        {/* Center: State Pill & Active Tool */}
        <div className="flex items-center gap-2.5">
          <div
            className={`flex items-center gap-2 rounded-full border px-4 py-1.5 font-mono text-xs font-semibold tracking-widest uppercase backdrop-blur-xl transition-all duration-300 ${
              jarvis.state === "IDLE" && jarvis.followupRemainingSec > 0
                ? "border-hud-cyan/70 bg-hud-cyan/20 text-cyan-100 shadow-hud-cyan"
                : STATE_BADGE_STYLES[jarvis.state]
            }`}
          >
            <Radio className="h-3.5 w-3.5 animate-pulse" />
            <span>
              {jarvis.state === "IDLE" && jarvis.followupRemainingSec > 0
                ? `CONVERSING • ${jarvis.followupRemainingSec}s`
                : jarvis.state.replace(/_/g, " ")}
            </span>
          </div>

          {activeSession && (
            <div
              className={`flex items-center gap-2 rounded-full border px-3.5 py-1.5 font-mono text-[11px] backdrop-blur-xl transition-all duration-300 ${
                sessionRunningCount > 0
                  ? "border-hud-amber/55 bg-[#1a1204]/85 text-amber-200 shadow-hud-amber"
                  : "border-hud-cyan/45 bg-[#041422]/85 text-cyan-200 shadow-hud-cyan"
              }`}
            >
              <ListChecks className="h-3.5 w-3.5 text-hud-cyan" />
              <span className="max-w-[140px] truncate">{activeSession.project_name}</span>
              <span className="rounded bg-white/10 px-1.5 py-0.2 text-[10px] text-white">
                {sessionDoneCount}/{sessionTasks.length}
              </span>
            </div>
          )}

          {jarvis.toolStatus?.tool && (
            <div className="flex items-center gap-2 rounded-full border border-hud-emerald/40 bg-[#041814]/85 px-3.5 py-1.5 font-mono text-[11px] text-emerald-200 backdrop-blur-xl">
              <Terminal className="h-3.5 w-3.5 text-hud-emerald" />
              <span>{jarvis.toolStatus.tool}</span>
              {jarvis.toolStatus.status && (
                <span className="rounded bg-emerald-500/20 px-1.5 py-0.2 text-[10px] text-emerald-300">
                  {jarvis.toolStatus.status}
                </span>
              )}
            </div>
          )}
        </div>

        {/* Right: RTX 4060 VRAM & System Telemetry */}
        <div className="flex items-center gap-4 rounded-2xl border border-hud-cyan/30 bg-[#040d1a]/80 px-4 py-2 font-mono text-[11px] text-slate-200 backdrop-blur-xl">
          <div className="flex items-center gap-2" title={metrics?.gpu_name || "NVIDIA RTX 4060 (GPU 1)"}>
            <Cpu className="h-3.5 w-3.5 text-hud-cyan" />
            <span>
              RTX VRAM{" "}
              <strong className="text-hud-cyan">
                {vramUsed}/{vramTotal}
              </strong>{" "}
              MB ({vramPct}%)
            </span>
          </div>
          {webglRenderer && (
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] ${
                /nvidia|rtx|geforce/i.test(webglRenderer)
                  ? "bg-emerald-500/20 text-emerald-300"
                  : "bg-amber-500/20 text-amber-200"
              }`}
              title={`Browser WebGL GPU: ${webglRenderer}`}
            >
              {/nvidia|rtx|geforce/i.test(webglRenderer) ? "WebGL: NVIDIA" : "WebGL: iGPU"}
            </span>
          )}
          {typeof metrics?.gpu_temp_c === "number" && (
            <span className="text-slate-400">
              GPU <strong className="text-slate-100">{metrics.gpu_temp_c}°C</strong>
            </span>
          )}
          {typeof metrics?.cpu_percent === "number" && (
            <div className="flex items-center gap-1 text-slate-400">
              <Activity className="h-3.5 w-3.5 text-hud-amber" />
              <span>
                CPU <strong className="text-slate-100">{Math.round(metrics.cpu_percent)}%</strong>
              </span>
            </div>
          )}
          {typeof metrics?.ram_percent === "number" && (
            <span className="text-slate-400">
              RAM <strong className="text-slate-100">{Math.round(metrics.ram_percent)}%</strong>
            </span>
          )}
        </div>
      </header>

      {/* Antigravity IDE Task Report Toast Banner */}
      {showReportToast && jarvis.antigravityReport && (
        <div className="pointer-events-auto relative z-30 mx-auto mt-3 w-full max-w-2xl px-4">
          <div
            className={`flex items-start justify-between gap-3 rounded-2xl border p-4 backdrop-blur-xl transition-all ${
              jarvis.antigravityReport.status === "DISPATCHED"
                ? "border-hud-amber/60 bg-[#1a1204]/90 shadow-hud-amber"
                : "border-hud-emerald/50 bg-[#041814]/90 shadow-hud-emerald"
            }`}
          >
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`font-mono text-[10px] uppercase tracking-widest ${
                    jarvis.antigravityReport.status === "DISPATCHED"
                      ? "text-hud-amber animate-pulse"
                      : "text-hud-emerald"
                  }`}
                >
                  ANTIGRAVITY // {jarvis.antigravityReport.status || "COMPLETED"}
                </span>
                {jarvis.antigravityReport.workspace && (
                  <span className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                    {jarvis.antigravityReport.workspace}
                  </span>
                )}
                {jarvis.antigravityReport.model && (
                  <span className="rounded bg-hud-cyan/15 px-1.5 py-0.5 font-mono text-[10px] text-hud-cyan">
                    {jarvis.antigravityReport.model}
                    {jarvis.antigravityReport.effort
                      ? ` (${jarvis.antigravityReport.effort})`
                      : ""}
                  </span>
                )}
              </div>
              {jarvis.antigravityReport.task_title && (
                <h4 className="mt-1 text-xs font-semibold text-white truncate">
                  {jarvis.antigravityReport.task_title}
                </h4>
              )}
              <p className="mt-1 text-xs text-slate-200 leading-relaxed line-clamp-4">
                {jarvis.antigravityReport.summary}
              </p>
              {((jarvis.antigravityReport.changed_files &&
                jarvis.antigravityReport.changed_files.length > 0) ||
                (jarvis.antigravityReport.files_modified &&
                  jarvis.antigravityReport.files_modified.length > 0)) && (
                <p className="mt-1.5 font-mono text-[10px] text-emerald-300/90 truncate">
                  Files:{" "}
                  {(
                    jarvis.antigravityReport.changed_files ||
                    jarvis.antigravityReport.files_modified ||
                    []
                  )
                    .slice(0, 6)
                    .join(", ")}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={jarvis.dismissAntigravityReport}
              className="rounded-lg p-1 text-slate-400 hover:bg-white/10 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {/* Middle Area: Dynamic Left Antigravity Checklist Partition & Right Visual Canvas Drawer */}
      <div className="pointer-events-none relative z-20 flex flex-1 items-center justify-between gap-4 px-6 overflow-hidden">
        <div className="flex items-center">
          <AntigravityTaskPanel
            session={jarvis.antigravitySession}
            onCloseSession={jarvis.closeAntigravitySession}
          />
        </div>
        <div className="flex items-center justify-end">
          <VisualCanvas
            canvas={jarvis.visualCanvas}
            open={jarvis.canvasOpen}
            onClose={() => jarvis.setCanvasOpen(false)}
          />
        </div>
      </div>

      {/* Bottom Area: Live Synchronized Captions, Quiet Text Prompt & Control Dock */}
      <footer className="relative z-20 flex flex-col items-center gap-3 pb-5 pt-2">
        <LiveCaptions
          state={jarvis.state}
          userTranscript={jarvis.userTranscript}
          assistantText={jarvis.assistantText}
          wordBoundaries={jarvis.wordBoundaries}
          getPlaybackElapsedMs={audio.getPlaybackElapsedMs}
        />

        {/* Collapsible Quiet-Mode Text Prompt Drawer */}
        {promptOpen && (
          <form
            onSubmit={handlePromptSubmit}
            className="pointer-events-auto flex w-full max-w-xl items-center gap-2 rounded-2xl border border-hud-cyan/40 bg-[#040d1a]/90 px-4 py-2 backdrop-blur-xl shadow-hud-cyan"
          >
            <input
              type="text"
              dir="auto"
              value={promptInput}
              onChange={(e) => setPromptInput(e.target.value)}
              placeholder="Type a command for J.A.R.V.I.S. (English or Egyptian Arabic)..."
              className="flex-1 bg-transparent text-sm text-white placeholder-slate-400 focus:outline-none"
              autoFocus
            />
            <button
              type="submit"
              className="flex items-center gap-1.5 rounded-xl bg-hud-cyan/20 border border-hud-cyan/50 px-3.5 py-1.5 font-mono text-xs font-semibold text-hud-cyan hover:bg-hud-cyan/30 transition"
            >
              <Send className="h-3.5 w-3.5" />
              SEND
            </button>
          </form>
        )}

        {/* Control Dock */}
        <div className="pointer-events-auto flex flex-wrap items-center justify-center gap-2.5 rounded-2xl border border-hud-cyan/30 bg-[#040d1a]/85 px-4 py-2.5 backdrop-blur-xl shadow-hud-cyan">
          <button
            type="button"
            onClick={() => {
              void audio.unlockAudio();
              jarvis.triggerListen();
            }}
            className="flex items-center gap-1.5 rounded-xl border border-hud-cyan/50 bg-hud-cyan/15 px-3.5 py-1.5 font-mono text-xs font-semibold text-hud-cyan hover:bg-hud-cyan/25 transition"
            title="Trigger Wake / Push-to-Talk (Alt+Space)"
          >
            <Radio className="h-3.5 w-3.5" />
            LISTEN
          </button>

          <button
            type="button"
            onClick={() => jarvis.toggleMute()}
            className={`flex items-center gap-1.5 rounded-xl border px-3.5 py-1.5 font-mono text-xs font-semibold transition ${
              jarvis.muted
                ? "border-rose-500/60 bg-rose-950/60 text-rose-300"
                : "border-slate-600/60 bg-slate-900/60 text-slate-200 hover:border-hud-cyan/40"
            }`}
            title="Toggle Microphone Mute (Ctrl+Shift+M)"
          >
            {jarvis.muted ? <MicOff className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
            {jarvis.muted ? "MUTED" : "MIC ON"}
          </button>

          {jarvis.state === "SPEAKING" && (
            <button
              type="button"
              onClick={jarvis.interruptSpeech}
              className="flex items-center gap-1.5 rounded-xl border border-amber-400/60 bg-amber-500/20 px-3.5 py-1.5 font-mono text-xs font-semibold text-amber-200 hover:bg-amber-500/30 transition"
              title="Interrupt Speech (Esc)"
            >
              <Square className="h-3.5 w-3.5" />
              STOP (ESC)
            </button>
          )}

          <button
            type="button"
            onClick={() => setPromptOpen((prev) => !prev)}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              promptOpen
                ? "border-hud-cyan/60 bg-hud-cyan/20 text-hud-cyan"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-cyan/40"
            }`}
            title="Toggle Quiet Text Prompt"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            PROMPT
          </button>

          <button
            type="button"
            onClick={() => jarvis.setCanvasOpen((prev) => !prev)}
            disabled={jarvis.visualCanvas.mode === "NONE"}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              jarvis.canvasOpen
                ? "border-hud-cyan/60 bg-hud-cyan/20 text-hud-cyan"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-cyan/40 disabled:opacity-40"
            }`}
            title="Toggle Holographic Visual Canvas"
          >
            <Layers className="h-3.5 w-3.5" />
            CANVAS
          </button>

          <button
            type="button"
            onClick={jarvis.resetMemory}
            className="flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900/50 px-3 py-1.5 font-mono text-xs text-slate-300 hover:border-hud-cyan/40 hover:text-white transition"
            title="Clear Short-Term Conversation Window (Preserves SQLite Facts)"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            RESET TURN
          </button>

          <button
            type="button"
            onClick={() => setShowBackdrop((prev) => !prev)}
            className="flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900/50 px-3 py-1.5 font-mono text-xs text-slate-300 hover:border-hud-cyan/40 hover:text-white transition"
            title="Toggle Dark Grid Backdrop vs Transparent Overlay"
          >
            <Eye className="h-3.5 w-3.5" />
            {showBackdrop ? "BACKDROP" : "TRANSPARENT"}
          </button>
        </div>
      </footer>

      {/* High-Risk Tool Pre-Execution Confirmation Modal */}
      <SafetyModal
        confirmation={jarvis.pendingConfirmation}
        onDecision={jarvis.sendConfirmation}
      />
    </main>
  );
}
