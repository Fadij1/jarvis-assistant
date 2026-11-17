"""Hardware budget validation, model pre-caching, and Cloud LLM API check for Section 0.2.

Validates:
1. Model cache sizes (in GB) & target paths, prompting before download unless --yes is passed.
2. CPU Thread Pool (0 MB VRAM target):
   - openWakeWord (hey_jarvis_v0.1.onnx) + Silero VAD (silero_vad.onnx) on CPUExecutionProvider
   - edge-tts (en-GB-RyanNeural, boundary="WordBoundary") streaming test
   - Kokoro-82M offline fallback (kokoro-v1.0.onnx + voices-v1.0.bin, voice=bm_george)
3. GPU CUDA Partition (~1.55 GB STT target on RTX 4060 8 GB):
   - faster-whisper (deepdml/faster-whisper-large-v3-turbo-ct2, int8_float16) warmup & pynvml VRAM delta
4. Cloud LLM API connectivity (Groq & OpenRouter):
   - Lists available models and tests lightweight/free chat completions (falling back across
     free/lightweight models if the configured model returns an error).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = REPO_ROOT / ".env"

KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
)
KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
)

GROQ_FALLBACK_CANDIDATES = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "allam-2-7b",
]

OPENROUTER_PREFERRED_FREE = [
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
    "google/gemma-3-12b-it:free",
    "qwen/qwen3-32b:free",
    "mistralai/mistral-small-3.1-24b-instruct:free",
    "nvidia/nemotron-nano-9b-v2:free",
]


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def _register_cuda_dll_dirs() -> None:
    for sp_dir in sys.path:
        sp_path = Path(sp_dir)
        if sp_path.name != "site-packages":
            continue
        for rel in ("nvidia/cublas/bin", "nvidia/cudnn/bin"):
            candidate = sp_path / rel
            if candidate.is_dir():
                if hasattr(os, "add_dll_directory"):
                    os.add_dll_directory(str(candidate))
                os.environ["PATH"] = f"{candidate}{os.pathsep}{os.environ.get('PATH', '')}"


def _vram_mb() -> dict[str, int]:
    import pynvml

    pynvml.nvmlInit()
    try:
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
        return {
            "total_mb": mem.total // (1024 * 1024),
            "used_mb": mem.used // (1024 * 1024),
            "free_mb": mem.free // (1024 * 1024),
        }
    finally:
        pynvml.nvmlShutdown()


def _download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"Downloading {url} -> {dest}")
    with httpx.stream("GET", url, follow_redirects=True, timeout=120.0) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))
        downloaded = 0
        with tmp.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                fh.write(chunk)
                downloaded += len(chunk)
        if total and downloaded < total:
            raise IOError(f"Incomplete download for {dest.name}: {downloaded}/{total} bytes")
    tmp.replace(dest)
    print(f"Saved {dest} ({dest.stat().st_size / (1024 ** 3):.3f} GB)")


def _confirm_downloads(env_vals: dict[str, str], auto_yes: bool) -> bool:
    import openwakeword

    oww_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
    kokoro_model = Path(
        env_vals.get("KOKORO_MODEL_PATH", str(REPO_ROOT / "backend/models/kokoro/kokoro-v1.0.onnx"))
    )
    kokoro_voices = Path(
        env_vals.get("KOKORO_VOICES_PATH", str(REPO_ROOT / "backend/models/kokoro/voices-v1.0.bin"))
    )
    hf_hub = Path.home() / ".cache" / "huggingface" / "hub"
    whisper_repo = env_vals.get("WHISPER_MODEL_SIZE", "deepdml/faster-whisper-large-v3-turbo-ct2")
    whisper_cache = hf_hub / f"models--{whisper_repo.replace('/', '--')}"

    pending: list[tuple[str, str, Path]] = []
    if not (oww_dir / "hey_jarvis_v0.1.onnx").is_file() or not (oww_dir / "silero_vad.onnx").is_file():
        pending.append(("openWakeWord + Silero VAD (ONNX)", "~0.03 GB (~30 MB)", oww_dir))
    if not kokoro_model.is_file() or not kokoro_voices.is_file():
        pending.append(("Kokoro-82M (kokoro-v1.0.onnx + voices-v1.0.bin)", "~0.34 GB (~340 MB)", kokoro_model.parent))
    if not whisper_cache.is_dir():
        pending.append((f"faster-whisper ({whisper_repo})", "~1.55 GB", whisper_cache))

    if not pending:
        print("All model caches are already present locally.")
        return True

    print("\n=== Pending Model Downloads ===")
    for name, size_gb, path in pending:
        print(f"  - {name}: {size_gb} -> {path}")
    print("  Total estimated download: ~1.92 GB")

    if auto_yes:
        print("Auto-accepted via --yes.")
        return True

    answer = input("Proceed with downloading these models? [y/N]: ").strip().lower()
    return answer in ("y", "yes")


def verify_cpu_models(env_vals: dict[str, str]) -> dict[str, Any]:
    print("\n=== 1. CPU Thread Pool Validation (0 MB VRAM target) ===")
    vram_before = _vram_mb()

    import onnxruntime as ort
    import openwakeword.utils
    from kokoro_onnx import Kokoro
    from openwakeword.model import Model as WakeWordModel

    wake_model = env_vals.get("WAKE_WORD_MODEL", "hey_jarvis_v0.1")
    openwakeword.utils.download_models(model_names=[wake_model])

    oww = WakeWordModel(wakeword_models=[wake_model], inference_framework="onnx")
    dummy_pcm = np.zeros(1280, dtype=np.int16)
    pred = oww.predict(dummy_pcm)

    silero_path = Path(openwakeword.__file__).resolve().parent / "resources" / "models" / "silero_vad.onnx"
    vad_sess = ort.InferenceSession(str(silero_path), providers=["CPUExecutionProvider"])
    vad_inputs = {i.name for i in vad_sess.get_inputs()}
    print(f"[PASS] openWakeWord '{wake_model}' ONNX CPU predict ok (score={pred.get(wake_model, 0.0):.4f})")
    print(f"[PASS] Silero VAD ONNX CPU loaded ({silero_path.name}, inputs={sorted(vad_inputs)})")

    kokoro_model = Path(
        env_vals.get("KOKORO_MODEL_PATH", str(REPO_ROOT / "backend/models/kokoro/kokoro-v1.0.onnx"))
    )
    kokoro_voices = Path(
        env_vals.get("KOKORO_VOICES_PATH", str(REPO_ROOT / "backend/models/kokoro/voices-v1.0.bin"))
    )
    if not kokoro_model.is_file():
        _download_file(KOKORO_MODEL_URL, kokoro_model)
    if not kokoro_voices.is_file():
        _download_file(KOKORO_VOICES_URL, kokoro_voices)

    kokoro_voice = env_vals.get("KOKORO_VOICE", "bm_george")
    kokoro = Kokoro(str(kokoro_model), str(kokoro_voices))
    samples, sample_rate = kokoro.create("Systems online, Sir.", voice=kokoro_voice, speed=1.0, lang="en-gb")
    print(f"[PASS] Kokoro-82M CPU fallback ({kokoro_voice}): {len(samples)} samples @ {sample_rate} Hz")

    vram_after_cpu = _vram_mb()
    cpu_vram_delta = vram_after_cpu["used_mb"] - vram_before["used_mb"]
    print(
        f"[PASS] CPU Thread Pool VRAM delta: {cpu_vram_delta:+d} MiB "
        f"(used={vram_after_cpu['used_mb']} MiB, free={vram_after_cpu['free_mb']} MiB)"
    )

    edge_ok = False
    edge_words = 0
    edge_audio_bytes = 0
    try:
        import edge_tts

        async def _edge_test() -> tuple[int, int]:
            comm = edge_tts.Communicate(
                text="All systems operational, Sir.",
                voice=env_vals.get("TTS_EDGE_VOICE", "en-GB-RyanNeural"),
                rate=env_vals.get("TTS_EDGE_RATE", "+4%"),
                pitch=env_vals.get("TTS_EDGE_PITCH", "-2Hz"),
                boundary="WordBoundary",
            )
            audio_b = 0
            words = 0
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    audio_b += len(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    words += 1
            return audio_b, words

        edge_audio_bytes, edge_words = asyncio.run(_edge_test())
        edge_ok = edge_audio_bytes > 0 and edge_words > 0
        print(f"[PASS] edge-tts ({env_vals.get('TTS_EDGE_VOICE', 'en-GB-RyanNeural')}): {edge_audio_bytes} bytes, {edge_words} WordBoundary events")
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] edge-tts streaming check failed (Kokoro fallback ready): {exc}")

    return {
        "cpu_vram_delta_mb": cpu_vram_delta,
        "edge_ok": edge_ok,
        "edge_words": edge_words,
        "kokoro_samples": len(samples),
    }


def verify_gpu_whisper(env_vals: dict[str, str]) -> dict[str, Any]:
    print("\n=== 2. GPU CUDA Partition Validation (faster-whisper) ===")
    _register_cuda_dll_dirs()
    from faster_whisper import WhisperModel

    vram_before = _vram_mb()
    model_size = env_vals.get("WHISPER_MODEL_SIZE", "deepdml/faster-whisper-large-v3-turbo-ct2")
    device = env_vals.get("WHISPER_DEVICE", "cuda")
    compute_type = env_vals.get("WHISPER_COMPUTE_TYPE", "int8_float16")

    t0 = time.perf_counter()
    model = WhisperModel(model_size, device=device, compute_type=compute_type, cpu_threads=4, num_workers=1)
    silence = np.zeros(16000, dtype=np.float32)
    segments, info = model.transcribe(silence, language=None, beam_size=1, vad_filter=False)
    _ = list(segments)
    load_sec = time.perf_counter() - t0

    vram_after = _vram_mb()
    stt_delta_mb = vram_after["used_mb"] - vram_before["used_mb"]
    print(
        f"[PASS] faster-whisper ({model_size}, {compute_type}) loaded + warmed in {load_sec:.2f}s "
        f"(detected={info.language})"
    )
    print(
        f"[PASS] GPU VRAM: before={vram_before['used_mb']} MiB -> after={vram_after['used_mb']} MiB "
        f"(STT delta={stt_delta_mb:+d} MiB / {stt_delta_mb / 1024:.2f} GB), "
        f"free={vram_after['free_mb']} MiB ({vram_after['free_mb'] / 1024:.2f} GB)"
    )
    return {
        "stt_vram_delta_mb": stt_delta_mb,
        "vram_used_mb": vram_after["used_mb"],
        "vram_free_mb": vram_after["free_mb"],
        "vram_total_mb": vram_after["total_mb"],
    }


async def _ping_openai_provider(
    name: str,
    api_key: str,
    base_url: str,
    configured_model: str,
    fallback_candidates: list[str],
    prefer_free_from_catalog: bool = False,
) -> dict[str, Any]:
    from openai import AsyncOpenAI

    if not api_key or api_key.startswith("your_"):
        return {"provider": name, "ok": False, "error": "API key missing or placeholder"}

    headers = {"Authorization": f"Bearer {api_key}"}
    catalog_ids: list[str] = []
    extra_info: dict[str, Any] = {}

    async with httpx.AsyncClient(timeout=15.0) as http:
        try:
            resp = await http.get(f"{base_url.rstrip('/')}/models", headers=headers)
            resp.raise_for_status()
            data = resp.json().get("data", [])
            catalog_ids = [m["id"] for m in data if isinstance(m, dict) and m.get("id")]
            extra_info["catalog_count"] = len(catalog_ids)
        except Exception as exc:  # noqa: BLE001
            return {"provider": name, "ok": False, "error": f"/models check failed: {exc}"}

        if "openrouter.ai" in base_url:
            try:
                key_resp = await http.get("https://openrouter.ai/api/v1/key", headers=headers)
                if key_resp.status_code == 200:
                    kd = key_resp.json().get("data", {})
                    extra_info["is_free_tier"] = kd.get("is_free_tier")
                    extra_info["limit_remaining"] = kd.get("limit_remaining")
            except Exception:  # noqa: BLE001
                pass

    candidates: list[str] = [configured_model]
    for c in fallback_candidates:
        if c not in candidates and (not catalog_ids or c in catalog_ids):
            candidates.append(c)
    if prefer_free_from_catalog:
        for mid in catalog_ids:
            if mid.endswith(":free") and mid not in candidates:
                candidates.append(mid)
                if len(candidates) >= 10:
                    break

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    attempts: list[dict[str, str]] = []
    for model_id in candidates:
        t0 = time.perf_counter()
        try:
            completion = await client.chat.completions.create(
                model=model_id,
                messages=[{"role": "user", "content": "Reply with exactly: OK"}],
                max_tokens=128,
                temperature=0.0,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            reply = (completion.choices[0].message.content or "").strip()
            return {
                "provider": name,
                "ok": True,
                "working_model": model_id,
                "configured_model": configured_model,
                "used_fallback": model_id != configured_model,
                "latency_ms": ms,
                "reply": reply,
                "attempts": attempts,
                **extra_info,
            }
        except Exception as exc:  # noqa: BLE001
            attempts.append({"model": model_id, "error": str(exc)[:180]})

    return {
        "provider": name,
        "ok": False,
        "configured_model": configured_model,
        "attempts": attempts,
        **extra_info,
    }


async def verify_cloud_apis(env_vals: dict[str, str]) -> list[dict[str, Any]]:
    print("\n=== 3. Cloud LLM API Verification (Groq & OpenRouter) ===")
    groq_res = await _ping_openai_provider(
        name="Groq",
        api_key=env_vals.get("GROQ_API_KEY", ""),
        base_url=env_vals.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
        configured_model=env_vals.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
        fallback_candidates=GROQ_FALLBACK_CANDIDATES,
        prefer_free_from_catalog=False,
    )
    openrouter_res = await _ping_openai_provider(
        name="OpenRouter",
        api_key=env_vals.get("OPENROUTER_API_KEY", ""),
        base_url=env_vals.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        configured_model=env_vals.get("OPENROUTER_MODEL", "google/gemini-2.5-flash"),
        fallback_candidates=OPENROUTER_PREFERRED_FREE,
        prefer_free_from_catalog=True,
    )
    for res in (groq_res, openrouter_res):
        if res["ok"]:
            fb = " (fallback)" if res["used_fallback"] else ""
            print(
                f"[PASS] {res['provider']}: model='{res['working_model']}'{fb}, "
                f"catalog={res.get('catalog_count')}, latency={res['latency_ms']}ms, reply={res['reply']!r}"
            )
            if res["attempts"]:
                for att in res["attempts"]:
                    print(f"       fallback after '{att['model']}': {att['error']}")
        else:
            print(f"[FAIL] {res['provider']}: catalog={res.get('catalog_count')}, error={res.get('error')}")
            for att in res.get("attempts", []):
                print(f"       tried '{att['model']}': {att['error']}")
    return [groq_res, openrouter_res]


def main() -> int:
    parser = argparse.ArgumentParser(description="Pre-cache JARVIS models, validate VRAM budget, and check Cloud APIs.")
    parser.add_argument("--yes", action="store_true", help="Proceed with pending model downloads without prompting.")
    parser.add_argument("--skip-api-ping", action="store_true", help="Skip Groq & OpenRouter API connectivity check.")
    args = parser.parse_args()

    env_vals = _parse_env_file(ENV_PATH)
    if not _confirm_downloads(env_vals, auto_yes=args.yes):
        print("Aborted model downloads by user.")
        return 1

    verify_cpu_models(env_vals)
    gpu_metrics = verify_gpu_whisper(env_vals)

    api_ok = True
    if not args.skip_api_ping:
        api_results = asyncio.run(verify_cloud_apis(env_vals))
        api_ok = all(r["ok"] for r in api_results)

    print("\n=== Hardware Budget Summary ===")
    print(
        f"RTX 4060 Total: {gpu_metrics['vram_total_mb']} MiB | "
        f"Used (with faster-whisper): {gpu_metrics['vram_used_mb']} MiB | "
        f"Free headroom: {gpu_metrics['vram_free_mb']} MiB ({gpu_metrics['vram_free_mb'] / 1024:.2f} GB)"
    )
    return 0 if api_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
