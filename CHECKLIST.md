# J.A.R.V.I.S. Personal AI Assistant — Complete A–Z Implementation Checklist

Exhaustive task and subtask breakdown covering every specification, architecture optimization (Cloud LLM orchestration via Groq/OpenRouter, laptop personal-assistant controls, and Antigravity agent prompt-to-summary delegation), testing, observability, and security hardening on Windows 11.

Target Platform: **Windows 11** | **NVIDIA GeForce RTX 4060 Laptop GPU (8.0 GB VRAM)** | **User Profile:** `C:\Users\fadij`

> **Workflow Rule:** Whenever a task or subtask is completed, mark it `[x]` in this file, commit the change, and push to [`Fadij1/jarvis-assistant`](https://github.com/Fadij1/jarvis-assistant.git).

---

## Phase 0 — Architecture, Hardware Budget & Environment Setup

### 0.1 Repository & Monorepo Scaffolding
- [x] Create monorepo root directory (`c:\Users\fadij\Desktop\jarvis-assistant`) and subdirectories:
  - [x] `backend/` (`audio/`, `brain/`, `bridges/`, `credentials/`, `mcp_client/custom_servers/`)
  - [x] `services/whatsapp-mcp/` (`whatsapp-bridge/`, `whatsapp-mcp-server/`) — *WhatsApp deferred/disabled for now*
  - [x] `hud-frontend/` (`src/app/`, `src/hooks/`, `src/components/`, `src-tauri/src/`)
  - [x] `scripts/`
- [x] Create unimplemented architectural stubs for all planned files (`pyproject.toml`, `requirements.txt`, Python modules including `system_mcp.py`, Next.js/TSX files, Tauri Cargo/JSON/Rust stubs, PowerShell/Batch scripts)
- [x] Configure `.gitignore` to exclude `.env`, `*.env.local`, `backend/credentials/*.json`, `.venv/`, `__pycache__/`, `hud-frontend/node_modules/`, `hud-frontend/.next/`, `hud-frontend/out/`, `hud-frontend/src-tauri/target/`, `services/whatsapp-mcp/whatsapp-bridge/store/`, `*.db`/`*.sqlite*`, and `*.log`
- [x] Create `.env.example`, `.env`, `mcp_servers.json`, `docker-compose.yml`, and `README.md`
- [x] Initialize Git repository on `main`, link remote `origin` to `https://github.com/Fadij1/jarvis-assistant.git`, and push initial scaffold (`bf466b9`)
- [x] Create and push A–Z [`CHECKLIST.md`](./CHECKLIST.md) (`a91223a`, `a23950c`, `0845a4f`)

### 0.2 Hardware Budget & System Prerequisites (Windows 11)
- [x] Verify NVIDIA GPU driver and CUDA 12 compatibility via `nvidia-smi` (baseline check on 8.0 GB RTX 4060 Laptop GPU)
- [x] Fix Windows `CUDA_VISIBLE_DEVICES` (unset/set to `0` so RTX 4060 GPU `0` is visible to `ctranslate2` / `faster-whisper`)
- [x] Validate optimized hardware VRAM partitioning budget (Ollama skipped — cloud LLM saves ~5.15 GB VRAM):
  - [x] CPU Thread Pool (`0.0 GB VRAM`): `openWakeWord` ONNX CPU (`hey_jarvis_v0.1.onnx`), `Silero VAD` ONNX CPU (`silero_vad.onnx`), `edge-tts` (`en-GB-RyanNeural`, `WordBoundary`), `Kokoro-82M` fallback (`kokoro-v1.0.onnx` + `voices-v1.0.bin`, `bm_george`) — measured `+0 MiB` GPU VRAM delta
  - [x] GPU CUDA Partition (`1626 MiB` total used, leaving **`6561 MiB` / `6.41 GB` VRAM free** on 8 GB RTX 4060): `faster-whisper` (`deepdml/faster-whisper-large-v3-turbo-ct2`, `int8_float16`) loaded & warmed cleanly
- [x] Check Python version (`3.13.7`) & prepare isolated `.venv` with compatible packages:
  - [x] Verify `audioop-lts`, `ctranslate2>=4.6.0` (`cp313` wheel), `sounddevice`, and `openwakeword==0.6.0` compatibility on Python `3.13.7`
  - [x] Update `backend/requirements.txt` for Cloud LLM orchestration (`openai>=1.55.0` replacing `ollama`, `mcp>=1.1.2,<2` for `FastMCP`) and install into `.venv`
  - [x] Install CUDA 12 Windows DLL packages inside `.venv`: `nvidia-cublas-cu12` (`cublas64_12.dll`) and `nvidia-cudnn-cu12==9.*` (`cudnn_ops64_9.dll`)
  - [x] Verify clean import of every required Python module & API symbol inside `.venv\Scripts\python.exe`
- [x] Verify Node.js LTS (`node`, `npm`, `npx`) & pre-cache `@modelcontextprotocol/server-filesystem`
- [ ] *(Deferred)* Install Go 1.22+ (`GoLang.Go`) + CGO for WhatsApp bridge (`services/whatsapp-mcp/`) — *skipped for now*
- [x] Install `ffmpeg` on system `PATH` and verify `ffmpeg -version` (for Telegram `.ogg` voice notes)
- [x] Install Rust toolchain (`rustup`, `rustc`, `cargo`) and verify MSVC Build Tools + WebView2 Runtime for Tauri v2
- [x] Verify Google Antigravity IDE CLI path (`D:/Antigravity/bin/antigravity.cmd`) and logs directory (`C:/Users/fadij/AppData/Roaming/Antigravity/logs`)
- [x] Provision allowlisted workspace folders on disk:
  - [x] `C:/Users/fadij/Desktop/JarvisWorkspace`
  - [x] `C:/Users/fadij/Desktop/Projects`
  - [x] `C:/Users/fadij/Documents/JarvisNotes`
- [x] Configure `.env` with active Phase 0/1 environment variables (keeping `.env` untracked; Telegram & Google Workspace postponed to Phase 2):
  - [x] Server: `JARVIS_HOST=127.0.0.1`, `JARVIS_PORT=8765`, `LOG_LEVEL=INFO`
  - [x] Audio/Wake/VAD: `MIC_SAMPLE_RATE=16000`, `MIC_CHANNELS=1`, `MIC_CHUNK_SAMPLES=1280`, `WAKE_WORD_MODEL=hey_jarvis_v0.1`, `WAKE_WORD_THRESHOLD=0.55`, `VAD_SPEECH_THRESHOLD=0.50`, `VAD_SILENCE_DURATION_MS=850`, `MAX_UTTERANCE_SECONDS=25`
  - [x] Whisper STT: `WHISPER_MODEL_SIZE=deepdml/faster-whisper-large-v3-turbo-ct2`, `WHISPER_DEVICE=cuda`, `WHISPER_COMPUTE_TYPE=int8_float16`, `WHISPER_BEAM_SIZE=3`
  - [x] TTS: `TTS_PRIMARY_PROVIDER=edge-tts`, `TTS_EDGE_VOICE=en-GB-RyanNeural`, `TTS_EDGE_RATE=+4%`, `TTS_EDGE_PITCH=-2Hz`, `TTS_FALLBACK_PROVIDER=kokoro`, `KOKORO_VOICE=bm_george`, `KOKORO_MODEL_PATH`, `KOKORO_VOICES_PATH`
  - [x] Cloud LLM Brain: `LLM_PRIMARY_PROVIDER=groq`, `LLM_FALLBACK_PROVIDER=openrouter`, `GROQ_API_KEY` (verified), `GROQ_MODEL=qwen/qwen3.8-27b`, `GROQ_BASE_URL`, `OPENROUTER_API_KEY` (verified), `OPENROUTER_MODEL=google/gemini-2.5-flash`, `OPENROUTER_BASE_URL`, `GEMINI_API_KEY` (ignored/optional), `VRAM_MIN_FREE_MB=950`
  - [x] Safety/Allowlists: `ALLOWLISTED_FOLDERS`, `HIGH_RISK_TOOLS` (including `system_lock_screen`, `system_run_command`), `CONFIRMATION_TIMEOUT_SECONDS=120`
  - [x] Antigravity IDE paths (`ANTIGRAVITY_BIN_PATH=D:/Antigravity/bin/antigravity.cmd`, `ANTIGRAVITY_LOG_DIR`); *(Postponed to Phase 2)* `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_ID`, `GOOGLE_CREDENTIALS_PATH`, `GOOGLE_TOKEN_PATH`
- [x] Implement `scripts/setup_windows.ps1` automating CUDA checks, `.venv` creation, pip installs, runtime verification, and folder provisioning
- [x] Create `scripts/doctor.py` preflight diagnostic script checking Python packages/APIs, CUDA DLLs, GPU/VRAM, Node/FFmpeg/Rust/MSVC/WebView2, Cloud LLM keys, Antigravity CLI, audio devices, and `.env`

---

## Phase 1 — Voice, Language & Wake-Word Pipeline + FastAPI Orchestrator

### 1.1 Configuration (`backend/config.py`) & State Machine (`backend/state_machine.py`)
- [x] Implement `Settings(BaseSettings)` in `backend/config.py`:
  - [x] Configure `model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")`
  - [x] Define typed fields and defaults for all `.env` keys (`list[Path]`/`list[str]` `NoDecode` parsing for `ALLOWLISTED_FOLDERS` and `HIGH_RISK_TOOLS`, `int | None` for `TELEGRAM_ALLOWED_CHAT_ID`, `Path` resolution, `repr=False` + `safe_summary()` secret masking)
  - [x] Add startup path validation (`validate_startup_paths()`) & singleton `get_settings()` accessor
- [x] Implement `backend/state_machine.py`:
  - [x] Define `AssistantState(str, Enum)` with all 6 states: `IDLE`, `LISTENING`, `THINKING`, `EXECUTING_TOOL`, `PRE_EXECUTION_CONFIRM`, `SPEAKING`
  - [x] Define valid transition table (`IDLE <-> LISTENING -> THINKING -> EXECUTING_TOOL / PRE_EXECUTION_CONFIRM -> SPEAKING -> IDLE`, `IDLE -> THINKING` for text/Telegram, plus barge-in `SPEAKING -> LISTENING`)
  - [x] Implement standardized WebSocket JSON envelope builder (`StateEventEnvelope`): `{"event": <EventType>, "state": <AssistantState>, "timestamp": <float>, "payload": <dict>}`
  - [x] Define event type constants/enum: `STATE_CHANGE`, `TRANSCRIPT_PARTIAL`, `TRANSCRIPT_FINAL`, `TTS_AUDIO_CHUNK`, `TTS_WORD_BOUNDARY`, `TTS_STREAM_END`, `VISUAL_CANVAS_UPDATE`, `CONFIRMATION_REQUIRED`, `TOOL_STATUS`, `SYSTEM_METRICS`, `ANTIGRAVITY_REPORT`
  - [x] Implement async subscriber registry + `transition_to(new_state, payload)` and `emit_event(event, payload)` guarded by `asyncio.Lock` + `reset_to_idle()`

### 1.2 Microphone Capture (`backend/audio/mic_stream.py`) & Wake-Word / VAD (`backend/audio/wake_word.py`)
- [x] Implement `backend/audio/mic_stream.py`:
  - [x] Configure `sounddevice.InputStream` at `samplerate=16000`, `channels=1`, `dtype="int16"`, `blocksize=1280` (80 ms chunks) with `44.1 / 48 kHz -> 16 kHz` `resample_poly` fallback
  - [x] Implement bounded ring buffer (`collections.deque`) and non-blocking callback pushing chunks safely to processing loop
  - [x] Listen on any available working input device (default system input first, falling back across all available input endpoints) + `recover_if_needed()` for Windows audio endpoint/Bluetooth changes
  - [x] Implement software mic-mute flag (`set_muted` / `toggle_mute`, drops input frames without closing stream)
  - [x] Compute per-chunk RMS energy (`0.0–1.0`) for HUD `LISTENING` state reactivity
- [x] Implement `WakeWordAndVADEngine` in `backend/audio/wake_word.py`:
  - [x] Download/cache `hey_jarvis_v0.1` openWakeWord ONNX model via `openwakeword.utils.download_models(...)` when missing
  - [x] Initialize `WakeWordModel(wakeword_models=[settings.WAKE_WORD_MODEL], inference_framework="onnx")` strictly on CPU
  - [x] Load `Silero VAD` ONNX model (`openwakeword.vad.VAD` on `CPUExecutionProvider`) maintaining recurrent hidden state `(h, c)` across frames
  - [x] Implement 1.0 s pre-roll buffer: `collections.deque(maxlen=12)` (`12 * 1280 = 15,360` samples)
  - [x] Implement `process_pcm16_chunk(pcm_int16: np.ndarray, vad_prob: float | None = None)` with wake gating (`score >= threshold` and `vad_prob >= 0.35`), silence hangover (`850 ms`), and max duration cap (`25 s`)
  - [x] Implement `trigger_manual_listen()`, `cancel_utterance()`, and `SPEAKING`-state elevated barge-in threshold + `400 ms` echo cooldown

### 1.3 Bilingual Code-Switched STT (`backend/audio/stt_whisper.py`)
- [x] Implement Windows CUDA DLL discovery at module load (`nvidia/cublas/bin`, `nvidia/cudnn/bin` via `os.add_dll_directory` and `PATH`) + single-GPU `CUDA_VISIBLE_DEVICES` guard
- [x] Implement `BilingualWhisperSTT` in `backend/audio/stt_whisper.py`:
  - [x] Configure `BILINGUAL_INITIAL_PROMPT` conditioning Egyptian Arabic + English technical terms
  - [x] Instantiate `WhisperModel(settings.WHISPER_MODEL_SIZE, device="cuda", compute_type="int8_float16", cpu_threads=4, num_workers=1)`
  - [x] Implement `transcribe_pcm16(pcm_int16: np.ndarray) -> dict` normalizing `int16` `/ 32768.0`, running `language=None`, `multilingual=True`, `vad_filter=True`, silence-artifact filtering, and Arabic Unicode detection (`\u0600`–`\u06FF`)
  - [x] Add `transcribe_audio_bytes()` helper for Telegram `.ogg` → 16 kHz PCM conversion via `ffmpeg`
  - [x] Run standalone live mic benchmark speaking `"يا جارفيس افتح الفولدر بتاع البروجكت"` (`scripts/test_stt_live.py`) and confirm `contains_arabic: True` + VRAM via `pynvml`/`nvidia-smi` (`+1107 MiB` delta, `1563 MiB` total)

### 1.4 British English Streaming TTS (`backend/audio/tts_engine.py`)
- [x] Implement `JarvisTTSEngine` in `backend/audio/tts_engine.py`:
  - [x] Primary provider (`edge-tts` `en-GB-RyanNeural`, `rate`, `pitch`) explicitly passing `boundary="WordBoundary"` (required in `edge-tts 7.x`)
  - [x] Emit base64 `TTS_AUDIO_CHUNK` (`mp3`), `TTS_WORD_BOUNDARY` (`offset_ms`, `duration_ms` converted from 100-ns ticks), and `TTS_STREAM_END`
  - [x] Offline fallback provider (`kokoro-onnx` `bm_george`) when `edge-tts` raises network/timeout errors + optional `play_locally` (`sounddevice` + `ffmpeg`) fallback before HUD connects
  - [x] Support `cancel()` for immediate barge-in abort mid-sentence
  - [x] Implement `synthesize_ogg_bytes(text: str) -> bytes` via `ffmpeg` (`libopus`) for Telegram `send_voice` replies
  - [x] Add optional subtle UI chimes (`generate_chime_mp3`: wake, confirm, complete, error)

### 1.5 Cloud LLM Orchestrator Brain, Prompts, Memory, Telemetry & Safety Gate
- [x] Implement `backend/brain/prompts.py`:
  - [x] Write pure-English `JARVIS_SYSTEM_PROMPT` enforcing personal-assistant persona, English-only message input, concise British English speech (`"Sir"`, `<3` sentences unless deep detail requested), Antigravity coding delegation rule, and zero markdown tables/code blocks in `spoken_response`
  - [x] Define Pydantic schemas (`ChartSeries`, `ChartData`, `HudCanvasPayload`, `JarvisTurnOutput`) + `<think>` stripper & JSON extraction/repair helper (`parse_jarvis_output`)
- [x] Implement `backend/brain/vram_guard.py`:
  - [x] Initialize `pynvml` for GPU index 0 and implement `get_vram_status_mb()` (`total_mb`, `used_mb`, `free_mb`, GPU utilization/temp, CPU/RAM via `psutil`)
  - [x] Run async monitor loop every `3` seconds broadcasting `SYSTEM_METRICS` over WebSocket (telemetry-only, since no local Ollama model runs on GPU)
- [x] Implement `backend/brain/safety_gate.py`:
  - [x] Implement `PreExecutionSafetyGate(high_risk_tools, timeout_sec=120)` checking `HIGH_RISK_TOOLS` (`send_email`, `reply_email`, `delete_file`, `move_file`, `write_file`, `antigravity_run_command`, `system_lock_screen`, `system_run_command`, plus WhatsApp send tools if enabled)
  - [x] Implement `request_approval()` (`asyncio.Future`, `CONFIRMATION_REQUIRED` to HUD + Telegram, `CONFIRMATION_TIMEOUT_SECONDS`) and idempotent `resolve(request_id, approved)`
- [x] Implement shared conversation memory & persistent SQLite long-term memory (`backend/brain/memory.py`):
  - [x] Maintain unified English-only sliding-window conversation history across Desktop HUD & Telegram channels
  - [x] Persistent SQLite database (`PersistentMemoryStore` in `backend/data/jarvis_memory.db` via `MEMORY_DB_PATH`) saving `user_facts` across sessions (injected into `build_system_prompt()` and updated via zero-latency `memory_updates` / `forget_keys`) + `"reset conversation"` command (clears sliding window while keeping durable facts)
- [x] Implement `HybridBrainRouter` in `backend/brain/router.py`:
  - [x] Initialize `openai.AsyncOpenAI` clients for **Groq** (`GROQ_BASE_URL`, `GROQ_API_KEY`, `GROQ_MODEL`) and **OpenRouter** (`OPENROUTER_BASE_URL`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`)
  - [x] Enforce `ensure_english_input()` translating any Arabic input into English before reaching JARVIS's prompt or memory
  - [x] Implement `select_backend(stt_meta, user_text)`:
    - [x] Primary (`GROQ`): ultra-fast tool-calling & daily laptop orchestration (`qwen/qwen3.8-27b`)
    - [x] Complex (>8 words Arabic) / architecture / diagram fallback (`OPENROUTER` `google/gemini-2.5-flash`) + automatic cross-provider error fallback
  - [x] Implement OpenAI-compatible multi-turn tool-calling loop (`tools=[...]`, `tool_choice="auto"`, max-hop guard) dispatching via `mcp_manager.call_tool(...)`
  - [x] Parse final JSON response into `spoken_response` + `hud_canvas` and broadcast `VISUAL_CANVAS_UPDATE` when `mode != "NONE"`

### 1.6 FastAPI Orchestrator, Antigravity Callback & WebSocket Hub (`backend/main.py`)
- [x] Implement `backend/main.py`:
  - [x] Configure FastAPI `lifespan` manager initializing `Settings`, `JarvisStateMachine`, `PreExecutionSafetyGate`, `MCPClientPool`, `VRAMGuard`, `BilingualWhisperSTT`, `JarvisTTSEngine`, `HybridBrainRouter`, `WakeWordAndVADEngine`, `MicStream`, and `TelegramBridge`
  - [x] Implement REST endpoints: `GET /health`, `GET /api/status`, `POST /api/mute`
  - [x] Implement `POST /api/antigravity/report` callback endpoint (broadcasts `ANTIGRAVITY_REPORT`, logs to memory, and speaks summary aloud when `IDLE`)
  - [x] Implement `WebSocket /ws/hud` hub with origin validation, outbound broadcasts, and inbound HUD actions (`TRIGGER_LISTEN`, `TEXT_PROMPT`, `CONFIRM_RESPONSE`, `INTERRUPT_SPEECH`, `TOGGLE_MUTE`, `RESET_MEMORY`)
  - [x] **Phase 1 Verification:** Launch `uvicorn backend.main:app --port 8765`, say `"Jarvis"`, and verify `faster-whisper` STT → Groq/OpenRouter tool orchestration → neural TTS spoken reply + local persistent SQLite memory (`backend/data/jarvis_memory.db`)

---

## Phase 2 — Laptop Personal Assistant Tools, MCP Ecosystem & Telegram Bridge

### 2.1 MCP Client Pool Manager (`backend/mcp_client/manager.py` & `mcp_servers.json`)
- [x] Verify [`mcp_servers.json`](./mcp_servers.json) configures active servers (`desktop-filesystem`, `laptop-system`, `google-workspace`, `antigravity-ide`) and keeps `whatsapp` marked `"disabled": true`
- [x] Implement `MCPClientPool` in `backend/mcp_client/manager.py`:
  - [x] Load `mcp_servers.json`, skip entries with `"disabled": true`, and connect enabled servers via `AsyncExitStack` + `stdio_client` + `ClientSession`
  - [x] Isolate per-server startup errors so one misconfigured server does not crash startup
  - [x] Build unified **OpenAI tool schemas** (`{"type": "function", "function": {"name", "description", "parameters"}}`) for Groq/OpenRouter and Gemini declarations
  - [x] Intercept `call_tool()` through `PreExecutionSafetyGate`, emit `TOOL_STATUS`, enforce execution timeouts, and recover crashed stdio child processes

### 2.2 Desktop Filesystem MCP (`@modelcontextprotocol/server-filesystem`)
- [x] Verify `@modelcontextprotocol/server-filesystem` connects over stdio with only the 3 allowlisted roots (`JarvisWorkspace`, `Projects`, `JarvisNotes`)
- [x] Verify exposure of all 10 filesystem tools (`read_file`, `read_multiple_files`, `write_file`, `edit_file`, `create_directory`, `list_directory`, `move_file`, `search_files`, `get_file_info`, `list_allowed_directories`)
- [x] Test symlink / `../` path traversal rejection and `PRE_EXECUTION_CONFIRM` gating on `move_file` (with `write_file` allowed directly inside the 3 allowlisted roots for notes/documents while gated outside)

### 2.3 Laptop Personal Assistant MCP (`backend/mcp_client/custom_servers/system_mcp.py`)
- [x] Implement `FastMCP("laptop-system")` in `backend/mcp_client/custom_servers/system_mcp.py`:
  - [x] `system_open_app` / `system_open_url` (launch allowlisted apps, URLs, browser tabs)
  - [x] `system_media_control` & `system_volume_control` (play/pause, next/prev, volume, mute)
  - [x] `system_clipboard_get` / `system_clipboard_set`
  - [x] `system_get_stats` (battery, CPU, RAM, disk, top processes via `psutil`)
  - [x] `system_get_active_window` & `system_take_screenshot` (window awareness & visual context)
  - [x] `system_notify` (Windows toast notification) & `system_web_search`
  - [x] `system_lock_screen` / `system_run_command` (strictly gated in `HIGH_RISK_TOOLS`)
  - [x] Run `mcp.run(transport="stdio")` and verify live laptop control via stdio MCP pool

### 2.4 Google Workspace MCP Server (`backend/mcp_client/custom_servers/workspace_mcp.py`)
- [ ] Create Google Cloud OAuth 2.0 Desktop credentials (`backend/credentials/google_oauth_client.json`)
- [ ] Implement `FastMCP("google-workspace")`:
  - [ ] OAuth 2.0 `InstalledAppFlow` bootstrap & auto-refresh (`gmail.readonly`, `gmail.compose`, `calendar.events`) → `backend/credentials/google_token.json`
  - [ ] `@mcp.tool() summarize_unread_emails`, `create_gmail_draft`, `send_email` (gated), `reply_email` (gated), `list_upcoming_calendar_events`
- [ ] Run `workspace_mcp.py` interactively once to generate `google_token.json` and test Gmail/Calendar tools

### 2.5 Telegram Two-Way Bridge (`backend/bridges/telegram_bot.py`)
- [ ] Create bot via `@BotFather` and populate `TELEGRAM_BOT_TOKEN` & `TELEGRAM_ALLOWED_CHAT_ID` in `.env`
- [ ] Implement `backend/bridges/telegram_bot.py` (`python-telegram-bot` v21+):
  - [ ] Strict `update.effective_chat.id == settings.TELEGRAM_ALLOWED_CHAT_ID` security filter
  - [ ] Slash commands (`/start`, `/status`, `/vram`, `/mute`, `/unmute`, `/reset`)
  - [ ] Text & voice note (`.ogg` → `ffmpeg` 16 kHz PCM → `BilingualWhisperSTT` → `HybridBrainRouter` → text + `en-GB-RyanNeural` `.ogg` `bot.send_voice`)
  - [ ] `InlineKeyboardMarkup` (`confirm:{req_id}:yes` / `confirm:{req_id}:no`) resolving `PreExecutionSafetyGate`
- [ ] **Phase 2 Verification:** Egyptian Arabic Telegram voice note + laptop tool action + dual-channel `PRE_EXECUTION_CONFIRM`

### 2.6 *(Optional / Deferred)* WhatsApp Bridge (`services/whatsapp-mcp/`)
- [ ] *(Deferred)* Install Go 1.22+ (`GoLang.Go`), clone `lharries/whatsapp-mcp`, build Go `whatsmeow` bridge, scan QR code, and enable `"whatsapp"` in `mcp_servers.json`

---

## Phase 3 — Ultra-Futuristic 3D HUD & Visual Explanation Engine

### 3.1 Next.js 15 & Tailwind Setup (`hud-frontend/`)
- [x] Run `npm install` inside `hud-frontend/` and install `dompurify` + `@types/dompurify`
- [x] Add `postcss.config.mjs`, `src/app/globals.css`, and ESLint config (`eslint` / `eslint-config-next`)
- [x] Configure `next.config.mjs` (`output: "export"`, `images: { unoptimized: true }`) and `tailwind.config.ts`
- [x] Verify `npx tsc --noEmit` and `npm run build` emit clean static export in `hud-frontend/out/`

### 3.2 WebSocket & Web Audio FFT Hooks (`hud-frontend/src/hooks/`)
- [x] Implement `useJarvisSocket.ts` (`ws://127.0.0.1:8765/ws/hud`, auto-reconnect, state for all envelopes including `ANTIGRAVITY_REPORT`, outbound action senders)
- [x] Implement `useAudioAnalyzer.ts` (`AudioContext`, `AnalyserNode` `fftSize=512`, `smoothingTimeConstant=0.82`, `subBassEnergy` bins `0..8`, `vocalMidEnergy` bins `9..64`, `highFreqEnergy` bins `65..128`, gapless MP3 queue, `stopAudio()`)

### 3.3 3D Audio-Reactive Particle Core (`hud-frontend/src/components/ParticleCore3D.tsx`)
- [x] Implement 6,000-point Fibonacci sphere `BufferGeometry` + custom GLSL vertex (`uTime`, `uAudioBass`, `uAudioMid`, `uPrimaryColor`, `turbulence`, `gl_PointSize`) & glowing circular fragment shaders
- [x] Implement all 6 state palettes & secondary geometries (`IDLE` `#00f0ff`, `LISTENING` `#0077ff`, `THINKING` `#ffaa00`, `EXECUTING_TOOL` `#00ff88`, `PRE_EXECUTION_CONFIRM` `#ff3344`, `SPEAKING` `#00f0ff`→`#ffcc33`) + Bloom postprocessing targeting 60 FPS

### 3.4 Live Captions, Visual Canvas, Safety Modal & HUD Page
- [x] Implement `LiveCaptions.tsx` (synchronized `TTS_WORD_BOUNDARY` timeline, glassmorphic lower-third bar, cyan active-word glow, RTL/LTR `dir="auto"` user transcript)
- [x] Implement `VisualCanvas.tsx` (`w-[540px] h-[720px]` drawer, cyberpunk `MERMAID`, `RECHARTS`, `DOMPurify`-sanitized `SVG_ANIMATION`, `CODE_DIFF`)
- [x] Implement `SafetyModal.tsx` (`CONFIRMATION_REQUIRED` card, JSON arguments, countdown timer, Approve/Reject buttons, auto-dismiss on Telegram resolution)
- [x] Implement `layout.tsx` & `page.tsx` (`bg-transparent`, telemetry status bar, quiet-mode text prompt drawer, Mic Mute / Interrupt `Esc` / Push-to-Talk / Toggle Canvas controls)

### 3.5 Tauri v2 Desktop Overlay Host (`hud-frontend/src-tauri/`)
- [x] Add `build.rs`, `capabilities/default.json`, app icons, and Tauri v2 plugins (`tauri-plugin-global-shortcut`, tray icon) in `Cargo.toml`
- [x] Implement `src-tauri/src/main.rs` (`Alt+Space` global hotkey, `Ctrl+Shift+M` mute hotkey, `set_ignore_cursor_events` click-through toggle, Windows system tray menu)
- [ ] **Phase 3 Verification:** Launch HUD (`npm run dev` on `http://localhost:3000` or `npm run tauri dev`) → verify 60 FPS particle reactivity, all 6 state transitions, and live Mermaid diagram + synchronized captions

---

## Phase 4 — Google Antigravity IDE Delegation Loop & Windows 11 Autostart

### 4.1 Google Antigravity IDE Bridge & Summary Loop (`antigravity_mcp.py`)
- [x] Install Antigravity CLI (`agy.exe` `1.5.12` at `C:\Users\fadij\AppData\Local\agy\bin\agy.exe`) and implement `FastMCP("antigravity-ide")` in `backend/mcp_client/custom_servers/antigravity_mcp.py`:
  - [x] Load `ANTIGRAVITY_BIN_PATH`, `ANTIGRAVITY_CLI_PATH`, `ANTIGRAVITY_LOG_DIR`, `ANTIGRAVITY_STATE_DB_PATH`, `ANTIGRAVITY_PROJECT_ROOTS`, and `ANTIGRAVITY_NEW_PROJECT_ROOT` (`C:/Users/fadij/Desktop/Projects`)
  - [x] `@mcp.tool() antigravity_list_models()` discovering live **Gemini-only** models (`Gemini 4 Argon`, `Gemini 4 Hydrogen`, `Gemini 4 Neon`, `Gemini 3.8 Flash`, excluding Claude/GPT) and flagging any newly introduced Gemini models (`new_models_detected`)
  - [x] `@mcp.tool() antigravity_list_projects()` & `@mcp.tool() antigravity_create_project()` & `@mcp.tool() antigravity_open_workspace()` with strict canonical path allowlisting
  - [x] `@mcp.tool() antigravity_dispatch_task(workspace_path, prompt, model, effort)`:
    - [x] Strictly enforces explicit Gemini `model` + `effort` (`low` / `medium` / `high`) via `NEEDS_SELECTION` gate
    - [x] Executes `agy.exe --model <id> --effort <effort> --mode auto --output-format json -p "<prompt>"` in background, writes `.jarvis_summary.json`, and posts to `POST /api/antigravity/report`
    - [x] Tracks dispatched task ID, timestamp, model, effort, and workspace state (`DISPATCHED` → `COMPLETED`)
  - [x] `@mcp.tool() antigravity_get_task_summary()`, `antigravity_read_recent_logs()`, and gated `antigravity_run_command()`
  - [x] Talkative assistant progress narration (`_narrate_progress`), LLM conclusion summarization (`summarize_antigravity_report`), interruption-safe pending summary queue (`_pending_antigravity_reports`), and HUD `DISPATCHED`/`COMPLETED` banner
- [ ] **Phase 4.1 Verification:** Live voice test — speak `"Jarvis, list my projects in Antigravity"`, pick/create a project + Gemini model & effort, and hear J.A.R.V.I.S. narrate opening Antigravity, sending the prompt, and reading the final summary aloud

### 4.2 Production Packaging, Launcher & Windows 11 Autostart
- [ ] Build production Tauri HUD executable (`npm run tauri build` → `hud-frontend/src-tauri/target/release/jarvis-hud.exe`)
- [ ] Implement `scripts/start_jarvis.bat` (launch FastAPI `.venv` uvicorn daemon, wait for `/health` readiness, launch `jarvis-hud.exe` — no Ollama or WhatsApp Go bridge required)
- [ ] Implement `scripts/register_autostart.ps1` (Interactive Logon Scheduled Task `"JarvisPersonalAssistant"`, Session 1 audio/GPU access, `RunLevel Highest`)
- [ ] **Phase 4.2 Verification:** Register Scheduled Task and verify automatic logon startup

---

## Phase 5 — Testing, Observability, Security Hardening & CI/CD

### 5.1 Observability, Logging & Latency Instrumentation
- [ ] Configure structured rotating file logging (`logs/jarvis.log`) controlled by `LOG_LEVEL`
- [ ] Instrument per-turn stage latency (Wake Word → VAD End → Whisper STT → Groq/OpenRouter TTFT → MCP Tool → First TTS Chunk)
- [ ] Add `GET /api/metrics` endpoint reporting turn latencies, VRAM telemetry, active cloud model, and MCP server health

### 5.2 Automated Test Suite (`tests/`)
- [ ] Add `pytest` + `pytest-asyncio` backend tests (state machine, config, safety gate, cloud router/tool loop + fallback, MCP pool, FastAPI `/health`, `/api/antigravity/report`, `/ws/hud`)
- [ ] Add `vitest` + `@testing-library/react` frontend tests (`useJarvisSocket`, `SafetyModal`, `VisualCanvas` `DOMPurify` XSS sanitization)

### 5.3 Security & Privacy Hardening
- [ ] Validate localhost origin / session token on `/ws/hud` and `/api/antigravity/report`
- [ ] Audit `HIGH_RISK_TOOLS` and path canonicalization across `system_mcp.py`, `antigravity_mcp.py`, `workspace_mcp.py`, and `@modelcontextprotocol/server-filesystem`
- [ ] Audit `.gitignore`, `.env.example`, and `git status` to guarantee zero API keys or OAuth tokens are ever committed

### 5.4 CI/CD, Full Regression Verification & Final Release
- [ ] Create `.github/workflows/ci.yml` running Python tests/compile checks, frontend `tsc --noEmit` + `npm run build`, and Rust `cargo check`
- [ ] Run full end-to-end 4-phase regression & multi-stack lint/type checks (`compileall`, `pytest`, `tsc`, `eslint`, `cargo check`/`clippy`)
- [ ] Update [`README.md`](./README.md) with complete Cloud LLM (Groq/OpenRouter), Antigravity summary loop, laptop tools, hotkeys, and troubleshooting docs, then push final release to GitHub
