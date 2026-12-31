"""Preflight diagnostic script for the J.A.R.V.I.S. Windows 11 workstation.

Checks:
- Python runtime & virtual environment (.venv)
- Python package imports, API symbols & Windows CUDA 12 DLLs (cuBLAS / cuDNN 9)
- NVIDIA GPU & RTX 4060 VRAM baseline (nvidia-smi + pynvml + ctranslate2 CUDA)
- External CLI runtimes (Node.js/npm/npx, FFmpeg, Rust/cargo, MSVC Build Tools, WebView2; Go optional/deferred)
- Cloud LLM provider config (Groq / OpenRouter / Gemini) & Google Antigravity IDE paths
- Audio input (microphone) devices via sounddevice
- .env completeness & allowlisted workspace directories
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend.paths import ANTIGRAVITY_DATA_DIR, ANTIGRAVITY_IDE_CMD, DEFAULT_ALLOWLISTED_FOLDERS  # noqa: E402

ENV_PATH = REPO_ROOT / ".env"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"

REQUIRED_PACKAGES = [
    "fastapi",
    "uvicorn",
    "websockets",
    "pydantic",
    "pydantic_settings",
    "dotenv",
    "numpy",
    "sounddevice",
    "scipy",
    "sklearn",
    "tqdm",
    "requests",
    "openwakeword",
    "onnxruntime",
    "faster_whisper",
    "ctranslate2",
    "edge_tts",
    "kokoro_onnx",
    "soundfile",
    "openai",
    "google.genai",
    "mcp",
    "telegram",
    "pynvml",
    "googleapiclient",
    "google_auth_httplib2",
    "google_auth_oauthlib",
    "psutil",
    "httpx",
]

REQUIRED_SYMBOLS: list[tuple[str, str]] = [
    ("mcp.server.fastmcp", "FastMCP"),
    ("mcp", "ClientSession"),
    ("mcp", "StdioServerParameters"),
    ("mcp.client.stdio", "stdio_client"),
    ("openwakeword.model", "Model"),
    ("openwakeword.utils", "download_models"),
    ("faster_whisper", "WhisperModel"),
    ("openai", "AsyncOpenAI"),
    ("google.genai", "Client"),
    ("google.genai.types", "FunctionDeclaration"),
    ("telegram.ext", "ApplicationBuilder"),
    ("pydantic_settings", "BaseSettings"),
    ("edge_tts", "Communicate"),
    ("kokoro_onnx", "Kokoro"),
]

PLACEHOLDER_PREFIXES = ("your_",)
PLACEHOLDER_EXACT = {"123456789"}


def _status_line(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:<4}] {label}{suffix}")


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


def _is_placeholder(value: str | None) -> bool:
    if not value:
        return True
    v = value.strip()
    return v in PLACEHOLDER_EXACT or any(v.startswith(p) for p in PLACEHOLDER_PREFIXES)


def _register_cuda_dll_dirs() -> list[Path]:
    discovered: list[Path] = []
    for sp_dir in sys.path:
        sp_path = Path(sp_dir)
        if sp_path.name != "site-packages":
            continue
        for rel in ("nvidia/cublas/bin", "nvidia/cudnn/bin"):
            candidate = sp_path / rel
            if candidate.is_dir():
                discovered.append(candidate)
                if hasattr(os, "add_dll_directory"):
                    os.add_dll_directory(str(candidate))
                os.environ["PATH"] = f"{candidate}{os.pathsep}{os.environ.get('PATH', '')}"
    return discovered


def _find_tool(cmd: str) -> str | None:
    found = shutil.which(cmd)
    if found:
        return found
    if sys.platform == "win32":
        candidates = [
            Path.home() / ".cargo" / "bin" / f"{cmd}.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / f"{cmd}.exe",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    return None


def check_python_and_packages() -> tuple[bool, list[str]]:
    print("\n=== Python & Package Compatibility ===")
    in_venv = sys.prefix != sys.base_prefix
    _status_line(
        "PASS" if in_venv else "WARN",
        f"Python {sys.version.split()[0]} ({sys.executable})",
        "inside .venv" if in_venv else "not running inside .venv",
    )

    packages = list(REQUIRED_PACKAGES)
    if sys.version_info >= (3, 13):
        packages.append("audioop")

    failed: list[str] = []
    for mod in packages:
        try:
            importlib.import_module(mod)
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{mod}: {exc}")

    for mod_name, symbol_name in REQUIRED_SYMBOLS:
        try:
            mod_obj = importlib.import_module(mod_name)
            if not hasattr(mod_obj, symbol_name):
                failed.append(f"{mod_name}.{symbol_name}: missing attribute")
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{mod_name}.{symbol_name}: {exc}")

    if failed:
        _status_line("FAIL", "Python imports & APIs", f"{len(failed)} failed")
        for item in failed:
            print(f"       - {item}")
    else:
        _status_line(
            "PASS",
            f"All {len(packages)} modules and {len(REQUIRED_SYMBOLS)} API symbols imported cleanly",
        )

    dll_dirs = _register_cuda_dll_dirs()
    cublas_dirs = [str(d) for d in dll_dirs if (d / "cublas64_12.dll").is_file()]
    cudnn_dirs = [str(d) for d in dll_dirs if (d / "cudnn_ops64_9.dll").is_file()]
    cublas_ok = bool(cublas_dirs)
    cudnn_ok = bool(cudnn_dirs)
    _status_line(
        "PASS" if cublas_ok else "FAIL",
        "CUDA cuBLAS DLL (cublas64_12.dll)",
        ", ".join(cublas_dirs) if cublas_ok else "missing nvidia-cublas-cu12 in .venv",
    )
    _status_line(
        "PASS" if cudnn_ok else "FAIL",
        "CUDA cuDNN 9 DLL (cudnn_ops64_9.dll)",
        ", ".join(cudnn_dirs) if cudnn_ok else "missing nvidia-cudnn-cu12==9.* in .venv",
    )
    return (not failed and cublas_ok and cudnn_ok), failed


def check_gpu() -> bool:
    print("\n=== GPU & VRAM Budget ===")
    smi_exe = shutil.which("nvidia-smi")
    if not smi_exe:
        _status_line("FAIL", "nvidia-smi", "not found on PATH")
        return False
    proc = subprocess.run(
        [smi_exe, "--query-gpu=name,driver_version,memory.total,memory.used,memory.free", "--format=csv,noheader"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        _status_line("FAIL", "nvidia-smi", proc.stderr.strip() or f"exit {proc.returncode}")
        return False
    _status_line("PASS", "nvidia-smi", proc.stdout.strip())

    try:
        import pynvml

        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
        total_mb = mem.total // (1024 * 1024)
        free_mb = mem.free // (1024 * 1024)
        used_mb = mem.used // (1024 * 1024)
        pynvml.nvmlShutdown()
        _status_line("PASS", "pynvml VRAM query", f"total={total_mb} MiB, used={used_mb} MiB, free={free_mb} MiB")
    except Exception as exc:  # noqa: BLE001
        _status_line("WARN", "pynvml VRAM query", str(exc))

    cuda_vis = os.environ.get("CUDA_VISIBLE_DEVICES")
    if cuda_vis is not None and cuda_vis.strip() not in ("", "0"):
        _status_line(
            "WARN",
            f"Env CUDA_VISIBLE_DEVICES={cuda_vis!r}",
            "masks GPU 0 on single-GPU laptops; unset or set to 0 for faster-whisper",
        )

    ct2_ok = False
    try:
        _register_cuda_dll_dirs()
        import ctranslate2

        cuda_count = ctranslate2.get_cuda_device_count()
        if cuda_count > 0:
            compute_types = sorted(ctranslate2.get_supported_compute_types("cuda"))
            ct2_ok = "int8_float16" in compute_types
            _status_line(
                "PASS" if ct2_ok else "WARN",
                f"ctranslate2 {ctranslate2.__version__} CUDA",
                f"devices={cuda_count}, compute_types={','.join(compute_types)}",
            )
        else:
            _status_line(
                "FAIL",
                f"ctranslate2 {ctranslate2.__version__} CUDA",
                "0 CUDA devices visible (check CUDA_VISIBLE_DEVICES)",
            )
    except Exception as exc:  # noqa: BLE001
        _status_line("FAIL", "ctranslate2 CUDA check", str(exc))

    return ct2_ok


def check_cli_tools() -> dict[str, bool]:
    print("\n=== System Runtimes & CLI Tools ===")
    required_tools = {
        "node": ("Node.js", ["--version"]),
        "npm": ("npm", ["--version"]),
        "npx": ("npx", ["--version"]),
        "ffmpeg": ("FFmpeg", ["-version"]),
        "rustc": ("Rust compiler (rustc)", ["--version"]),
        "cargo": ("Cargo", ["--version"]),
    }
    optional_tools = {
        "go": ("Go (optional — WhatsApp deferred)", ["version"]),
        "gcc": ("MinGW-w64 gcc (optional)", ["--version"]),
    }
    results: dict[str, bool] = {}

    for cmd, (label, extra_args) in required_tools.items():
        path = _find_tool(cmd)
        if not path:
            _status_line("FAIL", label, f"'{cmd}' not found on PATH")
            results[cmd] = False
            continue
        args = [path, *extra_args]
        if path.lower().endswith((".cmd", ".bat")):
            proc = subprocess.run(["cmd", "/c", *args], capture_output=True, text=True, check=False)
        else:
            proc = subprocess.run(args, capture_output=True, text=True, check=False)
        first_line = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ""
        ok = proc.returncode == 0
        _status_line("PASS" if ok else "FAIL", label, first_line.strip() or path)
        results[cmd] = ok

    for cmd, (label, extra_args) in optional_tools.items():
        path = _find_tool(cmd)
        if not path:
            _status_line("INFO", label, "not installed (skipped)")
            continue
        proc = subprocess.run([path, *extra_args], capture_output=True, text=True, check=False)
        first_line = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ""
        _status_line("INFO", label, first_line.strip() or path)

    if sys.platform == "win32":
        vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / (
            "Microsoft Visual Studio/Installer/vswhere.exe"
        )
        msvc_path = ""
        if vswhere.is_file():
            proc = subprocess.run(
                [
                    str(vswhere),
                    "-products",
                    "*",
                    "-requires",
                    "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                    "-property",
                    "installationPath",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            msvc_path = proc.stdout.strip().splitlines()[0] if proc.returncode == 0 and proc.stdout.strip() else ""
        results["msvc"] = bool(msvc_path)
        _status_line(
            "PASS" if msvc_path else "FAIL",
            "MSVC Build Tools (VC.Tools.x86.x64)",
            msvc_path or "not found via vswhere",
        )

        wv2_ver = ""
        try:
            import winreg

            for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for subkey in (
                    r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
                    r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
                ):
                    try:
                        with winreg.OpenKey(hkey, subkey) as key:
                            wv2_ver, _ = winreg.QueryValueEx(key, "pv")
                            if wv2_ver:
                                break
                    except OSError:
                        continue
                if wv2_ver:
                    break
        except Exception:  # noqa: BLE001
            wv2_ver = ""
        results["webview2"] = bool(wv2_ver)
        _status_line(
            "PASS" if wv2_ver else "FAIL",
            "WebView2 Runtime",
            wv2_ver or "not found in Windows registry",
        )

    return results


def check_cloud_llm_and_antigravity(env_vals: dict[str, str]) -> bool:
    print("\n=== Cloud LLM Orchestrator & Antigravity IDE ===")
    primary = env_vals.get("LLM_PRIMARY_PROVIDER", "groq")
    fallback = env_vals.get("LLM_FALLBACK_PROVIDER", "openrouter")
    _status_line("INFO", "LLM routing", f"primary={primary}, fallback={fallback} (Ollama skipped — GPU saved for STT/HUD)")

    has_groq = not _is_placeholder(env_vals.get("GROQ_API_KEY"))
    has_openrouter = not _is_placeholder(env_vals.get("OPENROUTER_API_KEY"))
    has_gemini = not _is_placeholder(env_vals.get("GEMINI_API_KEY"))
    _status_line(
        "PASS" if has_groq else "WARN",
        f"Groq ({env_vals.get('GROQ_MODEL', 'qwen/qwen3.8-27b')})",
        "API key configured" if has_groq else "GROQ_API_KEY still placeholder in .env",
    )
    _status_line(
        "PASS" if has_openrouter else "WARN",
        f"OpenRouter ({env_vals.get('OPENROUTER_MODEL', 'google/gemini-2.5-flash')})",
        "API key configured" if has_openrouter else "OPENROUTER_API_KEY still placeholder in .env",
    )
    _status_line(
        "PASS" if has_gemini else "INFO",
        f"Gemini fallback ({env_vals.get('GEMINI_FLASH_MODEL', 'gemini-2.5-flash')})",
        "API key configured" if has_gemini else "ignored / postponed",
    )

    agy_bin = Path(env_vals.get("ANTIGRAVITY_BIN_PATH") or ANTIGRAVITY_IDE_CMD)
    agy_bin_ok = agy_bin.is_file()
    _status_line(
        "PASS" if agy_bin_ok else "FAIL",
        "Antigravity IDE CLI (ANTIGRAVITY_BIN_PATH)",
        str(agy_bin),
    )

    agy_logs = Path(env_vals.get("ANTIGRAVITY_LOG_DIR") or ANTIGRAVITY_DATA_DIR / "logs")
    agy_logs_ok = agy_logs.is_dir()
    _status_line(
        "PASS" if agy_logs_ok else "WARN",
        "Antigravity log dir (ANTIGRAVITY_LOG_DIR)",
        str(agy_logs),
    )
    return agy_bin_ok


def check_local_model_caches(env_vals: dict[str, str]) -> bool:
    print("\n=== Local Audio & Speech Model Caches ===")
    import openwakeword

    oww_models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
    wake_model = env_vals.get("WAKE_WORD_MODEL", "hey_jarvis_v0.1")
    oww_ok = (oww_models_dir / f"{wake_model}.onnx").is_file()
    vad_ok = (oww_models_dir / "silero_vad.onnx").is_file()
    _status_line("PASS" if oww_ok else "WARN", f"openWakeWord ({wake_model}.onnx)", str(oww_models_dir))
    _status_line("PASS" if vad_ok else "WARN", "Silero VAD (silero_vad.onnx)", str(oww_models_dir))

    kokoro_model = Path(env_vals.get("KOKORO_MODEL_PATH", str(REPO_ROOT / "backend/models/kokoro/kokoro-v1.0.onnx")))
    kokoro_voices = Path(env_vals.get("KOKORO_VOICES_PATH", str(REPO_ROOT / "backend/models/kokoro/voices-v1.0.bin")))
    kokoro_ok = kokoro_model.is_file() and kokoro_voices.is_file()
    _status_line("PASS" if kokoro_ok else "WARN", "Kokoro-82M offline TTS", str(kokoro_model.parent))

    whisper_repo = env_vals.get("WHISPER_MODEL_SIZE", "deepdml/faster-whisper-large-v3-turbo-ct2")
    whisper_cache = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{whisper_repo.replace('/', '--')}"
    whisper_ok = whisper_cache.is_dir()
    _status_line("PASS" if whisper_ok else "WARN", f"faster-whisper ({whisper_repo})", str(whisper_cache))
    return oww_ok and vad_ok and kokoro_ok and whisper_ok


def check_audio_devices() -> bool:
    print("\n=== Audio Input Devices ===")
    try:
        import sounddevice as sd

        devices = sd.query_devices()
        inputs = [d for d in devices if d.get("max_input_channels", 0) > 0]
        if not inputs:
            _status_line("FAIL", "Microphone input devices", "no input devices detected")
            return False
        default_in = sd.default.device[0]
        _status_line("PASS", f"Detected {len(inputs)} input device(s)", f"default index={default_in}")
        return True
    except Exception as exc:  # noqa: BLE001
        _status_line("FAIL", "sounddevice query_devices", str(exc))
        return False


def check_env_and_folders(env_vals: dict[str, str]) -> bool:
    print("\n=== .env Completeness & Allowlisted Folders ===")
    example_vals = _parse_env_file(ENV_EXAMPLE_PATH)
    if not ENV_PATH.is_file():
        _status_line("FAIL", ".env file", f"missing at {ENV_PATH}")
        return False

    postponed_set = {"GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_CHAT_ID"}
    missing_keys = [k for k in example_vals if k not in env_vals or not env_vals[k]]
    placeholder_keys = [k for k, v in env_vals.items() if _is_placeholder(v)]
    active_placeholders = [k for k in placeholder_keys if k not in postponed_set]
    postponed_placeholders = [k for k in placeholder_keys if k in postponed_set]
    _status_line(
        "PASS" if not missing_keys else "FAIL",
        f".env keys ({len(env_vals)}/{len(example_vals)} defined)",
        "all required keys present" if not missing_keys else f"missing: {', '.join(missing_keys)}",
    )
    if active_placeholders:
        _status_line("WARN", "Placeholder secrets in .env", ", ".join(active_placeholders))
    if postponed_placeholders:
        _status_line("INFO", "Postponed placeholder keys in .env", ", ".join(postponed_placeholders))

    folders_raw = env_vals.get("ALLOWLISTED_FOLDERS") or json.dumps([str(f) for f in DEFAULT_ALLOWLISTED_FOLDERS])
    folders_ok = True
    try:
        folders = json.loads(folders_raw)
        for folder in folders:
            exists = Path(folder).is_dir()
            if not exists:
                folders_ok = False
            _status_line("PASS" if exists else "FAIL", f"Allowlisted folder: {folder}")
    except json.JSONDecodeError as exc:
        _status_line("FAIL", "ALLOWLISTED_FOLDERS JSON", str(exc))
        folders_ok = False

    return not missing_keys and folders_ok


def main() -> int:
    print("J.A.R.V.I.S. Preflight Diagnostic (scripts/doctor.py)")
    env_vals = _parse_env_file(ENV_PATH)

    py_ok, _ = check_python_and_packages()
    gpu_ok = check_gpu()
    cli_res = check_cli_tools()
    llm_agy_ok = check_cloud_llm_and_antigravity(env_vals)
    models_ok = check_local_model_caches(env_vals)
    audio_ok = check_audio_devices()
    env_ok = check_env_and_folders(env_vals)

    all_ok = py_ok and gpu_ok and all(cli_res.values()) and llm_agy_ok and models_ok and audio_ok and env_ok
    print("\n=== Summary ===")
    print("READY" if all_ok else "INCOMPLETE — review [FAIL] / [WARN] items above.")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
