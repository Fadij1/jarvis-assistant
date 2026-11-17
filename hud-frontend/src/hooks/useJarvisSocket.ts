"use client";

/**
 * WebSocket client connecting to ws://127.0.0.1:8765/ws/hud
 * and managing binary/base64 TTS audio playback queue.
 *
 * TODO: Implement connection lifecycle, event envelope parsing, and confirmation responses.
 */
export function useJarvisSocket() {
  return {
    state: "IDLE" as const,
    connected: false,
  };
}
