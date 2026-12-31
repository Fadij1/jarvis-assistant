"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export interface FrequencyBands {
  subBassEnergy: number;
  vocalMidEnergy: number;
  highFreqEnergy: number;
}

export interface AudioAnalyzerController {
  isPlaying: boolean;
  audioUnlocked: boolean;
  unlockAudio: () => Promise<void>;
  enqueueAudioChunk: (audioB64: string, format?: string) => void;
  flushAudioStream: () => void;
  stopAudio: () => void;
  getFrequencyBands: () => FrequencyBands;
  /** Live FFT magnitudes (0-255) while speech is playing, otherwise null. */
  getSpectrum: () => Uint8Array | null;
  getPlaybackElapsedMs: () => number;
}

function base64ToUint8Array(b64: string): Uint8Array {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function concatUint8Arrays(chunks: Uint8Array[]): Uint8Array {
  let total = 0;
  for (const c of chunks) total += c.byteLength;
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const c of chunks) {
    merged.set(c, offset);
    offset += c.byteLength;
  }
  return merged;
}

function averageRange(data: Uint8Array, startBin: number, endBinInclusive: number): number {
  const start = Math.max(0, startBin);
  const end = Math.min(data.length - 1, endBinInclusive);
  if (end < start) return 0;
  let sum = 0;
  for (let i = start; i <= end; i++) {
    sum += data[i];
  }
  return sum / ((end - start + 1) * 255);
}

/**
 * Web Audio API AnalyserNode FFT frequency extractor (subBassEnergy, vocalMidEnergy, highFreqEnergy)
 * and gapless MP3/WAV TTS playback scheduler.
 */
export function useAudioAnalyzer(): AudioAnalyzerController {
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const freqDataRef = useRef<Uint8Array<ArrayBuffer> | null>(null);
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const nextStartTimeRef = useRef<number>(0);
  const streamOriginTimeRef = useRef<number | null>(null);
  const pendingBytesRef = useRef<Uint8Array[]>([]);
  const decodeQueueRef = useRef<Promise<void>>(Promise.resolve());
  // Bumped by stopAudio() so chunks still waiting to decode are dropped instead of played.
  const playbackGenRef = useRef<number>(0);
  // Set when a reply has fully arrived, so the next chunk starts a new caption timeline.
  const nextChunkStartsStreamRef = useRef<boolean>(true);

  const [isPlaying, setIsPlaying] = useState(false);
  const [audioUnlocked, setAudioUnlocked] = useState(false);

  const ensureAudioContext = useCallback((): {
    ctx: AudioContext;
    analyser: AnalyserNode;
  } | null => {
    if (typeof window === "undefined") return null;
    if (!audioCtxRef.current) {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.82;
      analyser.connect(ctx.destination);

      audioCtxRef.current = ctx;
      analyserRef.current = analyser;
      freqDataRef.current = new Uint8Array(new ArrayBuffer(analyser.frequencyBinCount));
      setAudioUnlocked(ctx.state === "running");
    }
    return {
      ctx: audioCtxRef.current,
      analyser: analyserRef.current!,
    };
  }, []);

  const unlockAudio = useCallback(async () => {
    const pair = ensureAudioContext();
    if (!pair) return;
    if (pair.ctx.state === "suspended") {
      try {
        await pair.ctx.resume();
      } catch {
        // Ignore gesture requirement error until user clicks
      }
    }
    setAudioUnlocked(pair.ctx.state === "running");
  }, [ensureAudioContext]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleGesture = () => {
      void unlockAudio();
    };
    window.addEventListener("pointerdown", handleGesture, { passive: true });
    window.addEventListener("keydown", handleGesture, { passive: true });
    return () => {
      window.removeEventListener("pointerdown", handleGesture);
      window.removeEventListener("keydown", handleGesture);
    };
  }, [unlockAudio]);

  const scheduleBuffer = useCallback(
    (buffer: AudioBuffer) => {
      const pair = ensureAudioContext();
      if (!pair) return;
      const { ctx, analyser } = pair;
      if (ctx.state === "suspended") {
        void ctx.resume().then(() => setAudioUnlocked(ctx.state === "running"));
      }

      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(analyser);

      const now = ctx.currentTime;
      const startAt = Math.max(now + 0.01, nextStartTimeRef.current);
      if (streamOriginTimeRef.current === null || nextChunkStartsStreamRef.current) {
        streamOriginTimeRef.current = startAt;
        nextChunkStartsStreamRef.current = false;
      }
      nextStartTimeRef.current = startAt + buffer.duration;

      activeSourcesRef.current.add(source);
      setIsPlaying(true);

      source.onended = () => {
        activeSourcesRef.current.delete(source);
        if (activeSourcesRef.current.size === 0 && pendingBytesRef.current.length === 0) {
          setIsPlaying(false);
        }
      };
      source.start(startAt);
    },
    [ensureAudioContext]
  );

  const tryDecodeBytes = useCallback(
    async (bytes: Uint8Array, forceFlush: boolean, gen: number) => {
      const pair = ensureAudioContext();
      if (!pair || bytes.byteLength === 0) return;
      const { ctx } = pair;

      const copy = new ArrayBuffer(bytes.byteLength);
      new Uint8Array(copy).set(bytes);
      try {
        const audioBuffer = await ctx.decodeAudioData(copy);
        if (gen !== playbackGenRef.current) return;
        scheduleBuffer(audioBuffer);
      } catch {
        if (!forceFlush && gen === playbackGenRef.current) {
          pendingBytesRef.current.push(bytes);
        }
      }
    },
    [ensureAudioContext, scheduleBuffer]
  );

  const enqueueAudioChunk = useCallback(
    (audioB64: string, _format = "mp3") => {
      if (!audioB64) return;
      const chunkBytes = base64ToUint8Array(audioB64);
      const gen = playbackGenRef.current;
      decodeQueueRef.current = decodeQueueRef.current.then(async () => {
        if (gen !== playbackGenRef.current) return;
        if (pendingBytesRef.current.length > 0) {
          const combined = concatUint8Arrays([...pendingBytesRef.current, chunkBytes]);
          pendingBytesRef.current = [];
          await tryDecodeBytes(combined, false, gen);
        } else {
          await tryDecodeBytes(chunkBytes, false, gen);
        }
      });
    },
    [tryDecodeBytes]
  );

  const flushAudioStream = useCallback(() => {
    const gen = playbackGenRef.current;
    decodeQueueRef.current = decodeQueueRef.current.then(async () => {
      if (gen !== playbackGenRef.current) return;
      if (pendingBytesRef.current.length > 0) {
        const combined = concatUint8Arrays(pendingBytesRef.current);
        pendingBytesRef.current = [];
        await tryDecodeBytes(combined, true, gen);
        if (activeSourcesRef.current.size === 0) setIsPlaying(false);
      }
      nextChunkStartsStreamRef.current = true;
    });
  }, [tryDecodeBytes]);

  const stopAudio = useCallback(() => {
    playbackGenRef.current += 1;
    nextChunkStartsStreamRef.current = true;
    pendingBytesRef.current = [];
    for (const src of Array.from(activeSourcesRef.current)) {
      try {
        src.stop();
        src.disconnect();
      } catch {
        // Ignore already stopped source
      }
    }
    activeSourcesRef.current.clear();
    nextStartTimeRef.current = 0;
    streamOriginTimeRef.current = null;
    setIsPlaying(false);
  }, []);

  const getFrequencyBands = useCallback((): FrequencyBands => {
    const analyser = analyserRef.current;
    const freqData = freqDataRef.current;
    if (!analyser || !freqData || activeSourcesRef.current.size === 0) {
      return { subBassEnergy: 0, vocalMidEnergy: 0, highFreqEnergy: 0 };
    }
    analyser.getByteFrequencyData(freqData);
    return {
      subBassEnergy: averageRange(freqData, 0, 8),
      vocalMidEnergy: averageRange(freqData, 9, 64),
      highFreqEnergy: averageRange(freqData, 65, 128),
    };
  }, []);

  const getSpectrum = useCallback((): Uint8Array | null => {
    const analyser = analyserRef.current;
    const freqData = freqDataRef.current;
    if (!analyser || !freqData || activeSourcesRef.current.size === 0) return null;
    analyser.getByteFrequencyData(freqData);
    return freqData;
  }, []);

  const getPlaybackElapsedMs = useCallback((): number => {
    const ctx = audioCtxRef.current;
    const origin = streamOriginTimeRef.current;
    if (!ctx || origin === null) return 0;
    return Math.max(0, (ctx.currentTime - origin) * 1000);
  }, []);

  return {
    isPlaying,
    audioUnlocked,
    unlockAudio,
    enqueueAudioChunk,
    flushAudioStream,
    stopAudio,
    getFrequencyBands,
    getSpectrum,
    getPlaybackElapsedMs,
  };
}
