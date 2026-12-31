"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useRef, useState } from "react";
import { useAudioAnalyzer } from "@/hooks/useAudioAnalyzer";
import { useJarvisSocket } from "@/hooks/useJarvisSocket";
import { AntigravityTaskPanel } from "@/components/AntigravityTaskPanel";
import { CommandBar } from "@/components/CommandBar";
import { CoreReticle } from "@/components/CoreReticle";
import { LiveCaptions } from "@/components/LiveCaptions";
import { Notices } from "@/components/Notices";
import { SafetyModal } from "@/components/SafetyModal";
import { Drawer, SideRail, type PanelId } from "@/components/SideRail";
import { TopBar } from "@/components/TopBar";
import { VisualCanvas } from "@/components/VisualCanvas";
import { ActivityPanel, type ReminderItem } from "@/components/panels/ActivityPanel";
import { AgentsPanel } from "@/components/panels/AgentsPanel";
import { FilesPanel } from "@/components/panels/FilesPanel";
import { MemoryPanel } from "@/components/panels/MemoryPanel";
import { SystemPanel } from "@/components/panels/SystemPanel";
import { backendJson } from "@/lib/backend";
import { STATE_ACCENT, toolLabel, type HudState } from "@/lib/labels";

const ParticleCore3D = dynamic(
  () => import("@/components/ParticleCore3D").then((m) => m.ParticleCore3D),
  { ssr: false }
);

const PANEL_TITLES: Record<PanelId, string> = {
  activity: "Activity",
  visuals: "Visuals",
  memory: "Memory",
  agents: "Agents",
  files: "Files",
  system: "System",
};
const WIDE_PANELS: PanelId[] = ["visuals", "files"];
const REMINDER_POLL_MS = 25000;
/** With the mic off there is no follow-up window to count down. */
const noFollowup = () => 0;

export default function HudPage() {
  const audio = useAudioAnalyzer();
  const jarvis = useJarvisSocket(audio);

  const [showBackdrop, setShowBackdrop] = useState(true);
  const [webglRenderer, setWebglRenderer] = useState("");
  const [panel, setPanel] = useState<PanelId | null>(null);
  const [reminders, setReminders] = useState<ReminderItem[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if ("__TAURI_INTERNALS__" in window) setShowBackdrop(false);
  }, []);

  // JARVIS drew something: show it
  useEffect(() => {
    if (jarvis.canvasRevision > 0) setPanel("visuals");
  }, [jarvis.canvasRevision]);

  // Refresh reminders on a timer, and at once when one fires or JARVIS finishes something
  const noticeCount = jarvis.notices.length;
  const sessionStatus = jarvis.liveSession?.status;
  useEffect(() => {
    if (!jarvis.connected) return;
    const load = () =>
      backendJson<{ pending?: ReminderItem[] }>("/api/reminders")
        .then((d) => setReminders(d.pending ?? []))
        .catch(() => {});
    void load();
    const timer = window.setInterval(load, REMINDER_POLL_MS);
    return () => window.clearInterval(timer);
  }, [jarvis.connected, noticeCount, sessionStatus]);

  const activeSession = jarvis.antigravitySession?.active ? jarvis.antigravitySession : null;
  const antigravityRunning = Boolean(
    activeSession?.tasks.some((t) => String(t.status || "").toUpperCase() === "RUNNING")
  );
  const working = jarvis.liveSession?.status === "RUNNING" || antigravityRunning;

  // The backend goes idle as soon as the audio is sent, but JARVIS is speaking until it has finished playing.
  const speaking = audio.isPlaying && (jarvis.state === "IDLE" || jarvis.state === "SPEAKING");
  let hudState: HudState = jarvis.state;
  if (!jarvis.connected) hudState = "OFFLINE";
  else if (speaking) hudState = "SPEAKING";
  else if (jarvis.state === "IDLE" && working) hudState = "EXECUTING_TOOL";

  let headline = "Ready";
  let detail = "Say “Hey Jarvis”, or type below";
  switch (hudState) {
    case "OFFLINE":
      headline = "Offline";
      detail = "Start the JARVIS backend and he'll reconnect on his own";
      break;
    case "LISTENING":
      headline = "Listening";
      detail = "Go ahead, Sir";
      break;
    case "THINKING":
      headline = "Thinking";
      detail = "";
      break;
    case "EXECUTING_TOOL":
      headline = jarvis.state === "IDLE" && antigravityRunning ? "Antigravity is working" : toolLabel(jarvis.toolStatus?.tool);
      detail = jarvis.state === "IDLE" ? "You can keep talking to JARVIS" : "";
      break;
    case "PRE_EXECUTION_CONFIRM":
      headline = "Needs your approval";
      detail = "";
      break;
    case "SPEAKING":
      headline = "Speaking";
      detail = "Press Esc to stop him";
      break;
    default:
      if (jarvis.voiceProblem) {
        headline = "Typing only";
        detail = jarvis.voiceProblem;
      } else if (jarvis.muted) {
        headline = "Mic is off";
        detail = "Type below, or turn the mic on to talk";
      } else if (jarvis.followupRemainingSec > 0) {
        headline = "Still listening";
        detail = `No need to say his name for ${jarvis.followupRemainingSec}s`;
      }
  }

  const { triggerListen, toggleMute, interruptSpeech, sendTextPrompt, connected } = jarvis;
  const { unlockAudio } = audio;

  const talk = useCallback(() => {
    if (!connected) return;
    void unlockAudio();
    triggerListen();
  }, [connected, triggerListen, unlockAudio]);

  const send = useCallback(
    (text: string) => {
      void unlockAudio();
      return sendTextPrompt(text);
    },
    [sendTextPrompt, unlockAudio]
  );

  const awaitingApproval = Boolean(jarvis.pendingConfirmation);
  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (awaitingApproval || ev.defaultPrevented) return;
      if (ev.key === "Escape") {
        if (hudState === "SPEAKING") interruptSpeech();
        else if (panel) setPanel(null);
        else inputRef.current?.blur();
        return;
      }
      const target = ev.target instanceof Element ? ev.target : document.body;
      if (ev.ctrlKey || ev.altKey || ev.metaKey || ev.repeat) return;
      if (target.closest("input, textarea, select")) return;
      if (ev.key === " ") {
        if (target.closest("button, a, summary")) return;
        ev.preventDefault();
        talk();
      } else if (ev.key === "/") {
        ev.preventDefault();
        inputRef.current?.focus();
      } else if (ev.key.toLowerCase() === "m") {
        toggleMute();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [awaitingApproval, hudState, panel, interruptSpeech, talk, toggleMute]);

  const report =
    activeSession && jarvis.antigravityReport?.status === "DISPATCHED" ? null : jarvis.antigravityReport;

  // Space an open panel takes up, rail included. The core and command bar centre themselves in what's left.
  const dock = !panel
    ? "0px"
    : `calc(${WIDE_PANELS.includes(panel) ? "min(600px, 46vw)" : "min(440px, 42vw)"} + 104px)`;

  return (
    <main
      className={`hud-root relative flex h-dvh w-screen flex-col overflow-hidden ${
        showBackdrop ? "hud-grid-backdrop" : "bg-transparent"
      }`}
      style={{ ["--accent" as string]: STATE_ACCENT[hudState], ["--dock" as string]: dock }}
      onClick={(ev) => {
        // After a mouse click, release focus so Space means "talk" again instead of pressing the same button
        const button = ev.detail > 0 ? (ev.target as HTMLElement).closest("button") : null;
        if (button && !button.hasAttribute("data-keep-focus")) button.blur();
      }}
    >
      {/* Particle core, instrument ring and state label move together */}
      <div className="pointer-events-none fixed inset-0 z-0 transition-transform duration-700 ease-out lg:[transform:translateX(calc(var(--dock)/-2))]">
        <div className="absolute inset-0 -translate-y-[10vh]">
          <ParticleCore3D
            state={hudState}
            getFrequencyBands={audio.getFrequencyBands}
            onGpuRenderer={setWebglRenderer}
          />
          <div className="absolute left-1/2 top-1/2 aspect-square h-[min(64vh,94vw)] -translate-x-1/2 -translate-y-1/2">
            <CoreReticle
              state={hudState}
              getSpectrum={audio.getSpectrum}
              getFollowupFraction={jarvis.muted || jarvis.voiceProblem ? noFollowup : jarvis.getFollowupFraction}
            />
            <div
              role="status"
              className="absolute left-1/2 top-[89%] w-max max-w-[80vw] -translate-x-1/2 px-14 py-1 text-center"
              style={{ background: "radial-gradient(closest-side, rgba(3,8,18,0.85) 35%, transparent)" }}
            >
              <p
                className="text-2xl font-light text-white"
                style={{ textShadow: "0 0 18px var(--accent), 0 0 4px #030812" }}
              >
                {headline}
              </p>
              {detail && <p className="mx-auto mt-0.5 max-w-sm text-[13px] text-slate-300 [text-shadow:0_0_6px_#030812]">{detail}</p>}
            </div>
          </div>
        </div>
      </div>

      <TopBar
        connected={jarvis.connected}
        audioUnlocked={audio.audioUnlocked}
        onUnlockAudio={() => void audio.unlockAudio()}
        metrics={jarvis.connected ? jarvis.systemMetrics : null}
        modelStatus={jarvis.modelStatus}
        pendingReminders={reminders.length}
        onOpenActivity={() => setPanel("activity")}
        onOpenSystem={() => setPanel("system")}
      />

      <Notices
        notices={jarvis.notices}
        onDismiss={jarvis.dismissNotice}
        report={report}
        onDismissReport={jarvis.dismissAntigravityReport}
      />

      <div className="pointer-events-none absolute left-4 top-20 z-20 sm:left-6">
        <AntigravityTaskPanel session={jarvis.antigravitySession} onCloseSession={jarvis.closeAntigravitySession} />
      </div>

      <footer className="pointer-events-none relative z-20 mt-auto flex flex-col items-center gap-3 px-3 pb-4 transition-[padding] duration-700 ease-out sm:pb-6 lg:pr-[max(12px,var(--dock))]">
        <LiveCaptions
          speaking={hudState === "SPEAKING"}
          userTranscript={hudState === "LISTENING" ? "" : jarvis.userTranscript}
          assistantText={jarvis.assistantText}
          wordBoundaries={jarvis.wordBoundaries}
          getPlaybackElapsedMs={audio.getPlaybackElapsedMs}
        />
        <CommandBar
          state={hudState}
          muted={jarvis.muted}
          cannotHear={Boolean(jarvis.voiceProblem)}
          inputRef={inputRef}
          showSuggestions={!jarvis.userTranscript && !jarvis.assistantText}
          onTalk={talk}
          onToggleMute={() => jarvis.toggleMute()}
          onStop={jarvis.interruptSpeech}
          onSend={send}
        />
        <div className="w-full max-w-2xl lg:hidden">
          <SideRail
            active={panel}
            onSelect={(id) => setPanel((prev) => (prev === id ? null : id))}
            working={working}
            hasVisual={jarvis.visualCanvas.mode !== "NONE"}
          />
        </div>
      </footer>

      <div className="hidden lg:block">
        <SideRail
          active={panel}
          onSelect={(id) => setPanel((prev) => (prev === id ? null : id))}
          working={working}
          hasVisual={jarvis.visualCanvas.mode !== "NONE"}
        />
      </div>

      {panel && (
        <Drawer
          key={panel}
          id={panel}
          title={panel === "visuals" ? jarvis.visualCanvas.title || PANEL_TITLES.visuals : PANEL_TITLES[panel]}
          wide={WIDE_PANELS.includes(panel)}
          onClose={() => setPanel(null)}
        >
          {panel === "activity" && <ActivityPanel session={jarvis.liveSession} reminders={reminders} />}
          {panel === "visuals" && <VisualCanvas canvas={jarvis.visualCanvas} />}
          {panel === "memory" && <MemoryPanel />}
          {panel === "agents" && <AgentsPanel />}
          {panel === "files" && (
            <FilesPanel
              onAskJarvis={(prompt) => {
                if (send(prompt)) setPanel(null);
              }}
            />
          )}
          {panel === "system" && (
            <SystemPanel
              metrics={jarvis.connected ? jarvis.systemMetrics : null}
              modelStatus={jarvis.modelStatus}
              webglRenderer={webglRenderer}
              showBackdrop={showBackdrop}
              onToggleBackdrop={() => setShowBackdrop((prev) => !prev)}
              onClearConversation={jarvis.resetMemory}
            />
          )}
        </Drawer>
      )}

      <SafetyModal confirmation={jarvis.pendingConfirmation} onDecision={jarvis.sendConfirmation} />
    </main>
  );
}
