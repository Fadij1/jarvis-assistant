"""Bilingual Egyptian Arabic + English speech-to-text via faster-whisper."""

from __future__ import annotations

import asyncio
import os
import shutil
import site
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

from backend.config import Settings


def _register_cuda_dll_dirs() -> list[Path]:
    """Register pip-installed NVIDIA cuBLAS / cuDNN DLL directories on Windows."""
    discovered: list[Path] = []
    search_roots = list(dict.fromkeys([*site.getsitepackages(), *sys.path]))
    for root in search_roots:
        root_path = Path(root)
        if root_path.name != "site-packages":
            continue
        for subdir in ("nvidia/cublas/bin", "nvidia/cudnn/bin"):
            dll_dir = root_path / subdir
            if dll_dir.is_dir():
                discovered.append(dll_dir)
                if hasattr(os, "add_dll_directory"):
                    os.add_dll_directory(str(dll_dir))
                current_path = os.environ.get("PATH", "")
                if str(dll_dir) not in current_path:
                    os.environ["PATH"] = f"{dll_dir}{os.pathsep}{current_path}"
    return discovered


def _ensure_single_gpu_visible() -> None:
    """Guard against stale CUDA_VISIBLE_DEVICES=1 masking GPU 0 on single-GPU laptops."""
    cuda_vis = os.environ.get("CUDA_VISIBLE_DEVICES")
    if cuda_vis is None or cuda_vis.strip() in ("", "0"):
        return
    try:
        import pynvml

        pynvml.nvmlInit()
        try:
            if pynvml.nvmlDeviceGetCount() == 1:
                os.environ["CUDA_VISIBLE_DEVICES"] = "0"
        finally:
            pynvml.nvmlShutdown()
    except Exception:  # noqa: BLE001
        pass


_register_cuda_dll_dirs()
_ensure_single_gpu_visible()

BILINGUAL_INITIAL_PROMPT = (
    "Jarvis, يا جارفيس, افتح الـ workspace في Antigravity IDE, "
    "شوف الإيميلات في Gmail, اعمل commit للـ code, "
    "عايز أعرف إيه اللي في الفولدر ده, Python, FastAPI, Next.js, Three.js, Docker."
)

_HALLUCINATION_EXACT = {
    "thank you.",
    "thank you",
    "thanks for watching.",
    "thanks for watching!",
    "you",
    "...",
    "اشتركوا في القناة",
    "شكرا للمشاهدة",
}


def contains_arabic_text(text: str) -> bool:
    """Return True if text contains any character in the Arabic Unicode block."""
    return any("\u0600" <= ch <= "\u06FF" for ch in text)


def _find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    if sys.platform == "win32":
        winget_link = (
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Microsoft"
            / "WinGet"
            / "Links"
            / "ffmpeg.exe"
        )
        if winget_link.is_file():
            return str(winget_link)
    raise FileNotFoundError("ffmpeg executable not found on PATH or WinGet Links.")


def _is_hallucinated_segment(seg: Any, audio_rms: float) -> bool:
    text = (getattr(seg, "text", "") or "").strip()
    if not text:
        return True
    no_speech_prob = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
    avg_logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
    if no_speech_prob >= 0.85 and avg_logprob < -1.0:
        return True
    if audio_rms < 0.002 and text.lower() in _HALLUCINATION_EXACT:
        return True
    return False


class BilingualWhisperSTT:
    """Code-switched Egyptian Arabic + English transcriber running on CUDA INT8/FP16."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: Any | None = None,
        local_files_only: bool = False,
    ) -> None:
        self.settings = settings
        self.beam_size = settings.WHISPER_BEAM_SIZE

        if model is not None:
            self.model = model
        else:
            from faster_whisper import WhisperModel

            self.model = WhisperModel(
                settings.WHISPER_MODEL_SIZE,
                device=settings.WHISPER_DEVICE,
                compute_type=settings.WHISPER_COMPUTE_TYPE,
                cpu_threads=4,
                num_workers=1,
                local_files_only=local_files_only,
            )

    def transcribe_pcm16(self, pcm_int16: np.ndarray) -> dict[str, Any]:
        """Transcribe 16 kHz mono int16 PCM audio into text and language metadata."""
        pcm = np.asarray(pcm_int16, dtype=np.int16).reshape(-1)
        if pcm.size == 0:
            return {
                "text": "",
                "detected_language": None,
                "language_probability": 0.0,
                "contains_arabic": False,
            }

        audio_f32 = pcm.astype(np.float32) / 32768.0
        audio_rms = float(np.sqrt(np.mean(audio_f32 * audio_f32)))

        segments, info = self.model.transcribe(
            audio_f32,
            language=None,
            multilingual=True,
            beam_size=self.beam_size,
            best_of=3,
            temperature=0.0,
            condition_on_previous_text=False,
            initial_prompt=BILINGUAL_INITIAL_PROMPT,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 200},
        )

        text_parts: list[str] = []
        for seg in segments:
            if not _is_hallucinated_segment(seg, audio_rms):
                text_parts.append(seg.text.strip())

        full_text = " ".join(text_parts).strip()
        if audio_rms < 0.002 and full_text.lower() in _HALLUCINATION_EXACT:
            full_text = ""

        return {
            "text": full_text,
            "detected_language": getattr(info, "language", None),
            "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
            "contains_arabic": contains_arabic_text(full_text),
        }

    async def transcribe_pcm16_async(self, pcm_int16: np.ndarray) -> dict[str, Any]:
        """Run transcribe_pcm16 off the asyncio event loop thread."""
        return await asyncio.to_thread(self.transcribe_pcm16, pcm_int16)

    def decode_audio_bytes_to_pcm16(self, audio_bytes: bytes, input_format: str = "ogg") -> np.ndarray:
        """Convert encoded audio bytes (e.g. Telegram .ogg or .mp3) to 16 kHz mono int16 PCM via ffmpeg."""
        if not audio_bytes:
            return np.empty(0, dtype=np.int16)

        ffmpeg_exe = _find_ffmpeg()
        cmd = [
            ffmpeg_exe,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            input_format,
            "-i",
            "pipe:0",
            "-ar",
            str(self.settings.MIC_SAMPLE_RATE),
            "-ac",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ]
        proc = subprocess.run(cmd, input=audio_bytes, capture_output=True, check=False)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg failed decoding '{input_format}' audio: {err}")
        return np.frombuffer(proc.stdout, dtype=np.int16).copy()

    def transcribe_audio_bytes(self, audio_bytes: bytes, input_format: str = "ogg") -> dict[str, Any]:
        """Decode compressed audio bytes via ffmpeg and transcribe to text + language metadata."""
        pcm_int16 = self.decode_audio_bytes_to_pcm16(audio_bytes, input_format=input_format)
        return self.transcribe_pcm16(pcm_int16)

    async def transcribe_audio_bytes_async(
        self,
        audio_bytes: bytes,
        input_format: str = "ogg",
    ) -> dict[str, Any]:
        """Run decode_audio_bytes_to_pcm16 + transcribe_pcm16 off the event loop thread."""
        return await asyncio.to_thread(self.transcribe_audio_bytes, audio_bytes, input_format)
