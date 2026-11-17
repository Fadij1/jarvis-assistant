"""Interactive standalone microphone -> BilingualWhisperSTT verification script."""

from __future__ import annotations

import argparse
import time

import numpy as np

from backend.audio.mic_stream import MicStream
from backend.audio.stt_whisper import BilingualWhisperSTT
from backend.config import get_settings


def _vram_used_mb() -> int | None:
    try:
        import pynvml

        pynvml.nvmlInit()
        try:
            mem = pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0))
            return int(mem.used) // (1024 * 1024)
        finally:
            pynvml.nvmlShutdown()
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Record live microphone speech and test BilingualWhisperSTT.")
    parser.add_argument("--seconds", type=float, default=5.0, help="Recording window duration in seconds.")
    args = parser.parse_args()

    settings = get_settings()
    print("Loading BilingualWhisperSTT on GPU...")
    vram_before = _vram_used_mb()
    stt = BilingualWhisperSTT(settings, local_files_only=True)
    vram_after = _vram_used_mb()
    if vram_before is not None and vram_after is not None:
        print(f"GPU VRAM: {vram_before} MiB -> {vram_after} MiB (delta={vram_after - vram_before:+d} MiB)")

    print("\nSay clearly: \"يا جارفيس افتح الفولدر بتاع البروجكت\"")
    for count in (3, 2, 1):
        print(f"Recording starts in {count}...")
        time.sleep(0.8)

    recorded: list[np.ndarray] = []
    mic = MicStream(settings=settings, on_audio_chunk=lambda c: recorded.append(c.copy()))
    mic.start()
    print(f">>> SPEAK NOW ({args.seconds:.1f}s) <<<")
    time.sleep(args.seconds)
    mic.stop()
    print("Recording stopped. Transcribing...")

    full_pcm = np.concatenate(recorded, axis=0) if recorded else np.empty(0, dtype=np.int16)
    result = stt.transcribe_pcm16(full_pcm)
    print("\nTranscription Result:")
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
