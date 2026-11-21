"use client";

import dynamic from "next/dynamic";
import { FormEvent, useEffect, useState } from "react";
import {
  Activity,
  Bell,
  Bot,
  Brain,
  Calendar,
  Cpu,
  Eye,
  FolderOpen,
  Layers,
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
import { SessionStepsModal } from "@/components/SessionStepsModal";
import { MemoryModal } from "@/components/MemoryModal";
import { AgentsModal } from "@/components/AgentsModal";
import { PlannerModal } from "@/components/PlannerModal";
import { FileExplorerModal } from "@/components/FileExplorerModal";
import { NotificationsModal } from "@/components/NotificationsModal";
import { DashboardWidgets } from "@/components/DashboardWidgets";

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
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [agentsOpen, setAgentsOpen] = useState(false);
  const [plannerOpen, setPlannerOpen] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [visibleWidgets, setVisibleWidgets] = useState<{ schedule: boolean; tasks: boolean; telemetry: boolean }>({
    schedule: true,
    tasks: true,
    telemetry: true,
  });
  const [promptInput, setPromptInput] = useState("");
  const [webglRenderer, setWebglRenderer] = useState<string>("");

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem("jarvis_dashboard_widgets");
      if (saved) setVisibleWidgets(JSON.parse(saved));
    } catch {
      // ignore storage errors
    }
  }, []);

  const toggleWidget = (key: "schedule" | "tasks" | "telemetry") => {
    setVisibleWidgets((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      try {
        window.localStorage.setItem("jarvis_dashboard_widgets", JSON.stringify(next));
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };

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
              STATE_BADGE_STYLES[jarvis.state]
            }`}
          >
            <Radio className="h-3.5 w-3.5 animate-pulse" />
            <span>{jarvis.state.replace(/_/g, " ")}</span>
          </div>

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
      {jarvis.antigravityReport && (
        <div className="pointer-events-auto relative z-30 mx-auto mt-3 w-full max-w-xl px-4">
          <div className="flex items-start justify-between gap-3 rounded-2xl border border-hud-emerald/50 bg-[#041814]/90 p-4 backdrop-blur-xl shadow-hud-emerald">
            <div className="min-w-0 flex-1">
              <span className="block font-mono text-[10px] uppercase tracking-widest text-hud-emerald">
                ANTIGRAVITY IDE REPORT // {jarvis.antigravityReport.status || "COMPLETED"}
              </span>
              {jarvis.antigravityReport.task_title && (
                <h4 className="mt-0.5 text-xs font-semibold text-white">
                  {jarvis.antigravityReport.task_title}
                </h4>
              )}
              <p className="mt-1 text-xs text-slate-200 leading-relaxed">
                {jarvis.antigravityReport.summary}
              </p>
              {((jarvis.antigravityReport.changed_files?.length ?? 0) > 0 ||
                (jarvis.antigravityReport.files_modified?.length ?? 0) > 0) && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {(jarvis.antigravityReport.changed_files || jarvis.antigravityReport.files_modified || [])
                    .slice(0, 6)
                    .map((f) => (
                      <span
                        key={f}
                        className="rounded-md border border-hud-emerald/30 bg-emerald-950/60 px-2 py-0.5 font-mono text-[10px] text-emerald-200"
                      >
                        {f}
                      </span>
                    ))}
                </div>
              )}
              {jarvis.antigravityReport.output_preview && (
                <pre className="mt-2 max-h-24 overflow-auto rounded-lg border border-emerald-500/25 bg-black/50 p-2 font-mono text-[10px] text-slate-300">
                  {jarvis.antigravityReport.output_preview}
                </pre>
              )}
              {jarvis.antigravityReport.result_url && (
                <a
                  href={jarvis.antigravityReport.result_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-2 inline-flex items-center gap-1 rounded-lg border border-hud-cyan/40 bg-hud-cyan/15 px-2.5 py-1 font-mono text-[11px] text-hud-cyan hover:bg-hud-cyan/25"
                >
                  Open Live Result: {jarvis.antigravityReport.result_url}
                </a>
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

      {/* Middle Area: Right-Hand Holographic Visual Canvas Drawer */}
      <div className="pointer-events-none relative z-20 flex flex-1 items-center justify-end px-6 overflow-hidden">
        <VisualCanvas
          canvas={jarvis.visualCanvas}
          open={jarvis.canvasOpen}
          onClose={() => jarvis.setCanvasOpen(false)}
        />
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

        {/* Customizable Dashboard Widgets */}
        <DashboardWidgets
          visibleWidgets={visibleWidgets}
          onToggleWidget={toggleWidget}
          vramSummary={
            jarvis.systemMetrics
              ? `CPU ${jarvis.systemMetrics.cpu_percent}% · RAM ${jarvis.systemMetrics.ram_percent}%`
              : "Telemetry Standby"
          }
        />

        {/* Control Dock */}
        <div className="pointer-events-auto flex flex-wrap items-center justify-center gap-2 rounded-2xl border border-hud-cyan/30 bg-[#040d1a]/85 px-3.5 py-2.5 backdrop-blur-xl shadow-hud-cyan">
          <button
            type="button"
            onClick={() => {
              void audio.unlockAudio();
              jarvis.triggerListen();
            }}
            className={`flex items-center gap-1.5 rounded-xl border px-3.5 py-1.5 font-mono text-xs font-semibold transition ${
              jarvis.recordingVoice
                ? "border-rose-400 bg-rose-500/25 text-rose-200 animate-pulse"
                : "border-hud-cyan/50 bg-hud-cyan/15 text-hud-cyan hover:bg-hud-cyan/25"
            }`}
            title="Voice Command Push-to-Talk (Click or Alt+Space; clicks again to send immediately)"
          >
            <Radio className="h-3.5 w-3.5" />
            {jarvis.recordingVoice ? "SEND VOICE" : "LISTEN"}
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
            onClick={() => {
              void audio.unlockAudio();
              jarvis.sendTextPrompt(
                "Give me my morning briefing with weather, system health, and reminders."
              );
            }}
            className="flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900/50 px-3 py-1.5 font-mono text-xs text-slate-300 transition hover:border-hud-amber/50 hover:text-amber-200"
            title="Run Morning Briefing"
          >
            <Sparkles className="h-3.5 w-3.5" />
            BRIEF
          </button>

          <button
            type="button"
            onClick={() => {
              void audio.unlockAudio();
              jarvis.sendTextPrompt("Look at my screen and summarize what is open.");
            }}
            className="flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900/50 px-3 py-1.5 font-mono text-xs text-slate-300 transition hover:border-hud-cyan/50 hover:text-cyan-200"
            title="Analyze Current Screen"
          >
            <Eye className="h-3.5 w-3.5" />
            SCREEN
          </button>

          <button
            type="button"
            onClick={() => jarvis.setSessionOpen((prev) => !prev)}
            disabled={!jarvis.liveSession}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              jarvis.sessionOpen
                ? "border-hud-emerald/60 bg-hud-emerald/20 text-emerald-200"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-emerald/40 disabled:opacity-40"
            }`}
            title="Toggle Live Execution Session & Steps"
          >
            <Terminal className="h-3.5 w-3.5" />
            SESSION
          </button>

          <button
            type="button"
            onClick={() => setMemoryOpen(true)}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              memoryOpen
                ? "border-hud-cyan/60 bg-hud-cyan/20 text-cyan-200"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-cyan/40 hover:text-white"
            }`}
            title="Inspect & Edit Personal Memory, Project Scopes, Search History & Daily Summary"
          >
            <Brain className="h-3.5 w-3.5" />
            MEMORY
          </button>

          <button
            type="button"
            onClick={() => setAgentsOpen(true)}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              agentsOpen
                ? "border-hud-emerald/60 bg-hud-emerald/20 text-emerald-200"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-emerald/40 hover:text-white"
            }`}
            title="Sub-Agents, Inter-Agent Pipelines & Website/Competitor Monitors"
          >
            <Bot className="h-3.5 w-3.5" />
            AGENTS
          </button>

          <button
            type="button"
            onClick={() => setPlannerOpen(true)}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              plannerOpen
                ? "border-hud-cyan/60 bg-hud-cyan/20 text-cyan-200"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-cyan/40 hover:text-white"
            }`}
            title="Interactive Calendar, Tasks, Goals & Approved Routines"
          >
            <Calendar className="h-3.5 w-3.5" />
            PLANNER
          </button>

          <button
            type="button"
            onClick={() => setFilesOpen(true)}
            className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              filesOpen
                ? "border-hud-cyan/60 bg-hud-cyan/20 text-cyan-200"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-cyan/40 hover:text-white"
            }`}
            title="File Explorer & Document Inspector"
          >
            <FolderOpen className="h-3.5 w-3.5" />
            FILES
          </button>

          <button
            type="button"
            onClick={() => setNotificationsOpen(true)}
            className={`relative flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-xs transition ${
              notificationsOpen
                ? "border-hud-amber/60 bg-amber-500/20 text-amber-200"
                : "border-slate-700 bg-slate-900/50 text-slate-300 hover:border-hud-amber/40 hover:text-amber-100"
            }`}
            title="Proactive Notifications Center"
          >
            <Bell className="h-3.5 w-3.5" />
            ALERTS
            {jarvis.unreadNotifications > 0 && (
              <span className="rounded-full bg-amber-400 px-1.5 py-0.2 font-mono text-[10px] font-bold text-slate-950">
                {jarvis.unreadNotifications}
              </span>
            )}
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

      {/* Live Antigravity & App Session Steps Popup */}
      <SessionStepsModal
        session={jarvis.liveSession}
        open={jarvis.sessionOpen}
        onClose={() => jarvis.setSessionOpen(false)}
      />

      {/* Personal Memory & Activity Vault */}
      <MemoryModal open={memoryOpen} onClose={() => setMemoryOpen(false)} />

      {/* Sub-Agents, Pipelines & Web Monitors */}
      <AgentsModal open={agentsOpen} onClose={() => setAgentsOpen(false)} />

      {/* Interactive Calendar, Tasks, Goals & Routines */}
      <PlannerModal open={plannerOpen} onClose={() => setPlannerOpen(false)} />

      {/* Laptop File Explorer */}
      <FileExplorerModal
        open={filesOpen}
        onClose={() => setFilesOpen(false)}
        onAskJarvis={(prompt) => jarvis.sendTextPrompt(prompt)}
      />

      {/* Proactive Notifications Center */}
      <NotificationsModal
        open={notificationsOpen}
        onClose={() => setNotificationsOpen(false)}
        onUnreadChange={jarvis.setUnreadNotifications}
      />

      {/* High-Risk Tool Pre-Execution Confirmation Modal */}
      <SafetyModal
        confirmation={jarvis.pendingConfirmation}
        onDecision={jarvis.sendConfirmation}
      />
    </main>
  );
}
