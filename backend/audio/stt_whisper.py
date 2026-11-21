"""Bilingual Egyptian Arabic + English speech-to-text via faster-whisper."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import site
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np

from backend.audio._ffmpeg import run_ffmpeg
from backend.config import Settings, is_secret_configured

logger = logging.getLogger(__name__)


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
    "Jarvis, يا جارفيس, قولي الـ GPU usage والـ CPU usage, الساعة كام دلوقتي, عامل إيه النهارده, "
    "اسمي فادي, افتح الـ Chrome browser, شوف الـ memory, افتح الـ workspace في Antigravity IDE, "
    "شوف الإيميلات في Gmail, اعمل commit للـ code, عايز أعرف إيه اللي في الفولدر ده, Python, FastAPI, Next.js."
)

CODE_SWITCH_HOTWORDS = (
    "Jarvis, GPU, CPU, VRAM, RAM, memory, Chrome, Edge, Spotify, Antigravity, "
    "workspace, folder, file, terminal, browser, Gmail, calendar, Windows"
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


def _pcm16_to_wav_bytes(pcm_int16: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode mono int16 PCM samples into an in-memory WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm_int16.tobytes())
    return buf.getvalue()


class BilingualWhisperSTT:
    """Code-switched Egyptian Arabic + English transcriber (local Whisper or fast free cloud STT)."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: Any | None = None,
        local_files_only: bool = False,
    ) -> None:
        self.settings = settings
        self.beam_size = settings.WHISPER_BEAM_SIZE
        self._genai_client: Any | None = None
        self.model: Any | None = None

        if model is not None:
            self.provider = "local"
            self.model = model
            return

        configured = (getattr(settings, "STT_PROVIDER", "auto") or "auto").strip().lower()
        if configured == "auto":
            if settings.WHISPER_DEVICE.lower() == "cpu":
                if is_secret_configured(settings.GROQ_API_KEY):
                    configured = "groq"
                elif is_secret_configured(settings.GEMINI_API_KEY):
                    configured = "gemini"
                else:
                    configured = "local"
            else:
                configured = "local"

        if configured == "gemini" and is_secret_configured(settings.GEMINI_API_KEY):
            from google import genai

            self.provider = "gemini"
            self._genai_client = genai.Client(api_key=settings.GEMINI_API_KEY)
            logger.info("BilingualWhisperSTT initialized using Gemini cloud STT (0 local RAM).")
            return

        if configured == "groq" and is_secret_configured(settings.GROQ_API_KEY):
            self.provider = "groq"
            logger.info("BilingualWhisperSTT initialized using Groq Whisper cloud STT (0 local RAM).")
            return

        from faster_whisper import WhisperModel

        self.provider = "local"
        self.model = WhisperModel(
            settings.WHISPER_MODEL_SIZE,
            device=settings.WHISPER_DEVICE,
            compute_type=settings.WHISPER_COMPUTE_TYPE,
            cpu_threads=4,
            num_workers=1,
            local_files_only=local_files_only,
        )

    def _transcribe_with_gemini(self, pcm: np.ndarray) -> dict[str, Any]:
        from google.genai import types

        wav_bytes = _pcm16_to_wav_bytes(pcm, self.settings.MIC_SAMPLE_RATE)
        prompt = (
            "Transcribe the spoken audio verbatim (English or Egyptian Arabic). "
            "If the audio contains technical words like Jarvis, Antigravity, Chrome, RStudio, "
            "or calculator, spell them accurately in English. "
            "Output ONLY the transcribed text. If there is only silence, breathing, or background noise, "
            "output NONE."
        )
        text = ""
        for model_name in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
            try:
                resp = self._genai_client.models.generate_content(
                    model=model_name,
                    contents=[prompt, types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")],
                )
                text = (resp.text or "").strip()
                break
            except Exception as exc:  # noqa: BLE001
                logger.debug("Gemini STT model '%s' failed: %s", model_name, exc)

        if not text or text.upper() == "NONE" or text.lower() in _HALLUCINATION_EXACT:
            text = ""
        has_ar = contains_arabic_text(text)
        return {
            "text": text,
            "detected_language": "ar" if has_ar else ("en" if text else None),
            "language_probability": 0.95 if text else 0.0,
            "contains_arabic": has_ar,
        }

    def _transcribe_with_groq(self, pcm: np.ndarray) -> dict[str, Any]:
        import httpx

        wav_bytes = _pcm16_to_wav_bytes(pcm, self.settings.MIC_SAMPLE_RATE)
        url = f"{self.settings.GROQ_BASE_URL.rstrip('/')}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {self.settings.GROQ_API_KEY}"}
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        data = {"model": "whisper-large-v3-turbo", "prompt": BILINGUAL_INITIAL_PROMPT, "temperature": "0"}
        text = ""
        try:
            with httpx.Client(timeout=12.0) as client:
                resp = client.post(url, headers=headers, data=data, files=files)
                resp.raise_for_status()
                text = str(resp.json().get("text") or "").strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Groq cloud STT failed: %s", exc)
        if text.lower() in _HALLUCINATION_EXACT:
            text = ""
        has_ar = contains_arabic_text(text)
        return {
            "text": text,
            "detected_language": "ar" if has_ar else ("en" if text else None),
            "language_probability": 0.96 if text else 0.0,
            "contains_arabic": has_ar,
        }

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

        # Automatic gain normalization for quiet laptop microphones so speech consonants
        # stay clear for Whisper without amplifying pure ambient room noise.
        peak = float(np.max(np.abs(audio_f32)))
        if 0.004 < peak < 0.65:
            gain = min(12.0, 0.65 / peak)
            audio_f32 = np.clip(audio_f32 * gain, -1.0, 1.0)

        if self.provider in ("gemini", "groq"):
            if audio_rms < 0.004:
                return {
                    "text": "",
                    "detected_language": None,
                    "language_probability": 0.0,
                    "contains_arabic": False,
                }
            boosted_pcm = np.clip(audio_f32 * 32768.0, -32768.0, 32767.0).astype(np.int16)
            if self.provider == "gemini":
                return self._transcribe_with_gemini(boosted_pcm)
            return self._transcribe_with_groq(boosted_pcm)

        segments, info = self.model.transcribe(
            audio_f32,
            language=None,
            multilingual=True,
            beam_size=self.beam_size,
            best_of=self.beam_size,
            temperature=0.0,
            repetition_penalty=1.05,
            condition_on_previous_text=False,
            initial_prompt=BILINGUAL_INITIAL_PROMPT,
            hotwords=CODE_SWITCH_HOTWORDS,
            vad_filter=False,
        )

        seg_list = list(segments)
        detected_lang = getattr(info, "language", None)
        lang_prob = float(getattr(info, "language_probability", 0.0) or 0.0)

        # Handle non-(en,ar) guesses OR uncertain English detections (often triggered when
        # code-switched Egyptian Arabic speech starts with "Jarvis ..." or English nouns).
        should_try_ar = (detected_lang not in ("en", "ar", None)) or (
            detected_lang == "en" and lang_prob < 0.75
        )
        if should_try_ar:
            segments_ar, info_ar = self.model.transcribe(
                audio_f32,
                language="ar",
                multilingual=False,
                beam_size=self.beam_size,
                best_of=self.beam_size,
                temperature=0.0,
                repetition_penalty=1.05,
                condition_on_previous_text=False,
                initial_prompt=BILINGUAL_INITIAL_PROMPT,
                hotwords=CODE_SWITCH_HOTWORDS,
                vad_filter=False,
            )
            ar_seg_list = list(segments_ar)
            ar_text = " ".join(getattr(s, "text", "").strip() for s in ar_seg_list).strip()
            en_text = " ".join(getattr(s, "text", "").strip() for s in seg_list).strip()
            if detected_lang not in ("en", "ar", None) or (
                ar_text and contains_arabic_text(ar_text) and not contains_arabic_text(en_text)
            ):
                seg_list = ar_seg_list
                detected_lang = getattr(info_ar, "language", "ar")
                lang_prob = float(getattr(info_ar, "language_probability", lang_prob) or lang_prob)

        text_parts: list[str] = []
        for seg in seg_list:
            if not _is_hallucinated_segment(seg, audio_rms):
                text_parts.append(seg.text.strip())

        full_text = " ".join(text_parts).strip()
        if audio_rms < 0.002 and full_text.lower() in _HALLUCINATION_EXACT:
            full_text = ""

        return {
            "text": full_text,
            "detected_language": detected_lang,
            "language_probability": round(lang_prob, 3),
            "contains_arabic": contains_arabic_text(full_text),
        }

    async def transcribe_pcm16_async(self, pcm_int16: np.ndarray) -> dict[str, Any]:
        """Run transcribe_pcm16 off the asyncio event loop thread."""
        return await asyncio.to_thread(self.transcribe_pcm16, pcm_int16)

    def decode_audio_bytes_to_pcm16(self, audio_bytes: bytes, input_format: str = "ogg") -> np.ndarray:
        """Convert encoded audio bytes (e.g. Telegram .ogg or .mp3) to 16 kHz mono int16 PCM via ffmpeg."""
        if not audio_bytes:
            return np.empty(0, dtype=np.int16)

        stdout = run_ffmpeg(
            [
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
            ],
            audio_bytes,
        )
        return np.frombuffer(stdout, dtype=np.int16).copy()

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
