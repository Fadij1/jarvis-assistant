# J.A.R.V.I.S. Personal AI Assistant — Complete A–Z Implementation Checklist

Exhaustive task and subtask breakdown covering every specification, constant, model, interface, integration, UI element, script, test, and verification step from [`jarvis_implementation_plan.txt`](./jarvis_implementation_plan.txt), plus production memory, observability, security, and CI/CD hardening.

Target Platform: **Windows 11** | **NVIDIA GeForce RTX 4060 Laptop GPU (8.0 GB VRAM)** | **User Profile:** `C:\Users\fadij`

> **Workflow Rule:** Whenever a task or subtask is completed, mark it `[x]` in this file, commit the change, and push to [`Fadij1/jarvis-assistant`](https://github.com/Fadij1/jarvis-assistant.git).

---

## Phase 0 — Architecture, Hardware Budget & Environment Setup

### 0.1 Repository & Monorepo Scaffolding
- [x] Create monorepo root directory (`c:\Users\fadij\Desktop\jarvis-assistant`) and subdirectories:
  - [x] `backend/` (`audio/`, `brain/`, `bridges/`, `credentials/`, `mcp_client/custom_servers/`)
  - [x] `services/whatsapp-mcp/` (`whatsapp-bridge/`, `whatsapp-mcp-server/`)
  - [x] `hud-frontend/` (`src/app/`, `src/hooks/`, `src/components/`, `src-tauri/src/`)
  - [x] `scripts/`
- [x] Create unimplemented architectural stubs for all 51 planned files (`pyproject.toml`, `requirements.txt`, Python modules, Next.js/TSX files, Tauri Cargo/JSON/Rust stubs, PowerShell/Batch scripts)
- [x] Configure `.gitignore` to exclude `.env`, `*.env.local`, `backend/credentials/*.json`, `.venv/`, `__pycache__/`, `hud-frontend/node_modules/`, `hud-frontend/.next/`, `hud-frontend/out/`, `hud-frontend/src-tauri/target/`, `services/whatsapp-mcp/whatsapp-bridge/store/`, `*.db`/`*.sqlite*`, and `*.log`
- [x] Create `.env.example`, `.env`, `mcp_servers.json`, `docker-compose.yml`, and `README.md`
- [x] Initialize Git repository on `main`, link remote `origin` to `https://github.com/Fadij1/jarvis-assistant.git`, and push initial scaffold (`bf466b9`)
- [x] Create and push A–Z [`CHECKLIST.md`](./CHECKLIST.md) (`a91223a`, `a23950c`)

### 0.2 Hardware Budget & System Prerequisites (Windows 11)
- [ ] Verify NVIDIA GPU driver and CUDA 12 compatibility via `nvidia-smi` (baseline check on 8.0 GB RTX 4060 Laptop GPU)
- [ ] Validate hardware VRAM partitioning budget:
  - [ ] CPU Thread Pool (`0.0 GB VRAM`): `openWakeWord` ONNX CPU (~40 MB RAM, `<3%` single-core CPU), `Silero VAD` ONNX CPU (~30 MB RAM, `<1 ms` per 32 ms frame), `edge-tts` (`en-GB-RyanNeural`, `0 MB VRAM`), `Kokoro-82M` fallback (~350 MB RAM/VRAM when active)
  - [ ] GPU CUDA Partition (`~6.8 GB` peak active VRAM, leaving `~1.2 GB` for Windows DWM + Three.js HUD): `faster-whisper` (`~1.55 GB` VRAM persistent) + Ollama (`~5.15 GB` VRAM with 8192 context and Flash Attention)
- [ ] Create isolated Python 3.11 virtual environment (Option A recommended over global Python 3.13.7):
  - [ ] Install `uv` (`winget install --id=astral-sh.uv -e`) or Python 3.11 (`winget install Python.Python.3.11`)
  - [ ] Run `uv venv .venv --python 3.11` at repo root
  - [ ] (If using Python 3.13.7 Option B instead) Verify `audioop-lts`, `ctranslate2>=4.6.0` (`cp313` wheel), `sounddevice`, and `openwakeword==0.6.0 --no-deps` compatibility
- [ ] Install Python dependencies into `.venv`:
  - [ ] Install `backend/requirements.txt`: `fastapi>=0.115.5`, `uvicorn[standard]>=0.32.1`, `websockets>=14.1`, `pydantic>=2.10.2`, `pydantic-settings>=2.6.1`, `python-dotenv>=1.0.1`, `numpy>=1.26.4`, `sounddevice>=0.5.1`, `scipy>=1.14.1`, `scikit-learn>=1.5.2`, `tqdm>=4.67.0`, `requests>=2.32.3`, `openwakeword==0.6.0`, `onnxruntime>=1.20.1`, `faster-whisper>=1.1.0`, `ctranslate2>=4.6.0`, `edge-tts>=6.1.19`, `kokoro-onnx>=0.3.9`, `soundfile>=0.12.1`, `audioop-lts; python_version >= "3.13"`, `ollama>=0.4.2`, `google-genai>=0.3.0`, `mcp>=1.1.2`, `python-telegram-bot>=21.9`, `nvidia-ml-py>=12.560.30`, `google-api-python-client>=2.154.0`, `google-auth-httplib2>=0.2.0`, `google-auth-oauthlib>=1.2.1`, `psutil>=6.1.0`, `httpx>=0.28.0`
  - [ ] Install CUDA 12 Windows DLL packages inside `.venv`: `nvidia-cublas-cu12` (`cublas64_12.dll`) and `nvidia-cudnn-cu12==9.*` (`cudnn_ops64_9.dll`)
  - [ ] Verify clean import of every package inside `.venv\Scripts\python.exe`
- [ ] Install Node.js LTS & npm and verify `npx -y @modelcontextprotocol/server-filesystem --help` runs
- [ ] Install Go 1.22+ (`winget install GoLang.Go`) and MSYS2/MinGW-w64 (`pacman -S mingw-w64-x86_64-gcc`) with `CGO_ENABLED=1` for `go-sqlite3`
- [ ] Install `ffmpeg` on system `PATH` and verify `ffmpeg -version` (needed for Telegram `.ogg` → 16 kHz PCM and WhatsApp `.ogg` Opus voice notes)
- [ ] Install Rust toolchain (`rustup`, `rustc`, `cargo`) + Windows MSVC Build Tools + WebView2 runtime for Tauri v2
- [ ] Install Ollama and configure GPU memory settings:
  - [ ] Set `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`
  - [ ] Pull primary model: `ollama pull qwen2.5-coder:7b-instruct-q4_K_M`
  - [ ] Pull secondary model: `ollama pull hermes3:8b-llama3.1-q4_K_M`
- [ ] Provision allowlisted workspace folders on disk:
  - [ ] `C:/Users/fadij/Desktop/JarvisWorkspace`
  - [ ] `C:/Users/fadij/Desktop/Projects`
  - [ ] `C:/Users/fadij/Documents/JarvisNotes`
- [ ] Configure `.env` with all 31 required environment variables (and keep `.env` untracked):
  - [ ] Server: `JARVIS_HOST=127.0.0.1`, `JARVIS_PORT=8765`, `LOG_LEVEL=INFO`
  - [ ] Audio/Wake/VAD: `MIC_SAMPLE_RATE=16000`, `MIC_CHANNELS=1`, `MIC_CHUNK_SAMPLES=1280`, `WAKE_WORD_MODEL=hey_jarvis_v0.1`, `WAKE_WORD_THRESHOLD=0.55`, `VAD_SPEECH_THRESHOLD=0.50`, `VAD_SILENCE_DURATION_MS=850`, `MAX_UTTERANCE_SECONDS=25`
  - [ ] Whisper STT: `WHISPER_MODEL_SIZE=deepdml/faster-whisper-large-v3-turbo-ct2`, `WHISPER_DEVICE=cuda`, `WHISPER_COMPUTE_TYPE=int8_float16`, `WHISPER_BEAM_SIZE=3`
  - [ ] TTS: `TTS_PRIMARY_PROVIDER=edge-tts`, `TTS_EDGE_VOICE=en-GB-RyanNeural`, `TTS_EDGE_RATE=+4%`, `TTS_EDGE_PITCH=-2Hz`, `TTS_FALLBACK_PROVIDER=kokoro`, `KOKORO_VOICE=bm_george`
  - [ ] LLM/VRAM: `OLLAMA_BASE_URL=http://127.0.0.1:11434`, `OLLAMA_PRIMARY_MODEL=qwen2.5-coder:7b-instruct-q4_K_M`, `OLLAMA_SECONDARY_MODEL=hermes3:8b-llama3.1-q4_K_M`, `GEMINI_API_KEY`, `GEMINI_FLASH_MODEL=gemini-2.5-flash`, `GEMINI_PRO_MODEL=gemini-2.5-pro`, `VRAM_MIN_FREE_MB=950`
  - [ ] Safety/Allowlists: `ALLOWLISTED_FOLDERS`, `HIGH_RISK_TOOLS`, `CONFIRMATION_TIMEOUT_SECONDS=120`
  - [ ] Bridges/Paths: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_ID`, `GOOGLE_CREDENTIALS_PATH`, `GOOGLE_TOKEN_PATH`, `ANTIGRAVITY_BIN_PATH`, `ANTIGRAVITY_LOG_DIR`
- [ ] Implement `scripts/setup_windows.ps1` automating CUDA path checks, `.venv` creation, pip installs, Node/Go verification, folder creation, and Ollama model pulls
- [ ] Create `scripts/doctor.py` preflight diagnostic script checking GPU/CUDA DLLs, `ffmpeg`, Go/MinGW, Ollama daemon/models, microphone devices, and `.env` completeness

---

## Phase 1 — Voice, Language & Wake-Word Pipeline + FastAPI Orchestrator

### 1.1 Configuration (`backend/config.py`) & State Machine (`backend/state_machine.py`)
- [ ] Implement `Settings(BaseSettings)` in `backend/config.py`:
  - [ ] Configure `model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")`
  - [ ] Define typed fields and defaults for all 31 `.env` keys (`list[str]` JSON parsing for `ALLOWLISTED_FOLDERS` and `HIGH_RISK_TOOLS`, `int` for `TELEGRAM_ALLOWED_CHAT_ID`, `Path` resolution for credential/log paths)
  - [ ] Add startup path validation & singleton `get_settings()` accessor
- [ ] Implement `backend/state_machine.py`:
  - [ ] Define `AssistantState(str, Enum)` with all 6 states: `IDLE`, `LISTENING`, `THINKING`, `EXECUTING_TOOL`, `PRE_EXECUTION_CONFIRM`, `SPEAKING`
  - [ ] Define valid transition table (e.g., `IDLE -> LISTENING`, `LISTENING -> THINKING | IDLE`, `THINKING -> EXECUTING_TOOL | PRE_EXECUTION_CONFIRM | SPEAKING | IDLE`, `PRE_EXECUTION_CONFIRM -> EXECUTING_TOOL | THINKING | IDLE`, `EXECUTING_TOOL -> THINKING | PRE_EXECUTION_CONFIRM | SPEAKING | IDLE`, `SPEAKING -> IDLE | LISTENING` for barge-in)
  - [ ] Implement standardized WebSocket JSON envelope builder: `{"event": <EventType>, "state": <AssistantState>, "timestamp": <float>, "payload": <dict>}`
  - [ ] Define event type constants/enum: `STATE_CHANGE`, `TRANSCRIPT_PARTIAL`, `TRANSCRIPT_FINAL`, `TTS_AUDIO_CHUNK`, `TTS_WORD_BOUNDARY`, `TTS_STREAM_END`, `VISUAL_CANVAS_UPDATE`, `CONFIRMATION_REQUIRED`, `TOOL_STATUS`, `SYSTEM_METRICS`
  - [ ] Implement async subscriber registry + `transition_to(new_state, payload)` and `emit_event(event, payload)` guarded by `asyncio.Lock`

### 1.2 Microphone Capture (`backend/audio/mic_stream.py`) & Wake-Word / VAD (`backend/audio/wake_word.py`)
- [ ] Implement `backend/audio/mic_stream.py`:
  - [ ] Configure `sounddevice.InputStream` at `samplerate=16000`, `channels=1`, `dtype="int16"`, `blocksize=1280` (80 ms chunks)
  - [ ] Implement bounded ring buffer (`collections.deque`) and non-blocking callback pushing chunks safely to processing loop
  - [ ] Support explicit input device selection/enumeration and automatic stream recovery if Windows audio endpoint/Bluetooth headset changes
  - [ ] Implement software mic-mute flag (drops/zeros input frames without closing stream)
  - [ ] Compute per-chunk RMS energy (`0.0–1.0`) for HUD `LISTENING` state reactivity
- [ ] Implement `WakeWordAndVADEngine` in `backend/audio/wake_word.py`:
  - [ ] Call `openwakeword.utils.download_models(model_names=[settings.WAKE_WORD_MODEL])` on init if missing
  - [ ] Initialize `WakeWordModel(wakeword_models=[settings.WAKE_WORD_MODEL], inference_framework="onnx")` strictly on CPU
  - [ ] Load `Silero VAD` ONNX model via `onnxruntime.InferenceSession` with `providers=["CPUExecutionProvider"]` and maintain recurrent hidden state `(h, c)` across frames
  - [ ] Implement 1.0 s pre-roll buffer: `collections.deque(maxlen=12)` (`12 * 1280 = 15,360` samples)
  - [ ] Implement `process_pcm16_chunk(pcm_int16: np.ndarray, vad_prob: float)`:
    - [ ] Idle wake detection: run `oww.predict(pcm_int16)` and trigger only when `score >= settings.WAKE_WORD_THRESHOLD` (0.55) AND `vad_prob >= 0.35`
    - [ ] Snapshot `preroll_buffer` into `active_utterance`, call `self.oww.reset()`, and dispatch `on_wake_detected(float(score))` via `asyncio.run_coroutine_threadsafe(..., self.loop)`
    - [ ] Utterance capture: compute `chunk_duration_ms = (len(pcm_int16) / settings.MIC_SAMPLE_RATE) * 1000.0`, accumulate `silence_ms` when `vad_prob < settings.VAD_SPEECH_THRESHOLD` (0.50), reset `silence_ms = 0.0` on speech
    - [ ] End utterance when `silence_ms >= settings.VAD_SILENCE_DURATION_MS` (850 ms) OR `total_seconds >= settings.MAX_UTTERANCE_SECONDS` (25 s), concatenate `np.concatenate(active_utterance, axis=0)`, and dispatch `on_utterance_ready(full_pcm)`
  - [ ] Implement `trigger_manual_listen()` (for HUD `Alt+Space` / push-to-talk) bypassing wake word directly into utterance capture
  - [ ] Implement barge-in / echo suppression during `SPEAKING` (require higher wake threshold or brief post-TTS cooldown so JARVIS speakers don't self-trigger)

### 1.3 Bilingual Code-Switched STT (`backend/audio/stt_whisper.py`)
- [ ] Implement Windows CUDA DLL discovery at module load:
  - [ ] Iterate `site.getsitepackages()` for `nvidia/cublas/bin` and `nvidia/cudnn/bin`, call `os.add_dll_directory(dll_path)`, and prepend to `os.environ["PATH"]`
- [ ] Implement `BilingualWhisperSTT` in `backend/audio/stt_whisper.py`:
  - [ ] Define `BILINGUAL_INITIAL_PROMPT` conditioning Egyptian Arabic + English technical terms (`"Jarvis, يا جارفيس, افتح الـ workspace في Antigravity IDE, إبعت رسالة على WhatsApp, شوف الإيميلات في Gmail, اعمل commit للـ code, عايز أعرف إيه اللي في الفولدر ده, Python, FastAPI, Next.js, Three.js, Docker."`)
  - [ ] Instantiate `WhisperModel(settings.WHISPER_MODEL_SIZE, device=settings.WHISPER_DEVICE, compute_type=settings.WHISPER_COMPUTE_TYPE, cpu_threads=4, num_workers=1)`
  - [ ] Implement `transcribe_pcm16(pcm_int16: np.ndarray) -> dict`:
    - [ ] Normalize `int16` to `float32` via `pcm_int16.astype(np.float32) / 32768.0`
    - [ ] Call `self.model.transcribe(..., language=None, beam_size=self.beam_size, best_of=3, temperature=0.0, condition_on_previous_text=False, initial_prompt=BILINGUAL_INITIAL_PROMPT, vad_filter=True, vad_parameters=dict(min_silence_duration_ms=400, speech_pad_ms=200))`
    - [ ] Join stripped segment texts and filter common empty/hallucinated silence artifacts
    - [ ] Detect Arabic script via Unicode range `"\u0600" <= ch <= "\u06FF"`
    - [ ] Return `{"text", "detected_language", "language_probability", "contains_arabic"}`
  - [ ] Add `transcribe_audio_bytes()` helper for Telegram `.ogg` → 16 kHz PCM conversion via `ffmpeg`
  - [ ] Run standalone test speaking `"يا جارفيس افتح الفولدر بتاع البروجكت"` and verify `contains_arabic: True` + `~1.55 GB` VRAM via `nvidia-smi`

### 1.4 British English Streaming TTS (`backend/audio/tts_engine.py`)
- [ ] Implement `JarvisTTSEngine` in `backend/audio/tts_engine.py`:
  - [ ] Primary provider (`edge-tts`): `edge_tts.Communicate(text=text, voice=settings.TTS_EDGE_VOICE, rate=settings.TTS_EDGE_RATE, pitch=settings.TTS_EDGE_PITCH)`
  - [ ] Stream `"audio"` chunks as base64 `TTS_AUDIO_CHUNK` (`{"audio_b64": ..., "format": "mp3"}`)
  - [ ] Stream `"WordBoundary"` events converting 100-ns ticks (`chunk["offset"] / 10000.0`, `chunk["duration"] / 10000.0`) into `TTS_WORD_BOUNDARY` (`{"word", "offset_ms", "duration_ms"}`)
  - [ ] Emit `TTS_STREAM_END` (`{}`) upon completion
  - [ ] Offline fallback provider (`kokoro-onnx`): synthesize with `bm_george` voice when `edge-tts` raises network/timeout errors, encode audio chunk + estimated word boundaries
  - [ ] Support `asyncio.Event` / `cancel()` for immediate barge-in abort mid-sentence
  - [ ] Implement `synthesize_ogg_bytes(text: str) -> bytes` via `ffmpeg` for Telegram `bot.send_voice` replies
  - [ ] Add optional local chime cues (wake-word chirp, safety-gate chime, error chime)

### 1.5 Hybrid LLM Brain, Prompts, Memory, VRAM Guard & Safety Gate
- [ ] Implement `backend/brain/prompts.py`:
  - [ ] Write `JARVIS_SYSTEM_PROMPT` enforcing Cairo workstation persona, Egyptian Arabic (`العامية المصرية`) & Franco-Arabic comprehension, concise British English speech (`"Sir"`, `<3` sentences unless deep detail requested), and zero markdown tables/code blocks in `spoken_response`
  - [ ] Define Pydantic schemas for structured JSON output:
    - [ ] `ChartSeries` (`key`, `color`), `ChartData` (`type`: `area|bar|line|radar`, `x_key`, `series`, `data`)
    - [ ] `HudCanvasPayload` (`mode`: `NONE|MERMAID|RECHARTS|SVG_ANIMATION|CODE_DIFF`, `title`, `mermaid_code`, `chart_data`, `svg_markup`, `code_diff`)
    - [ ] `JarvisTurnOutput` (`spoken_response`, `hud_canvas`)
  - [ ] Implement JSON extractor/repair helper handling raw JSON, fenced ` ```json ` blocks, or plain-text fallback
- [ ] Implement `backend/brain/vram_guard.py`:
  - [ ] Initialize `pynvml.nvmlInit()` and acquire `nvmlDeviceGetHandleByIndex(0)`
  - [ ] Implement `get_vram_status_mb() -> dict` returning `total_mb`, `used_mb`, `free_mb`, and GPU utilization/temperature if available
  - [ ] Implement `is_fullscreen_gpu_workload_active() -> bool` using Win32 foreground window bounds + `psutil` process inspection for DX12/Vulkan games/renderers
  - [ ] Implement `unload_ollama_model()` calling `POST {OLLAMA_BASE_URL}/api/generate` with `{"model": model_name, "keep_alive": 0}` (`timeout=5.0`)
  - [ ] Run async monitor task every `3` seconds: broadcast `SYSTEM_METRICS` over WebSocket and trigger Ollama eviction if `free_mb < settings.VRAM_MIN_FREE_MB` or fullscreen GPU workload detected
- [ ] Implement `backend/brain/safety_gate.py`:
  - [ ] Implement `PreExecutionSafetyGate(high_risk_tools, timeout_sec=120)`
  - [ ] Implement `requires_confirmation(tool_name) -> bool` checking `HIGH_RISK_TOOLS` (`send_email`, `reply_email`, `whatsapp_send_message`, `whatsapp_send_file`, `whatsapp_send_audio_message`, `delete_file`, `move_file`, `write_file`, `antigravity_run_command`)
  - [ ] Implement `request_approval(tool_name, tool_args, ws_broadcast_fn, telegram_notify_fn) -> bool`:
    - [ ] Generate 8-char `req_id = str(uuid.uuid4())[:8]` and `loop.create_future()` stored in `pending_confirmations[req_id]`
    - [ ] Broadcast `CONFIRMATION_REQUIRED` (`{"request_id", "tool_name", "arguments", "timeout_seconds"}`) to both HUD and Telegram simultaneously
    - [ ] Await `asyncio.wait_for(future, timeout=self.timeout_sec)`, returning `False` on `asyncio.TimeoutError`, and clean up `pending_confirmations.pop(req_id, None)`
  - [ ] Implement `resolve(request_id: str, approved: bool) -> bool` (safe & idempotent if triggered by both HUD and Telegram)
- [ ] Implement conversation memory & context budgeting (in `backend/brain/router.py` or `backend/brain/memory.py`):
  - [ ] Maintain shared sliding-window history across Desktop HUD and Telegram channels
  - [ ] Enforce 8,192-token budget (trimming/summarizing oldest turns) when calling local Ollama models
  - [ ] Optional SQLite/JSON persistence across restarts + voice/UI `"reset conversation"` command
- [ ] Implement `HybridBrainRouter` in `backend/brain/router.py`:
  - [ ] Initialize `ollama.AsyncClient(host=settings.OLLAMA_BASE_URL)` and `google.genai.Client(api_key=settings.GEMINI_API_KEY)`
  - [ ] Implement `select_backend(stt_meta, user_text)`:
    - [ ] Rule 1 (VRAM/Game): return `GEMINI_FLASH` if `free_mb < VRAM_MIN_FREE_MB` or fullscreen DX12/Vulkan active (after unloading Ollama)
    - [ ] Rule 2 (Language/Complexity): return `GEMINI_PRO` if keywords `["architecture", "diagram", "explain in detail", "design"]` appear; return `GEMINI_FLASH` if `contains_arabic` is `True` (especially > 8 words or multi-step reasoning)
    - [ ] Rule 3 (Fast Local Tooling): return `OLLAMA_LOCAL` (`qwen2.5-coder:7b-instruct-q4_K_M`, or `hermes3:8b-llama3.1-q4_K_M` secondary) for direct English or short commands
    - [ ] Rule 4 (Offline Fallback): catch Gemini network/API exceptions and fall back transparently to `OLLAMA_LOCAL`
  - [ ] Implement `process_turn(user_text, stt_meta, source, ws_broadcast_fn, telegram_notify_fn)`:
    - [ ] Bind unified MCP tool declarations (`ollama_tools` / Gemini `types.Tool`)
    - [ ] Execute multi-turn tool-calling loop (with max-hop guard, e.g. 6 iterations) dispatching via `mcp_manager.call_tool(...)`
    - [ ] Parse final JSON response into `spoken_response` + `hud_canvas`
    - [ ] Broadcast `VISUAL_CANVAS_UPDATE` if `hud_canvas.mode != "NONE"`

### 1.6 FastAPI Orchestrator & WebSocket Hub (`backend/main.py`)
- [ ] Implement `backend/main.py`:
  - [ ] Configure FastAPI `lifespan` async context manager for deterministic startup and graceful shutdown of: `Settings`, `JarvisStateMachine`, `PreExecutionSafetyGate`, `MCPClientPool`, `VRAMGuard`, `BilingualWhisperSTT`, `JarvisTTSEngine`, `HybridBrainRouter`, `WakeWordAndVADEngine`, `MicStream`, and `TelegramBridge`
  - [ ] Implement REST endpoints: `GET /health`, `GET /api/status`, `POST /api/mute`
  - [ ] Implement `WebSocket /ws/hud` hub:
    - [ ] Track connected HUD clients and fan-out envelopes asynchronously
    - [ ] Handle inbound HUD JSON messages: `TRIGGER_LISTEN`, `TEXT_PROMPT`, `CONFIRM_RESPONSE` (`request_id`, `approved`), `INTERRUPT_SPEECH`, `TOGGLE_MUTE`, `RESET_MEMORY`
  - [ ] Wire full voice loop: Wake Word / Hotkey → `LISTENING` → `THINKING` (emit `TRANSCRIPT_FINAL`, run `HybridBrainRouter`) → `PRE_EXECUTION_CONFIRM` / `EXECUTING_TOOL` → `SPEAKING` (stream `TTS_AUDIO_CHUNK` + `TTS_WORD_BOUNDARY` + `VISUAL_CANVAS_UPDATE`) → `IDLE`
  - [ ] **Phase 1 Verification:** Launch `uvicorn backend.main:app --port 8765`, say `"Hey Jarvis"`, and verify `en-GB-RyanNeural` spoken reply + printed/streamed word-boundary timestamps

---

## Phase 2 — MCP Tool Ecosystem & Two-Way Telegram Bridge

### 2.1 MCP Client Pool Manager (`backend/mcp_client/manager.py` & `mcp_servers.json`)
- [ ] Verify [`mcp_servers.json`](./mcp_servers.json) defines all 4 servers (`desktop-filesystem`, `whatsapp`, `google-workspace`, `antigravity-ide`) with exact repo & allowlist paths
- [ ] Implement `MCPClientPool` in `backend/mcp_client/manager.py`:
  - [ ] Load `mcp_servers.json` and connect each server via `AsyncExitStack`, `StdioServerParameters`, `stdio_client`, and `ClientSession.initialize()`
  - [ ] Isolate per-server startup failures so one offline/unauthenticated server logs an error without blocking startup
  - [ ] Call `session.list_tools()`, populate `tool_to_server`, build Ollama `{"type": "function", "function": ...}` schemas and Gemini `types.FunctionDeclaration` schemas
  - [ ] Implement `call_tool(tool_name, arguments, ws_broadcast_fn, telegram_notify_fn)`:
    - [ ] Check `safety_gate.requires_confirmation(tool_name)` → transition to `PRE_EXECUTION_CONFIRM` → await `request_approval()` → return `{"status": "REJECTED_BY_USER", "tool": tool_name}` if denied
    - [ ] Transition to `EXECUTING_TOOL`, emit `TOOL_STATUS` (`started`), execute `session.call_tool(tool_name, arguments)` with execution timeout, emit `TOOL_STATUS` (`completed`/`failed`), and return `{"status": "SUCCESS", "content": ...}`
  - [ ] Implement stdio child-process crash detection / reconnect helper and clean `exit_stack.aclose()` on shutdown

### 2.2 Desktop Filesystem MCP (`@modelcontextprotocol/server-filesystem`)
- [ ] Verify `@modelcontextprotocol/server-filesystem` connects over stdio with only the 3 allowlisted roots (`JarvisWorkspace`, `Projects`, `JarvisNotes`)
- [ ] Verify exposure of all 10 filesystem tools: `read_file`, `read_multiple_files`, `write_file`, `edit_file`, `create_directory`, `list_directory`, `move_file`, `search_files`, `get_file_info`, `list_allowed_directories`
- [ ] Test symlink / `../` path traversal rejection outside allowlisted directories
- [ ] Test that `write_file`, `move_file`, and `delete_file` pause for `PRE_EXECUTION_CONFIRM`

### 2.3 WhatsApp Bridge & MCP Server (`services/whatsapp-mcp/`)
- [ ] Clone `https://github.com/lharries/whatsapp-mcp.git` into `services/whatsapp-mcp/`
- [ ] Build/run Go `whatsmeow` bridge inside `services/whatsapp-mcp/whatsapp-bridge/` (`go run main.go`) with CGO + `mingw-w64-x86_64-gcc`
- [ ] Scan QR code from phone WhatsApp Linked Devices screen and verify `services/whatsapp-mcp/whatsapp-bridge/store/messages.db` populates
- [ ] Verify `services/whatsapp-mcp/whatsapp-mcp-server/main.py` runs under `.venv\Scripts\python.exe` and exposes:
  - [ ] `whatsapp_search_contacts`
  - [ ] `whatsapp_list_messages`
  - [ ] `whatsapp_list_chats`
  - [ ] `whatsapp_send_message` (gated by `HIGH_RISK_TOOLS`)
  - [ ] `whatsapp_send_file` (gated by `HIGH_RISK_TOOLS`)
  - [ ] `whatsapp_send_audio_message` (`ffmpeg` `.wav`/`.mp3` → `.ogg` Opus conversion, gated by `HIGH_RISK_TOOLS`)

### 2.4 Google Workspace MCP Server (`backend/mcp_client/custom_servers/workspace_mcp.py`)
- [ ] Create Google Cloud OAuth 2.0 Desktop credentials and save to `backend/credentials/google_oauth_client.json`
- [ ] Implement `FastMCP("google-workspace")` in `backend/mcp_client/custom_servers/workspace_mcp.py`:
  - [ ] Implement OAuth 2.0 `InstalledAppFlow` bootstrap & token auto-refresh for scopes `gmail.readonly`, `gmail.compose`, `calendar.events` saving to `backend/credentials/google_token.json`
  - [ ] Implement `@mcp.tool() summarize_unread_emails(max_results: int = 10)` (`q="is:unread category:primary"`, returning `id`, `threadId`, `from`, `subject`, `date`, `snippet`)
  - [ ] Implement `@mcp.tool() create_gmail_draft(to: str, subject: str, body: str)`
  - [ ] Implement `@mcp.tool() send_email(...)` and `@mcp.tool() reply_email(...)` (both in `HIGH_RISK_TOOLS`)
  - [ ] Implement `@mcp.tool() list_upcoming_calendar_events(hours_ahead: int = 24)` (`summary`, `start`, `end`, `htmlLink`)
  - [ ] Run `mcp.run(transport="stdio")`
- [ ] Run `workspace_mcp.py` interactively once to generate `google_token.json` and verify live Gmail/Calendar tool responses

### 2.5 Telegram Two-Way Bridge (`backend/bridges/telegram_bot.py`)
- [ ] Create bot via `@BotFather` and populate `TELEGRAM_BOT_TOKEN` & `TELEGRAM_ALLOWED_CHAT_ID` in `.env`
- [ ] Implement `backend/bridges/telegram_bot.py` using `python-telegram-bot` v21+ `ApplicationBuilder`:
  - [ ] Run async polling inside FastAPI's `asyncio` loop (`initialize()`, `start()`, `updater.start_polling()`, clean `stop()`/`shutdown()`)
  - [ ] Enforce strict security filter rejecting any update where `update.effective_chat.id != settings.TELEGRAM_ALLOWED_CHAT_ID`
  - [ ] Add command handlers: `/start`, `/status`, `/vram`, `/mute`, `/unmute`, `/reset`
  - [ ] Handle text messages (`filters.TEXT & ~filters.COMMAND`) → `HybridBrainRouter.process_turn(...)` → reply with British English summary
  - [ ] Handle voice notes (`filters.VOICE`): download `.ogg` to memory → convert via `ffmpeg` to 16 kHz mono PCM → transcribe via `BilingualWhisperSTT` (Egyptian Arabic + English) → execute `HybridBrainRouter.process_turn(...)` → reply with text + `en-GB-RyanNeural` `.ogg` voice note (`bot.send_voice`)
  - [ ] Implement `send_confirmation_prompt(payload)`: send `InlineKeyboardMarkup` with `"Approve Execution"` (`callback_data=f"confirm:{req_id}:yes"`) and `"Reject"` (`callback_data=f"confirm:{req_id}:no"`)
  - [ ] Implement `CallbackQueryHandler` (`pattern=r"^confirm:"`) calling `safety_gate.resolve(req_id, approved)` and editing the Telegram message to reflect the final decision
- [ ] **Phase 2 Verification:**
  - [ ] Send an Egyptian Arabic voice note from Telegram and verify two-way transcription + `en-GB-RyanNeural` voice reply
  - [ ] Trigger `"Jarvis, send a WhatsApp message to X saying I'll be late"` and verify `PRE_EXECUTION_CONFIRM` pauses until approved via Telegram inline button or HUD modal

---

## Phase 3 — Ultra-Futuristic 3D HUD & Visual Explanation Engine

### 3.1 Next.js 15 & Tailwind Setup (`hud-frontend/`)
- [ ] Run `npm install` inside `hud-frontend/` and verify `package.json` dependencies (`next`, `react`, `react-dom`, `@react-three/fiber`, `@react-three/drei`, `@react-three/postprocessing`, `three`, `mermaid`, `recharts`, `lucide-react`, `@tauri-apps/cli`, `tailwindcss`, `typescript`)
- [ ] Add `dompurify` and `@types/dompurify` for safe SVG mounting in `VisualCanvas.tsx`
- [ ] Add `postcss.config.mjs`, `src/app/globals.css`, and ESLint config (`eslint` / `eslint-config-next`) so `npm run lint` passes
- [ ] Configure `next.config.mjs` with `output: "export"` and `images: { unoptimized: true }`
- [ ] Configure `tailwind.config.ts` with futuristic HUD colors, glow shadows, and keyframe animations
- [ ] Verify `npx tsc --noEmit` and `npm run build` emit a clean static bundle to `hud-frontend/out/`

### 3.2 WebSocket & Web Audio FFT Hooks (`hud-frontend/src/hooks/`)
- [ ] Implement `useJarvisSocket.ts`:
  - [ ] Connect to `ws://127.0.0.1:8765/ws/hud` with exponential backoff auto-reconnect and `isConnected` status
  - [ ] Maintain reactive state for `assistantState`, `partialTranscript`, `finalTranscript`, `wordBoundaries`, `visualCanvasPayload`, `pendingConfirmation`, `activeTools`, and `systemMetrics`
  - [ ] Route `TTS_AUDIO_CHUNK` and `TTS_STREAM_END` directly into `useAudioAnalyzer` queue, and clear stale captions/audio on new utterance or `IDLE`
  - [ ] Expose outbound senders: `sendApproval(requestId, approved)`, `triggerListen()`, `interruptSpeech()`, `toggleMute()`, `sendTextPrompt(text)`
- [ ] Implement `useAudioAnalyzer.ts`:
  - [ ] Create shared `AudioContext` + `AnalyserNode` (`fftSize = 512`, `smoothingTimeConstant = 0.82`)
  - [ ] Decode base64 MP3 `TTS_AUDIO_CHUNK` buffers and schedule gapless sequential playback
  - [ ] Track `playbackStartMs` from `audioContext.currentTime * 1000` for word-boundary synchronization
  - [ ] Sample `analyser.getByteFrequencyData(freqArray)` per animation frame and compute normalized bands:
    - [ ] `subBassEnergy` (bins `0..8`) → drives core radius expansion
    - [ ] `vocalMidEnergy` (bins `9..64`) → drives GLSL simplex turbulence along vertex normals
    - [ ] `highFreqEnergy` (bins `65..128`) → drives bloom intensity and orbital ring rotation speed
  - [ ] Implement `stopAudio()` to immediately stop active `AudioBufferSourceNode`s and clear queued chunks on barge-in

### 3.3 3D Audio-Reactive Particle Core (`hud-frontend/src/components/ParticleCore3D.tsx`)
- [ ] Implement `ParticleCore3D.tsx` using `@react-three/fiber`, `@react-three/drei`, and `@react-three/postprocessing`:
  - [ ] Generate 6,000-point Fibonacci sphere `BufferGeometry`
  - [ ] Implement custom GLSL vertex shader with uniforms `uTime`, `uAudioBass`, `uAudioMid`, `uPrimaryColor`, `uSecondaryColor` and `turbulence(vec3 p)` displacement along `normalize(position)`, scaling `gl_PointSize` by `(3.5 + uAudioMid * 6.0) * (1.0 / -mvPosition.z)`
  - [ ] Implement custom GLSL fragment shader rendering soft radial glowing circular particles
  - [ ] Implement smooth color & geometry transitions for all 6 states:
    - [ ] `IDLE`: Cyan/Teal (`#00f0ff`), slow laminar rotation + 2 concentric gyroscope rings
    - [ ] `LISTENING`: Electric Blue (`#0077ff`), inward centripetal particle attraction responding to mic energy
    - [ ] `THINKING`: Amber Gold (`#ffaa00`), rapid counter-rotating inner icosahedron wireframe + pulsing synaptic arcs
    - [ ] `EXECUTING_TOOL`: Emerald Green (`#00ff88`), structured hexagonal lattice shell locking around the core
    - [ ] `PRE_EXECUTION_CONFIRM`: Crimson/Amber alert pulse (`#ff3344`)
    - [ ] `SPEAKING`: Radiant Cyan-Gold gradient (`#00f0ff` → `#ffcc33`), vertex displacement driven by `vocalMidEnergy`
  - [ ] Configure `<EffectComposer><Bloom ... /></EffectComposer>` tuned for 60 FPS on RTX 4060

### 3.4 Live Captions, Visual Explanation Canvas, Safety Modal & HUD Page
- [ ] Implement `hud-frontend/src/components/LiveCaptions.tsx`:
  - [ ] Append `TTS_WORD_BOUNDARY` items (`{ word, offset_ms, duration_ms }`) to timeline queue synced against `audioContext.currentTime * 1000`
  - [ ] Render glassmorphic lower-third bar (`backdrop-blur-md bg-slate-950/75 border border-cyan-500/30`)
  - [ ] Style active word (`text-cyan-300 drop-shadow-[0_0_8px_rgba(0,240,255,0.85)]`), spoken words (`text-slate-100`), and upcoming words (`text-slate-400/70`)
  - [ ] Display latest user transcript snippet (supporting RTL Arabic + LTR English mixed rendering with `dir="auto"`)
- [ ] Implement `hud-frontend/src/components/VisualCanvas.tsx`:
  - [ ] Render right-hand slide-over holographic drawer (`w-[540px] h-[720px]`) on `VISUAL_CANVAS_UPDATE` with title, pin, and close controls
  - [ ] Implement `mode === "MERMAID"`: initialize `mermaid` with dark cyberpunk theme (`primaryColor: "#06283D"`, `primaryBorderColor: "#00F0FF"`, `lineColor: "#00F0FF"`, `primaryTextColor: "#E2F1FF"`), call `mermaid.render("hud-mermaid-svg", payload.mermaid_code)`, and handle syntax error fallback cleanly
  - [ ] Implement `mode === "RECHARTS"`: render `<ResponsiveContainer>` with `<AreaChart>`, `<BarChart>`, `<LineChart>`, or `<RadarChart>` driven by `payload.chart_data` (`x_key`, `series`, `data`)
  - [ ] Implement `mode === "SVG_ANIMATION"`: sanitize `payload.svg_markup` with `DOMPurify` (SVG profile) and apply CSS `stroke-dashoffset` keyframe animations
  - [ ] Implement `mode === "CODE_DIFF"`: render syntax-highlighted code/diff view with copy button
- [ ] Implement `hud-frontend/src/components/SafetyModal.tsx`:
  - [ ] Render `PRE_EXECUTION_CONFIRM` alert card displaying `request_id`, `tool_name`, formatted JSON `arguments`, and live countdown from `timeout_seconds`
  - [ ] Wire Approve / Reject buttons to `sendApproval(request_id, true | false)` and auto-dismiss if resolved remotely via Telegram
- [ ] Implement `hud-frontend/src/app/layout.tsx` & `hud-frontend/src/app/page.tsx`:
  - [ ] Enforce transparent body/canvas background (`bg-transparent`) for Tauri desktop overlay
  - [ ] Display compact HUD status strip (WebSocket connection dot, current `AssistantState` badge, RTX 4060 VRAM bar from `SYSTEM_METRICS`, active LLM backend pill, active MCP tool toast)
  - [ ] Add quiet-mode text prompt input bar + quick controls (Mic Mute toggle, Interrupt `Esc`, Push-to-Talk, Toggle Visual Canvas)

### 3.5 Tauri v2 Desktop Overlay Host (`hud-frontend/src-tauri/`)
- [ ] Complete Tauri v2 project scaffolding:
  - [ ] Create `hud-frontend/src-tauri/build.rs` (`tauri_build::build()`)
  - [ ] Create `hud-frontend/src-tauri/capabilities/default.json` with window, tray, and global-shortcut permissions
  - [ ] Add placeholder/final app icons under `hud-frontend/src-tauri/icons/`
  - [ ] Update `Cargo.toml` with `tauri` (tray-icon feature), `tauri-plugin-global-shortcut`, and `tauri-build`
  - [ ] Verify `tauri.conf.json`: `productName: "JARVIS-HUD"`, `identifier: "com.jarvis.assistant.hud"`, `beforeDevCommand: "npm run dev"`, `devUrl: "http://localhost:3000"`, `beforeBuildCommand: "npm run build"`, `frontendDist: "../out"`, `macOSPrivateApi: true`, window `1440x900`, `decorations: false`, `transparent: true`, `alwaysOnTop: true`, `skipTaskbar: false`, `resizable: true`, `center: true`
- [ ] Implement `hud-frontend/src-tauri/src/main.rs`:
  - [ ] Register global shortcut `Alt+Space` to show/focus HUD and emit listen trigger to frontend
  - [ ] Register optional global shortcut `Ctrl+Shift+M` to toggle mic mute
  - [ ] Implement click-through mode toggle (`window.set_ignore_cursor_events(true/false)`) via shortcut and tray menu
  - [ ] Build Windows system tray icon & menu (`Show/Hide HUD`, `Toggle Click-Through`, `Always On Top`, `Quit`)
- [ ] **Phase 3 Verification:**
  - [ ] Run `npm run tauri dev` inside `hud-frontend/`
  - [ ] Confirm transparent overlay, 60 FPS particle reactivity to `en-GB-RyanNeural`, and visual color shifts across `IDLE`, `LISTENING`, `THINKING`, `EXECUTING_TOOL`, `PRE_EXECUTION_CONFIRM`, and `SPEAKING`
  - [ ] Ask `"Jarvis, explain the architecture of our MCP pipeline with a flowchart"` and verify live Mermaid.js diagram + synchronized word-by-word British English captions

---

## Phase 4 — Google Antigravity IDE Bridge & Windows 11 Autostart

### 4.1 Google Antigravity IDE MCP Server (`antigravity_mcp.py`)
- [ ] Implement `FastMCP("antigravity-ide")` in `backend/mcp_client/custom_servers/antigravity_mcp.py`:
  - [ ] Load `ANTIGRAVITY_BIN_PATH`, `ANTIGRAVITY_LOG_DIR`, and `ALLOWED_PROJECTS_ROOT = Path(r"C:\Users\fadij\Desktop\Projects").resolve()`
  - [ ] Implement `@mcp.tool() antigravity_open_workspace(project_name_or_rel_path: str)` with strict allowlist prefix validation and `subprocess.Popen([ANTIGRAVITY_BIN, str(target)], shell=False)`
  - [ ] Implement `@mcp.tool() antigravity_read_recent_logs(max_lines: int = 80)` globbing `**/*.log` sorted by mtime descending and returning tail lines
  - [ ] Implement `@mcp.tool() antigravity_dispatch_task(workspace_rel_path: str, task_description: str)` writing `.jarvis_task.md` inside the validated workspace and opening/focusing Antigravity IDE
  - [ ] (If enabled) Implement `@mcp.tool() antigravity_run_command(...)` strictly listed in `HIGH_RISK_TOOLS`
  - [ ] Run `mcp.run(transport="stdio")`
- [ ] Link or align Antigravity IDE's MCP configuration (`%APPDATA%\Antigravity\User\mcp_settings.json` / `C:\Users\fadij\.gemini\antigravity\mcp_config.json`) with [`mcp_servers.json`](./mcp_servers.json) so IDE agent and voice assistant share identical tools
- [ ] **Phase 4.1 Verification:** Speak `"Jarvis, open my current project in Antigravity and check the latest build logs"` and confirm workspace launch + log summary

### 4.2 Production Packaging, Launcher & Windows 11 Autostart
- [ ] Build production Tauri desktop binary via `npm run tauri build` (`hud-frontend/src-tauri/target/release/jarvis-hud.exe`)
- [ ] Implement `scripts/start_jarvis.bat`:
  - [ ] Change to repo root (`cd /d "%~dp0.."`)
  - [ ] Export `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1` and launch `ollama serve` minimized
  - [ ] Launch WhatsApp Go bridge (`cd services\whatsapp-mcp\whatsapp-bridge && go run main.go`) minimized
  - [ ] Launch FastAPI orchestrator (`.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765`) minimized
  - [ ] Wait for backend health endpoint readiness before launching `hud-frontend\src-tauri\target\release\jarvis-hud.exe`
- [ ] Implement `scripts/register_autostart.ps1`:
  - [ ] Use Interactive Logon Scheduled Task (Session 1, NOT Session 0 NSSM) so WASAPI mic and RTX 4060 WebGL HUD have desktop access
  - [ ] Configure `New-ScheduledTaskAction` (`cmd.exe /c "...\scripts\start_jarvis.bat"`), `New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME`
  - [ ] Configure `New-ScheduledTaskSettingsSet` (`-AllowStartIfOnBatteries`, `-DontStopIfGoingOnBatteries`, `-ExecutionTimeLimit ([TimeSpan]::Zero)`, `-RestartCount 3`, `-RestartInterval (New-TimeSpan -Minutes 1)`)
  - [ ] Register `"JarvisPersonalAssistant"` with `-RunLevel Highest -Force`
- [ ] (Optional) Configure `docker-compose.yml` if n8n or Redis sidecars are enabled
- [ ] **Phase 4.2 Verification:** Run `powershell -ExecutionPolicy Bypass -File scripts/register_autostart.ps1` and verify automatic launch after Windows sign-out / sign-in

---

## Phase 5 — Testing, Observability, Security Hardening & CI/CD

### 5.1 Observability, Logging & Latency Instrumentation
- [ ] Configure rotating file logging (`logs/jarvis.log`) + structured console formatting controlled by `LOG_LEVEL`
- [ ] Instrument per-turn latency breakdown (Wake Word → VAD End → Whisper STT → LLM Routing/TTFT → MCP Tool Duration → First TTS Chunk)
- [ ] Add `GET /api/metrics` endpoint (and optional HUD diagnostics popover) reporting turn latencies, VRAM history, active LLM backend, and MCP server connection health

### 5.2 Automated Test Suite (`tests/`)
- [ ] Add `pytest` + `pytest-asyncio` backend unit & integration tests:
  - [ ] State machine transition matrix + WebSocket envelope validation tests
  - [ ] Config `.env` parsing & JSON allowlist validation tests
  - [ ] Safety gate approval, rejection, timeout (`asyncio.TimeoutError`), and idempotent dual-resolution tests
  - [ ] Hybrid router selection rules, JSON extraction/repair, and offline fallback tests (mocked Ollama & Gemini)
  - [ ] MCP client pool schema aggregation & safety gate interception tests (mocked stdio `ClientSession`)
  - [ ] FastAPI `/health`, `/api/status`, and `/ws/hud` integration tests
- [ ] Add frontend unit & component tests (`vitest` + `@testing-library/react`) in `hud-frontend/`:
  - [ ] `useJarvisSocket` envelope parsing & reconnect tests
  - [ ] `SafetyModal` countdown & approve/reject dispatch tests
  - [ ] `VisualCanvas` XSS-safe SVG sanitization tests (verifying `<script>` / `onload` stripping)

### 5.3 Security & Privacy Hardening
- [ ] Enforce localhost origin check / shared session token on `/ws/hud` so arbitrary browser tabs cannot trigger tools or approve `PRE_EXECUTION_CONFIRM`
- [ ] Audit `HIGH_RISK_TOOLS` list and verify every mutating email, WhatsApp, filesystem, and IDE command tool triggers `PRE_EXECUTION_CONFIRM`
- [ ] Audit path canonicalization and `.resolve()` prefix checks in `antigravity_mcp.py`, `workspace_mcp.py`, and `@modelcontextprotocol/server-filesystem`
- [ ] Audit `.gitignore`, `.env.example`, and `git log`/`git status` to guarantee zero API keys, OAuth tokens, or SQLite message stores are ever committed

### 5.4 CI/CD, Full Regression Verification & Final Release
- [ ] Create GitHub Actions CI workflow (`.github/workflows/ci.yml`) running Python tests/lint, Next.js `tsc --noEmit` + `npm run build`, and Rust `cargo check`
- [ ] Run end-to-end 4-phase regression suite:
  - [ ] Phase 1: Wake word + mixed Masri/English STT + British TTS + word boundaries
  - [ ] Phase 2: Filesystem + WhatsApp + Gmail/Calendar + Telegram voice note + dual-channel `PRE_EXECUTION_CONFIRM`
  - [ ] Phase 3: Tauri transparent 60 FPS 3D HUD + `MERMAID` / `RECHARTS` / `SVG_ANIMATION` visual canvas
  - [ ] Phase 4: Antigravity IDE bridge + `vram_guard.py` Ollama eviction under simulated GPU load + autostart task
- [ ] Run linters & static checks across all stacks (`python -m compileall`, `ruff`/`pytest`, `npx tsc --noEmit`, `npm run lint`, `cargo check` / `cargo clippy`)
- [ ] Update [`README.md`](./README.md) with complete installation, `.env` guide, global hotkeys, Telegram commands, architecture diagram, and troubleshooting steps, then push final release to GitHub
