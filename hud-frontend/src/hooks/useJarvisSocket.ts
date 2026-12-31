"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { AudioAnalyzerController } from "./useAudioAnalyzer";
import { JARVIS_HTTP_URL, JARVIS_WS_URL } from "@/lib/backend";

export type AssistantState =
  | "IDLE"
  | "LISTENING"
  | "THINKING"
  | "EXECUTING_TOOL"
  | "PRE_EXECUTION_CONFIRM"
  | "SPEAKING";

export type CanvasMode = "NONE" | "MERMAID" | "RECHARTS" | "SVG_ANIMATION" | "CODE_DIFF";

export interface ChartSeries {
  key: string;
  color: string;
}

export interface ChartDataPayload {
  type: "area" | "bar" | "line" | "radar";
  x_key: string;
  series: ChartSeries[];
  data: Record<string, unknown>[];
}

export interface VisualCanvasPayload {
  mode: CanvasMode;
  title?: string | null;
  mermaid_code?: string | null;
  chart_data?: ChartDataPayload | null;
  svg_markup?: string | null;
  code_diff?: string | null;
}

export interface WordBoundaryItem {
  word: string;
  offset_ms: number;
  duration_ms: number;
}

export interface ConfirmationPrompt {
  request_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  timeout_seconds: number;
}

export interface SystemMetricsPayload {
  gpu_name?: string;
  total_mb?: number;
  used_mb?: number;
  free_mb?: number;
  gpu_util_percent?: number;
  gpu_temp_c?: number;
  cpu_percent?: number;
  ram_percent?: number;
}

export interface ToolStatusPayload {
  tool?: string;
  server?: string;
  status?: string;
  muted?: boolean;
  arguments?: Record<string, unknown>;
  error?: string;
}

export interface AntigravityReportPayload {
  task_id?: string;
  workspace?: string;
  task_title?: string;
  model?: string;
  effort?: string;
  summary: string;
  changed_files?: string[];
  files_modified?: string[];
  next_steps?: string | null;
  status?: string;
}

export interface AntigravityTaskItem {
  task_id: string;
  title: string;
  prompt?: string;
  status: "RUNNING" | "COMPLETED" | "ERROR" | string;
  model?: string;
  effort?: string;
  summary?: string;
  changed_files?: string[];
  started_at?: number;
  completed_at?: number | null;
  duration_seconds?: number | null;
}

export interface AntigravitySessionPayload {
  active: boolean;
  project_name: string;
  workspace_path?: string;
  model?: string;
  model_id?: string;
  effort?: string;
  conversation_id?: string;
  started_at?: number;
  updated_at?: number;
  tasks: AntigravityTaskItem[];
}

export interface SessionStepItem {
  id: string;
  index: number;
  title: string;
  detail: string;
  status: "pending" | "active" | "completed" | "warning" | "error";
  model?: string;
  tool?: string | null;
  timestamp: number;
}

export interface LiveSessionPayload {
  session_id: string;
  app_target: string;
  prompt: string;
  workspace?: string | null;
  backend_used: string;
  model_used: string;
  status: "RUNNING" | "AWAITING_CONFIRMATION" | "WAITING_FOR_ANTIGRAVITY" | "COMPLETED" | "ERROR" | "CANCELLED";
  started_at: number;
  what_happened: string;
  what_is_next: string;
  steps: SessionStepItem[];
  changed_files?: string[];
  result_url?: string | null;
  output_preview?: string | null;
  show_popup?: boolean;
}

export interface ModelStatusPayload {
  primary_backend: string;
  primary_model: string;
  active_backend: string;
  active_model: string;
  is_fallback: boolean;
  fallback_reason?: string | null;
  latency_ms?: number | null;
  updated_at?: number;
}

const CANNOT_HEAR_TITLE = "JARVIS can't hear you";

export interface HudNotice {
  id: number;
  kind: "reminder" | "monitor" | "error" | "info";
  title: string;
  body?: string;
}

/** Turn the backend's internal failure reason into something a person can act on. */
function describeTurnFailure(reason: string): string {
  const detail = reason.replace(/^(voice|text)_error:\s*/, "").trim();
  if (/All cloud LLM backends failed/i.test(detail)) {
    return "None of the AI models answered. Check your internet connection and API limits, then try again.";
  }
  if (/API_KEY/.test(detail)) {
    return "No AI model is set up. Add a Groq or OpenRouter key to the .env file.";
  }
  return detail.slice(0, 220) || "Try again, or check the backend window for details.";
}

/**
 * WebSocket client connecting to ws://127.0.0.1:8765/ws/hud, parsing all 11 event envelopes,
 * streaming TTS chunks to useAudioAnalyzer, and dispatching user HUD commands.
 */
export function useJarvisSocket(audioAnalyzer?: AudioAnalyzerController) {
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const audioRef = useRef<AudioAnalyzerController | undefined>(audioAnalyzer);
  audioRef.current = audioAnalyzer;

  const [state, setState] = useState<AssistantState>("IDLE");
  const [connected, setConnected] = useState(false);
  const [muted, setMuted] = useState(false);
  const mutedRef = useRef(false);
  mutedRef.current = muted;
  /** Why JARVIS can't hear, in words for the user. Empty when voice input works. */
  const [voiceProblem, setVoiceProblem] = useState("");
  const voiceProblemRef = useRef("");
  voiceProblemRef.current = voiceProblem;
  const [userTranscript, setUserTranscript] = useState("");
  const [assistantText, setAssistantText] = useState("");
  const [wordBoundaries, setWordBoundaries] = useState<WordBoundaryItem[]>([]);
  const [visualCanvas, setVisualCanvas] = useState<VisualCanvasPayload>({ mode: "NONE" });
  const [canvasRevision, setCanvasRevision] = useState(0);
  const [pendingConfirmation, setPendingConfirmation] = useState<ConfirmationPrompt | null>(null);
  const [toolStatus, setToolStatus] = useState<ToolStatusPayload | null>(null);
  const [systemMetrics, setSystemMetrics] = useState<SystemMetricsPayload | null>(null);
  const [antigravityReport, setAntigravityReport] = useState<AntigravityReportPayload | null>(null);
  const [antigravitySession, setAntigravitySession] = useState<AntigravitySessionPayload | null>(null);
  const [liveSession, setLiveSession] = useState<LiveSessionPayload | null>(null);
  const [notices, setNotices] = useState<HudNotice[]>([]);
  const noticeIdRef = useRef<number>(0);
  const [modelStatus, setModelStatus] = useState<ModelStatusPayload | null>(null);
  const [followupTimeoutSec, setFollowupTimeoutSec] = useState<number>(0);
  const [followupRemainingSec, setFollowupRemainingSec] = useState<number>(0);
  const followupDeadlineRef = useRef<number>(0);
  const prevIsPlayingRef = useRef<boolean>(false);

  const addNotice = useCallback((kind: HudNotice["kind"], title: string, body?: string) => {
    noticeIdRef.current += 1;
    const notice: HudNotice = { id: noticeIdRef.current, kind, title, body };
    // Keep one copy of a repeated message, newest last, and never more than three on screen.
    setNotices((prev) => [...prev.filter((n) => n.title !== title || n.body !== body), notice].slice(-3));
  }, []);

  const dismissNotice = useCallback((id: number) => {
    setNotices((prev) => prev.filter((n) => n.id !== id));
  }, []);

  // Once he can hear again, the notice saying he can't is out of date
  useEffect(() => {
    if (!voiceProblem) setNotices((prev) => prev.filter((n) => n.title !== CANNOT_HEAR_TITLE));
  }, [voiceProblem]);

  const sendAction = useCallback((action: string, payload: Record<string, unknown> = {}) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ action, payload }));
    return true;
  }, []);

  const triggerListen = useCallback(() => {
    if (voiceProblemRef.current) {
      addNotice("error", CANNOT_HEAR_TITLE, voiceProblemRef.current);
      return;
    }
    audioRef.current?.stopAudio();
    // Talking to a muted mic would leave JARVIS listening forever, so turn it on first
    if (mutedRef.current) sendAction("TOGGLE_MUTE", { muted: false });
    sendAction("TRIGGER_LISTEN");
  }, [sendAction, addNotice]);

  const sendTextPrompt = useCallback(
    (text: string): boolean => {
      const clean = text.trim();
      if (!clean) return false;
      if (!sendAction("TEXT_PROMPT", { text: clean })) {
        addNotice("error", "Not sent", "JARVIS is offline. Your message is still in the box, so you can send it once he's back.");
        return false;
      }
      audioRef.current?.stopAudio();
      setUserTranscript(clean);
      setWordBoundaries([]);
      setAssistantText("");
      return true;
    },
    [sendAction, addNotice]
  );

  const sendConfirmation = useCallback(
    (requestId: string, approved: boolean) => {
      sendAction("CONFIRM_RESPONSE", { request_id: requestId, approved });
      setPendingConfirmation(null);
    },
    [sendAction]
  );

  const interruptSpeech = useCallback(() => {
    audioRef.current?.stopAudio();
    sendAction("INTERRUPT_SPEECH");
  }, [sendAction]);

  const toggleMute = useCallback(
    (explicitMuted?: boolean) => {
      const payload = typeof explicitMuted === "boolean" ? { muted: explicitMuted } : {};
      sendAction("TOGGLE_MUTE", payload);
    },
    [sendAction]
  );

  const resetMemory = useCallback(() => {
    if (!sendAction("RESET_MEMORY")) return false;
    setUserTranscript("");
    setAssistantText("Conversation memory cleared, Sir.");
    setWordBoundaries([]);
    return true;
  }, [sendAction]);

  const closeAntigravitySession = useCallback(() => {
    sendAction("CLOSE_ANTIGRAVITY_SESSION");
    setAntigravitySession(null);
    setAntigravityReport(null);
  }, [sendAction]);

  useEffect(() => {
    let unmounted = false;
    let retryDelayMs = 1500;

    const connect = () => {
      if (unmounted) return;
      try {
        const ws = new WebSocket(JARVIS_WS_URL);
        wsRef.current = ws;

        ws.onopen = () => {
          if (unmounted) return;
          setConnected(true);
          setPendingConfirmation(null);
          retryDelayMs = 1500;
          // The connect event doesn't say whether the mic is muted, so ask. The mic icon must never be wrong.
          fetch(`${JARVIS_HTTP_URL}/api/status`)
            .then((res) => (res.ok ? res.json() : null))
            .then((status) => {
              if (unmounted || !status) return;
              if (typeof status.muted === "boolean") setMuted(status.muted);
              setVoiceProblem(typeof status.voice_problem === "string" ? status.voice_problem : "");
              if (status.vram) setSystemMetrics(status.vram as SystemMetricsPayload);
            })
            .catch(() => {});
        };

        ws.onmessage = (ev) => {
          if (unmounted) return;
          try {
            const envelope = JSON.parse(String(ev.data));
            const eventType = String(envelope.event || "");
            const envState = envelope.state as AssistantState | undefined;
            const payload = (envelope.payload || {}) as Record<string, unknown>;

            if (envState) {
              setState(envState);
            }

            switch (eventType) {
              case "STATE_CHANGE": {
                if (payload.previous_state === "PRE_EXECUTION_CONFIRM" && envState !== "PRE_EXECUTION_CONFIRM") {
                  setPendingConfirmation(null);
                }
                const reason = typeof payload.reason === "string" ? payload.reason : "";
                if (envState === "IDLE" && /^(voice|text)_error/.test(reason)) {
                  addNotice("error", "JARVIS couldn't finish that", describeTurnFailure(reason));
                  // The backend never closes the step list of a failed turn, so close it here.
                  setLiveSession((prev) =>
                    prev && prev.status === "RUNNING"
                      ? {
                          ...prev,
                          status: "ERROR",
                          what_happened: describeTurnFailure(reason),
                          what_is_next: "",
                          steps: prev.steps.map((s) => (s.status === "active" ? { ...s, status: "error" } : s)),
                        }
                      : prev
                  );
                }
                if (typeof payload.muted === "boolean") {
                  setMuted(payload.muted);
                }
                if (payload.vram && typeof payload.vram === "object") {
                  setSystemMetrics(payload.vram as SystemMetricsPayload);
                }
                if (envState === "IDLE") {
                  setToolStatus((prev) =>
                    prev && prev.status && prev.status !== "RUNNING" && prev.status !== "AWAITING_CONFIRMATION"
                      ? null
                      : prev
                  );
                }
                if (envState === "LISTENING" || envState === "THINKING" || envState === "SPEAKING") {
                  followupDeadlineRef.current = 0;
                  setFollowupRemainingSec(0);
                }
                if (envState === "IDLE" && typeof payload.followup_timeout_sec === "number" && payload.followup_timeout_sec > 0) {
                  setFollowupTimeoutSec(payload.followup_timeout_sec);
                  if (!audioRef.current?.isPlaying) {
                    followupDeadlineRef.current = Date.now() + payload.followup_timeout_sec * 1000;
                    setFollowupRemainingSec(Math.ceil(payload.followup_timeout_sec));
                  }
                }
                if (envState === "LISTENING" || envState === "THINKING") {
                  setWordBoundaries([]);
                  setAssistantText("");
                  if (envState === "LISTENING") {
                    audioRef.current?.stopAudio();
                  }
                }
                const spokenCandidate =
                  (typeof payload.spoken_response === "string" && payload.spoken_response) ||
                  (typeof payload.text === "string" && payload.text) ||
                  "";
                if (spokenCandidate) {
                  setAssistantText(spokenCandidate);
                }
                break;
              }
              case "TRANSCRIPT_PARTIAL": {
                if (typeof payload.text === "string") {
                  setUserTranscript(payload.text);
                }
                break;
              }
              case "TRANSCRIPT_FINAL": {
                if (typeof payload.text === "string") {
                  setUserTranscript(payload.text);
                }
                break;
              }
              case "TTS_AUDIO_CHUNK": {
                const b64 = typeof payload.audio_b64 === "string" ? payload.audio_b64 : "";
                const fmt = typeof payload.format === "string" ? payload.format : "mp3";
                if (b64) {
                  audioRef.current?.enqueueAudioChunk(b64, fmt);
                }
                break;
              }
              case "TTS_WORD_BOUNDARY": {
                const word = String(payload.word || "");
                const offset_ms = Number(payload.offset_ms || 0);
                const duration_ms = Number(payload.duration_ms || 120);
                if (word) {
                  setWordBoundaries((prev) => [...prev, { word, offset_ms, duration_ms }]);
                }
                break;
              }
              case "TTS_STREAM_END": {
                audioRef.current?.flushAudioStream();
                break;
              }
              case "VISUAL_CANVAS_UPDATE": {
                const canvasPayload = payload as unknown as VisualCanvasPayload;
                setVisualCanvas(canvasPayload);
                if (canvasPayload.mode && canvasPayload.mode !== "NONE") {
                  setCanvasRevision((n) => n + 1);
                }
                break;
              }
              case "CONFIRMATION_REQUIRED": {
                setPendingConfirmation({
                  request_id: String(payload.request_id || ""),
                  tool_name: String(payload.tool_name || "unknown_tool"),
                  arguments: (payload.arguments as Record<string, unknown>) || {},
                  timeout_seconds: Number(payload.timeout_seconds || 120),
                });
                break;
              }
              case "TOOL_STATUS": {
                const statusObj = payload as unknown as ToolStatusPayload;
                if (statusObj.tool === "reminder") {
                  addNotice("reminder", "Reminder", String(payload.message || ""));
                  break;
                }
                if (statusObj.tool === "web_monitor") {
                  addNotice("monitor", `${String(payload.name || "A website")} changed`, String(payload.diff_summary || payload.url || ""));
                  break;
                }
                if (statusObj.tool === "memory") break;
                if (statusObj.tool === "microphone" && "voice_problem" in payload) {
                  setVoiceProblem(typeof payload.voice_problem === "string" ? payload.voice_problem : "");
                }
                if (statusObj.status === "RUNNING" || statusObj.status === "DENIED") {
                  setPendingConfirmation((prev) => (prev && prev.tool_name === statusObj.tool ? null : prev));
                }
                if (typeof statusObj.muted === "boolean") {
                  setMuted(statusObj.muted);
                }
                if (statusObj.tool && statusObj.tool !== "microphone") {
                  setToolStatus(statusObj);
                }
                break;
              }
              case "SYSTEM_METRICS": {
                setSystemMetrics(payload as unknown as SystemMetricsPayload);
                break;
              }
              case "ANTIGRAVITY_REPORT": {
                setAntigravityReport(payload as unknown as AntigravityReportPayload);
                break;
              }
              case "ANTIGRAVITY_SESSION": {
                const sess = payload as unknown as AntigravitySessionPayload;
                if (sess && sess.active) {
                  setAntigravitySession({
                    ...sess,
                    tasks: Array.isArray(sess.tasks) ? sess.tasks : [],
                  });
                } else {
                  setAntigravitySession(null);
                  setAntigravityReport(null);
                }
                break;
              }
              case "SESSION_UPDATE": {
                const sess = payload as unknown as LiveSessionPayload;
                if (sess && sess.session_id) {
                  setLiveSession({
                    ...sess,
                    steps: Array.isArray(sess.steps) ? sess.steps : [],
                  });
                }
                break;
              }
              case "MODEL_STATUS": {
                const ms = payload as unknown as ModelStatusPayload;
                if (ms && ms.active_model) {
                  setModelStatus(ms);
                }
                break;
              }
              default:
                break;
            }
          } catch {
            // Ignore malformed JSON frames
          }
        };

        ws.onclose = () => {
          if (unmounted) return;
          setConnected(false);
          reconnectTimerRef.current = window.setTimeout(() => {
            retryDelayMs = Math.min(5000, Math.round(retryDelayMs * 1.4));
            connect();
          }, retryDelayMs);
        };

        ws.onerror = () => {
          ws.close();
        };
      } catch {
        reconnectTimerRef.current = window.setTimeout(connect, retryDelayMs);
      }
    };

    connect();
    return () => {
      unmounted = true;
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      wsRef.current?.close();
    };
  }, [addNotice]);

  // Notify backend & start exact follow-up silence countdown right when browser TTS audio ends
  const isAudioPlaying = Boolean(audioAnalyzer?.isPlaying);
  useEffect(() => {
    const wasPlaying = prevIsPlayingRef.current;
    prevIsPlayingRef.current = isAudioPlaying;
    if (wasPlaying && !isAudioPlaying) {
      sendAction("TTS_PLAYBACK_ENDED");
      if (state === "IDLE" && followupTimeoutSec > 0) {
        followupDeadlineRef.current = Date.now() + followupTimeoutSec * 1000;
        setFollowupRemainingSec(Math.ceil(followupTimeoutSec));
      }
    }
  }, [isAudioPlaying, state, followupTimeoutSec, sendAction]);

  // Smooth countdown timer for active follow-up conversation window
  useEffect(() => {
    if (followupRemainingSec <= 0 || state !== "IDLE") {
      return;
    }
    const timer = window.setInterval(() => {
      const remMs = followupDeadlineRef.current - Date.now();
      if (remMs <= 0) {
        followupDeadlineRef.current = 0;
        setFollowupRemainingSec(0);
      } else {
        setFollowupRemainingSec(Math.ceil(remMs / 1000));
      }
    }, 250);
    return () => window.clearInterval(timer);
  }, [followupRemainingSec, state]);

  /** Fraction (1 to 0) of the follow-up window left, read every frame by the core ring. */
  const getFollowupFraction = useCallback((): number => {
    if (followupDeadlineRef.current <= 0 || followupTimeoutSec <= 0) return 0;
    const left = (followupDeadlineRef.current - Date.now()) / (followupTimeoutSec * 1000);
    return Math.max(0, Math.min(1, left));
  }, [followupTimeoutSec]);

  // Listen for Tauri global shortcut custom window events when hosted inside Tauri v2
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onTauriTriggerListen = () => triggerListen();
    const onTauriToggleMute = () => toggleMute();
    window.addEventListener("jarvis:trigger-listen", onTauriTriggerListen);
    window.addEventListener("jarvis:toggle-mute", onTauriToggleMute);
    return () => {
      window.removeEventListener("jarvis:trigger-listen", onTauriTriggerListen);
      window.removeEventListener("jarvis:toggle-mute", onTauriToggleMute);
    };
  }, [triggerListen, toggleMute]);

  return {
    state,
    connected,
    muted,
    voiceProblem,
    userTranscript,
    assistantText,
    wordBoundaries,
    visualCanvas,
    canvasRevision,
    pendingConfirmation,
    toolStatus,
    systemMetrics,
    antigravityReport,
    antigravitySession,
    liveSession,
    notices,
    dismissNotice,
    modelStatus,
    followupRemainingSec,
    getFollowupFraction,
    dismissAntigravityReport: () => setAntigravityReport(null),
    closeAntigravitySession,
    triggerListen,
    sendTextPrompt,
    sendConfirmation,
    interruptSpeech,
    toggleMute,
    resetMemory,
  };
}
