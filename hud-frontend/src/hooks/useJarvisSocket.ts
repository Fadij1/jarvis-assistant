"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { AudioAnalyzerController } from "./useAudioAnalyzer";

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

const DEFAULT_WS_URL =
  process.env.NEXT_PUBLIC_JARVIS_WS_URL || "ws://127.0.0.1:8765/ws/hud";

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
  const [userTranscript, setUserTranscript] = useState("");
  const [assistantText, setAssistantText] = useState("");
  const [wordBoundaries, setWordBoundaries] = useState<WordBoundaryItem[]>([]);
  const [visualCanvas, setVisualCanvas] = useState<VisualCanvasPayload>({ mode: "NONE" });
  const [canvasOpen, setCanvasOpen] = useState(false);
  const [pendingConfirmation, setPendingConfirmation] = useState<ConfirmationPrompt | null>(null);
  const [toolStatus, setToolStatus] = useState<ToolStatusPayload | null>(null);
  const [systemMetrics, setSystemMetrics] = useState<SystemMetricsPayload | null>(null);
  const [antigravityReport, setAntigravityReport] = useState<AntigravityReportPayload | null>(null);
  const [antigravitySession, setAntigravitySession] = useState<AntigravitySessionPayload | null>(null);
  const [followupTimeoutSec, setFollowupTimeoutSec] = useState<number>(0);
  const [followupRemainingSec, setFollowupRemainingSec] = useState<number>(0);
  const followupDeadlineRef = useRef<number>(0);
  const prevIsPlayingRef = useRef<boolean>(false);

  const sendAction = useCallback((action: string, payload: Record<string, unknown> = {}) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ action, payload }));
    return true;
  }, []);

  const triggerListen = useCallback(() => {
    audioRef.current?.stopAudio();
    sendAction("TRIGGER_LISTEN");
  }, [sendAction]);

  const sendTextPrompt = useCallback(
    (text: string) => {
      const clean = text.trim();
      if (!clean) return;
      audioRef.current?.stopAudio();
      setUserTranscript(clean);
      setWordBoundaries([]);
      setAssistantText("");
      sendAction("TEXT_PROMPT", { text: clean });
    },
    [sendAction]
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
    sendAction("RESET_MEMORY");
    setUserTranscript("");
    setAssistantText("Conversation memory cleared, Sir.");
    setWordBoundaries([]);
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
        const ws = new WebSocket(DEFAULT_WS_URL);
        wsRef.current = ws;

        ws.onopen = () => {
          if (unmounted) return;
          setConnected(true);
          retryDelayMs = 1500;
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
              if (envState !== "PRE_EXECUTION_CONFIRM") {
                setPendingConfirmation(null);
              }
            }

            switch (eventType) {
              case "STATE_CHANGE": {
                if (typeof payload.muted === "boolean") {
                  setMuted(payload.muted);
                }
                if (payload.vram && typeof payload.vram === "object") {
                  setSystemMetrics(payload.vram as SystemMetricsPayload);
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
                  setCanvasOpen(true);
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
  }, []);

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
    userTranscript,
    assistantText,
    wordBoundaries,
    visualCanvas,
    canvasOpen,
    setCanvasOpen,
    pendingConfirmation,
    toolStatus,
    systemMetrics,
    antigravityReport,
    antigravitySession,
    followupRemainingSec,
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
