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
  workspace?: string;
  task_title?: string;
  summary: string;
  files_modified?: string[];
  changed_files?: string[];
  run_command?: string;
  result_url?: string;
  output_preview?: string;
  status?: string;
}

export interface SessionStepItem {
  id: string;
  index: number;
  title: string;
  detail: string;
  status: "completed" | "active" | "pending" | "warning" | "error";
  model?: string | null;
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
  status: "RUNNING" | "AWAITING_CONFIRMATION" | "WAITING_FOR_ANTIGRAVITY" | "COMPLETED" | "ERROR";
  started_at: number;
  what_happened: string;
  what_is_next: string;
  steps: SessionStepItem[];
  changed_files?: string[];
  result_url?: string | null;
  output_preview?: string | null;
  show_popup?: boolean;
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
  const [liveSession, setLiveSession] = useState<LiveSessionPayload | null>(null);
  const [sessionOpen, setSessionOpen] = useState(false);
  const [recordingVoice, setRecordingVoice] = useState(false);
  const [unreadNotifications, setUnreadNotifications] = useState(0);

  const micStreamRef = useRef<MediaStream | null>(null);
  const micCtxRef = useRef<AudioContext | null>(null);
  const micProcRef = useRef<ScriptProcessorNode | null>(null);
  const micChunksRef = useRef<Float32Array[]>([]);
  const micSilenceTimerRef = useRef<number | null>(null);

  const sendAction = useCallback((action: string, payload: Record<string, unknown> = {}) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ action, payload }));
    return true;
  }, []);

  const stopBrowserVoiceCapture = useCallback(
    (sendAudio: boolean = true) => {
      if (micSilenceTimerRef.current !== null) {
        window.clearInterval(micSilenceTimerRef.current);
        micSilenceTimerRef.current = null;
      }
      if (micProcRef.current) {
        micProcRef.current.disconnect();
        micProcRef.current = null;
      }
      const srcRate = micCtxRef.current?.sampleRate || 48000;
      if (micCtxRef.current) {
        void micCtxRef.current.close();
        micCtxRef.current = null;
      }
      if (micStreamRef.current) {
        micStreamRef.current.getTracks().forEach((t) => t.stop());
        micStreamRef.current = null;
      }
      setRecordingVoice(false);

      const rawChunks = micChunksRef.current;
      micChunksRef.current = [];
      if (!sendAudio || rawChunks.length === 0) return;

      // Merge Float32 samples and downsample to 16 kHz Int16 PCM
      let totalLen = 0;
      for (const c of rawChunks) totalLen += c.length;
      if (totalLen < srcRate * 0.25) return;
      const merged = new Float32Array(totalLen);
      let off = 0;
      for (const c of rawChunks) {
        merged.set(c, off);
        off += c.length;
      }
      const targetRate = 16000;
      const ratio = srcRate / targetRate;
      const outLen = Math.max(1, Math.floor(merged.length / ratio));
      const int16 = new Int16Array(outLen);
      for (let i = 0; i < outLen; i++) {
        const s = Math.max(-1, Math.min(1, merged[Math.min(merged.length - 1, Math.floor(i * ratio))] || 0));
        int16[i] = s < 0 ? s * 32768 : s * 32767;
      }
      const bytes = new Uint8Array(int16.buffer);
      let bin = "";
      for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
      sendAction("AUDIO_COMMAND", { pcm16_b64: window.btoa(bin), sample_rate: targetRate });
    },
    [sendAction]
  );

  const triggerListen = useCallback(() => {
    audioRef.current?.stopAudio();
    if (recordingVoice) {
      stopBrowserVoiceCapture(true);
      return;
    }
    sendAction("TRIGGER_LISTEN");
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      return;
    }
    void navigator.mediaDevices
      .getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
      .then((stream) => {
        const AudioCtx =
          window.AudioContext ||
          (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        const ctx = new AudioCtx();
        const source = ctx.createMediaStreamSource(stream);
        const proc = ctx.createScriptProcessor(4096, 1, 1);
        micStreamRef.current = stream;
        micCtxRef.current = ctx;
        micProcRef.current = proc;
        micChunksRef.current = [];
        setRecordingVoice(true);

        let heardSpeech = false;
        let lastSpeechTs = Date.now();
        const startedTs = Date.now();

        proc.onaudioprocess = (ev) => {
          const input = ev.inputBuffer.getChannelData(0);
          micChunksRef.current.push(new Float32Array(input));
          let peak = 0;
          for (let i = 0; i < input.length; i++) {
            const v = Math.abs(input[i]);
            if (v > peak) peak = v;
          }
          if (peak > 0.015) {
            heardSpeech = true;
            lastSpeechTs = Date.now();
          }
        };
        source.connect(proc);
        proc.connect(ctx.destination);

        micSilenceTimerRef.current = window.setInterval(() => {
          const elapsed = Date.now() - startedTs;
          const silentMs = Date.now() - lastSpeechTs;
          if ((heardSpeech && silentMs >= 1300) || (!heardSpeech && elapsed >= 6500) || elapsed >= 18000) {
            stopBrowserVoiceCapture(heardSpeech);
            if (!heardSpeech) {
              sendAction("CANCEL_LISTEN");
            }
          }
        }, 200);
      })
      .catch(() => {
        // Fallback silently to backend PortAudio TRIGGER_LISTEN
      });
  }, [recordingVoice, sendAction, stopBrowserVoiceCapture]);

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
                  if (statusObj.status === "AWAITING_CONFIRMATION") {
                    setLiveSession((prev) =>
                      prev
                        ? {
                            ...prev,
                            status: "AWAITING_CONFIRMATION",
                            what_happened: `Awaiting user approval for ${statusObj.tool}`,
                            what_is_next: "Approve or reject in the Safety Authorization modal",
                          }
                        : prev
                    );
                  }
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
              case "SESSION_UPDATE": {
                const sessionPayload = payload as unknown as LiveSessionPayload;
                setLiveSession(sessionPayload);
                if (sessionPayload.show_popup !== false) {
                  setSessionOpen(true);
                }
                break;
              }
              case "NOTIFICATION": {
                if (typeof payload.unread_count === "number") {
                  setUnreadNotifications(payload.unread_count);
                } else {
                  setUnreadNotifications((c) => c + 1);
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
    dismissAntigravityReport: () => setAntigravityReport(null),
    liveSession,
    sessionOpen,
    setSessionOpen,
    recordingVoice,
    unreadNotifications,
    setUnreadNotifications,
    triggerListen,
    sendTextPrompt,
    sendConfirmation,
    interruptSpeech,
    toggleMute,
    resetMemory,
  };
}
