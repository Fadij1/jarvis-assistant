# J.A.R.V.I.S. Personal AI Assistant — End-to-End Implementation Checklist (A–Z)

Master task checklist derived from [`jarvis_implementation_plan.txt`](./jarvis_implementation_plan.txt) (plus production hardening, memory, testing, observability, and security) for building **J.A.R.V.I.S.** on Windows 11 (NVIDIA RTX 4060 Laptop GPU, 8 GB VRAM).

> **Workflow Rule:** Whenever a task or subtask is completed, mark it `[x]` in this file, commit the update, and push to [`Fadij1/jarvis-assistant`](https://github.com/Fadij1/jarvis-assistant.git).

---

## Phase 0 — Architecture, Environment & Tooling Prerequisites

### 0.1 Repository & Project Scaffolding
- [x] Create monorepo directory layout (`backend/`, `hud-frontend/`, `services/whatsapp-mcp/`, `scripts/`)
- [x] Create unimplemented architectural stubs for all Python, TypeScript/React, Rust/Tauri, and script files
- [x] Configure `.gitignore` to exclude `.env`, `backend/credentials/*.json`, `.venv/`, `node_modules/`, `target/`, and SQLite stores
- [x] Create `.env.example`, `.env`, `mcp_servers.json`, `docker-compose.yml`, and `README.md`
- [x] Initialize Git repository on `main`, link remote `origin` to `https://github.com/Fadij1/jarvis-assistant.git`, and push initial scaffold (`bf466b9`)

### 0.2 System Prerequisites & Local Runtimes (Windows 11)
- [ ] Verify NVIDIA GPU driver and CUDA 12 compatibility (`nvidia-smi` baseline check on RTX 4060 8 GB)
- [ ] Install `uv` (or Python 3.11) and create isolated `.venv` at repo root (`uv venv .venv --python 3.11`)
- [ ] Install Python backend dependencies inside `.venv`:
  - [ ] Install `backend/requirements.txt` (`uv pip install -r backend/requirements.txt`)
  - [ ] Install CUDA runtime DLL wheels (`nvidia-cublas-cu12` and `nvidia-cudnn-cu12==9.*`)
  - [ ] Verify `openwakeword`, `onnxruntime`, `faster-whisper`, `ctranslate2`, `edge-tts`, `kokoro-onnx`, `mcp`, `ollama`, `google-genai`, `pynvml`, and `python-telegram-bot` import cleanly inside `.venv`
- [ ] Install Node.js LTS & npm and verify `npx` works for MCP filesystem server and Next.js
- [ ] Install Go 1.22+ (`GoLang.Go`) and MSYS2/MinGW-w64 (`mingw-w64-x86_64-gcc`) with CGO enabled for `go-sqlite3`
- [ ] Install `ffmpeg` on system `PATH` (required for Telegram `.ogg` voice notes and WhatsApp `.ogg` Opus audio messages)
- [ ] Install Rust toolchain (`rustup`, `rustc`, `cargo`) and Tauri v2 Windows prerequisites (WebView2, MSVC Build Tools)
- [ ] Install Ollama and configure environment variables (`OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`)
  - [ ] Pull primary local model: `ollama pull qwen2.5-coder:7b-instruct-q4_K_M`
  - [ ] Pull secondary local model: `ollama pull hermes3:8b-llama3.1-q4_K_M`
- [ ] Provision allowlisted workspace directories (`C:/Users/fadij/Desktop/JarvisWorkspace`, `C:/Users/fadij/Desktop/Projects`, `C:/Users/fadij/Documents/JarvisNotes`)
- [ ] Populate `.env` with real secrets (`GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_ID`) and verify `.env` stays untracked by Git
- [ ] Implement `scripts/setup_windows.ps1` to automate repeatable Windows dependency & model setup
- [ ] Create preflight diagnostic script (`scripts/doctor.py`) to verify GPU/CUDA DLLs, `ffmpeg`, Go/MinGW, Ollama models, mic input device access, and required `.env` keys

---

## Phase 1 — Voice, Language & Wake-Word Pipeline + FastAPI Orchestrator

### 1.1 Configuration & Deterministic State Machine
- [ ] Implement `backend/config.py` using `pydantic-settings` (`BaseSettings`):
  - [ ] Load server host/port/log settings (`JARVIS_HOST`, `JARVIS_PORT`, `LOG_LEVEL`)
  - [ ] Load audio, wake-word, and VAD thresholds (`MIC_SAMPLE_RATE`, `MIC_CHANNELS`, `MIC_CHUNK_SAMPLES`, `WAKE_WORD_MODEL`, `WAKE_WORD_THRESHOLD`, `VAD_SPEECH_THRESHOLD`, `VAD_SILENCE_DURATION_MS`, `MAX_UTTERANCE_SECONDS`)
  - [ ] Load STT, TTS, Ollama, Gemini, and VRAM settings (`WHISPER_*`, `TTS_*`, `KOKORO_VOICE`, `OLLAMA_*`, `GEMINI_*`, `VRAM_MIN_FREE_MB`)
  - [ ] Load JSON-parsed allowlists and high-risk tool sets (`ALLOWLISTED_FOLDERS`, `HIGH_RISK_TOOLS`, `CONFIRMATION_TIMEOUT_SECONDS`)
  - [ ] Load Telegram, Google Workspace OAuth, and Antigravity IDE paths
- [ ] Implement `backend/state_machine.py`:
  - [ ] Enforce valid transitions across `IDLE`, `LISTENING`, `THINKING`, `EXECUTING_TOOL`, `PRE_EXECUTION_CONFIRM`, and `SPEAKING`
  - [ ] Define standardized WebSocket event envelope builder (`event`, `state`, `timestamp`, `payload`)
  - [ ] Support all event types (`STATE_CHANGE`, `TRANSCRIPT_PARTIAL`, `TRANSCRIPT_FINAL`, `TTS_AUDIO_CHUNK`, `TTS_WORD_BOUNDARY`, `TTS_STREAM_END`, `VISUAL_CANVAS_UPDATE`, `CONFIRMATION_REQUIRED`, `TOOL_STATUS`, `SYSTEM_METRICS`)
  - [ ] Add thread-safe/async listener subscription & broadcast hooks for HUD WebSocket and Telegram bridge

### 1.2 Audio Capture, CPU Wake-Word & Silero VAD
- [ ] Implement `backend/audio/mic_stream.py`:
  - [ ] Open non-blocking `sounddevice.InputStream` at 16 kHz mono (`int16`, 1280-sample chunks / 80 ms)
  - [ ] Support configurable input device selection + graceful fallback/recovery when Windows default mic or Bluetooth headset changes
  - [ ] Implement bounded ring buffer, clean async start/stop lifecycle, and software mic-mute state
  - [ ] Expose audio input RMS/energy callback for `LISTENING` state HUD reactivity
- [ ] Implement `backend/audio/wake_word.py`:
  - [ ] Download/cache `hey_jarvis_v0.1` openWakeWord ONNX model on startup
  - [ ] Load openWakeWord strictly with ONNX Runtime `CPUExecutionProvider`
  - [ ] Integrate Silero VAD ONNX model running on CPU (<1 ms per frame)
  - [ ] Implement 1.0 s pre-roll deque (`maxlen=12`), wake-word + VAD gating (`score >= threshold` and `vad_prob >= 0.35`)
  - [ ] Implement utterance capture loop with silence hangover (`VAD_SILENCE_DURATION_MS`) and max duration cap (`MAX_UTTERANCE_SECONDS`)
  - [ ] Support manual trigger (HUD `Alt+Space` hotkey / push-to-talk) and barge-in interruption during `SPEAKING`
  - [ ] Add echo/self-trigger suppression during `SPEAKING` (elevated barge-in threshold or cooldown so speaker playback does not falsely re-trigger JARVIS)
  - [ ] Add standalone mic + wake-word + VAD verification test

### 1.3 Bilingual Egyptian Arabic + English STT (`faster-whisper`)
- [ ] Implement `backend/audio/stt_whisper.py`:
  - [ ] Register pip-installed `nvidia/cublas/bin` and `nvidia/cudnn/bin` DLL directories on Windows
  - [ ] Initialize `WhisperModel` (`deepdml/faster-whisper-large-v3-turbo-ct2`, `device="cuda"`, `compute_type="int8_float16"`, `cpu_threads=4`, `num_workers=1`)
  - [ ] Configure `BILINGUAL_INITIAL_PROMPT` for Masri + English code-switching vocabulary
  - [ ] Implement `transcribe_pcm16()` with `language=None`, `beam_size`, `vad_filter=True`, and `condition_on_previous_text=False`
  - [ ] Filter empty/hallucinated Whisper silence artifacts (e.g. blank audio or repeated filler phrases)
  - [ ] Return structured metadata (`text`, `detected_language`, `language_probability`, `contains_arabic`)
  - [ ] Run standalone benchmark with mixed Egyptian Arabic + English utterance and confirm ~1.55 GB VRAM footprint via `nvidia-smi`

### 1.4 British English Streaming TTS (`edge-tts` + `Kokoro-82M` Fallback)
- [ ] Implement `backend/audio/tts_engine.py`:
  - [ ] Implement primary `edge-tts` streaming using `en-GB-RyanNeural` (`rate`, `pitch`)
  - [ ] Emit base64-encoded `TTS_AUDIO_CHUNK` (`mp3`) and converted `TTS_WORD_BOUNDARY` (`offset_ms`, `duration_ms`) events in real time, followed by `TTS_STREAM_END`
  - [ ] Implement automatic offline fallback synthesis via `kokoro-onnx` (`bm_george` voice) when network/Edge TTS is unavailable
  - [ ] Add cancellation/barge-in hook to abort in-flight TTS streaming immediately on wake word or user interrupt
  - [ ] Add helper to render `.ogg`/Opus audio buffer for Telegram `send_voice` replies
  - [ ] Add optional subtle UI feedback chimes (wake detected, confirmation required, tool error)

### 1.5 Hybrid LLM Brain, Prompts, Memory, VRAM Guard & Safety Gate
- [ ] Implement `backend/brain/prompts.py`:
  - [ ] Finalize `JARVIS_SYSTEM_PROMPT` (Egyptian Arabic comprehension + concise British English persona + no markdown/code in `spoken_response`)
  - [ ] Define Pydantic models for structured LLM output (`spoken_response` and `hud_canvas` with `NONE`, `MERMAID`, `RECHARTS`, `SVG_ANIMATION`, `CODE_DIFF`)
  - [ ] Add robust JSON extraction/repair helper for models returning fenced or slightly malformed JSON
- [ ] Implement `backend/brain/vram_guard.py`:
  - [ ] Initialize `pynvml` for GPU index 0 and expose total/used/free VRAM telemetry in MB
  - [ ] Implement background polling loop (every 3 seconds) emitting `SYSTEM_METRICS` over WebSocket
  - [ ] Implement Windows foreground fullscreen DX12/Vulkan process detection (via Win32 API / `psutil`)
  - [ ] Trigger Ollama `keep_alive=0` model unload immediately when `free_mb < VRAM_MIN_FREE_MB` or heavy fullscreen GPU workload is active
- [ ] Implement `backend/brain/safety_gate.py`:
  - [ ] Implement `requires_confirmation(tool_name)` against `HIGH_RISK_TOOLS`
  - [ ] Implement `request_approval()` creating a tracked `asyncio.Future`, broadcasting `CONFIRMATION_REQUIRED` to HUD and Telegram, and enforcing `CONFIRMATION_TIMEOUT_SECONDS`
  - [ ] Implement `resolve(request_id, approved)` for dual HUD/Telegram resolution (idempotent if clicked in both places)
- [ ] Implement conversation memory & context budgeting (in `backend/brain/router.py` or `backend/brain/memory.py`):
  - [ ] Maintain unified short-term sliding-window conversation history across Desktop HUD & Telegram turns
  - [ ] Enforce 8,192-token context budget when routing to local Ollama (`qwen2.5-coder:7b-instruct-q4_K_M`)
  - [ ] Add optional SQLite/JSON session persistence across restarts + "clear memory" / "new session" voice & HUD command
- [ ] Implement `backend/brain/router.py`:
  - [ ] Initialize `ollama.AsyncClient` and `google.genai.Client`
  - [ ] Implement deterministic routing logic (`GEMINI_FLASH` for Arabic / low VRAM, `GEMINI_PRO` for architecture/design/diagrams, `OLLAMA_LOCAL` for fast English tool execution)
  - [ ] Implement network/API failure detection with seamless fallback to local Ollama
  - [ ] Implement multi-turn tool-calling execution loop (with max iteration cap) binding MCP tools for both Ollama and Gemini `types.Tool` declarations
  - [ ] Parse final response into `spoken_response` + `hud_canvas` payload and dispatch `VISUAL_CANVAS_UPDATE` when active

### 1.6 FastAPI Orchestrator & WebSocket Hub
- [ ] Implement `backend/main.py`:
  - [ ] Configure FastAPI `lifespan` manager to initialize settings, state machine, VRAM guard, MCP pool, STT, TTS, router, wake-word/mic pipeline, and Telegram bot cleanly
  - [ ] Implement `/health`, `/api/status`, and `/api/mute` REST endpoints
  - [ ] Implement `/ws/hud` WebSocket hub supporting multiple clients, inbound HUD commands (manual listen trigger, push-to-talk audio, confirmation `approve`/`reject`, barge-in stop, mic mute toggle, text prompt), and outbound event broadcasts
  - [ ] Wire end-to-end voice loop: Wake Word / Hotkey → `LISTENING` → `THINKING` (STT + LLM) → `EXECUTING_TOOL` / `PRE_EXECUTION_CONFIRM` → `SPEAKING` (TTS + Canvas) → `IDLE`
  - [ ] Verify Phase 1 end-to-end by launching `uvicorn backend.main:app --port 8765`, speaking `"Hey Jarvis"`, and confirming `en-GB-RyanNeural` response + word timestamps

---

## Phase 2 — Tool Ecosystem, MCP Servers & Telegram Bridge

### 2.1 MCP Client Pool Manager
- [ ] Implement `backend/mcp_client/manager.py`:
  - [ ] Read `mcp_servers.json` and spawn configured servers via `AsyncExitStack` + `stdio_client` + `ClientSession`
  - [ ] Handle resilient per-server startup errors (log warning if an external server like WhatsApp isn't ready without crashing the whole orchestrator)
  - [ ] Aggregate tool schemas into unified registries for both Ollama function-calling and Gemini function declarations
  - [ ] Enforce per-tool execution timeouts and automatic health-check / reconnect if a stdio MCP subprocess crashes
  - [ ] Intercept `call_tool()` through `PreExecutionSafetyGate` and transition state to `PRE_EXECUTION_CONFIRM` / `EXECUTING_TOOL`
  - [ ] Emit `TOOL_STATUS` WebSocket events before/after tool execution and cleanly close `AsyncExitStack` on shutdown

### 2.2 Desktop Filesystem MCP Integration
- [ ] Verify `npx -y @modelcontextprotocol/server-filesystem` runs with only the allowlisted directories in `mcp_servers.json`
- [ ] Test path traversal rejection (`../` and out-of-sandbox paths) and verify `write_file` / `move_file` trigger `PRE_EXECUTION_CONFIRM`

### 2.3 WhatsApp MCP Bridge (`lharries/whatsapp-mcp`)
- [ ] Clone `https://github.com/lharries/whatsapp-mcp.git` into `services/whatsapp-mcp/` (updating `services/whatsapp-mcp/README.md` / `.gitignore` as needed)
- [ ] Build/verify Go `whatsmeow` bridge (`services/whatsapp-mcp/whatsapp-bridge/`) with CGO enabled
- [ ] Authenticate WhatsApp Linked Devices via QR code scan and verify `store/messages.db` populates
- [ ] Verify Python MCP server (`services/whatsapp-mcp/whatsapp-mcp-server/main.py`) runs in `.venv` and exposes `whatsapp_search_contacts`, `whatsapp_list_messages`, `whatsapp_list_chats`, `whatsapp_send_message`, `whatsapp_send_file`, `whatsapp_send_audio_message`
- [ ] Test read-only WhatsApp queries without confirmation and outgoing send actions with `PRE_EXECUTION_CONFIRM`

### 2.4 Google Workspace MCP Server (Gmail & Calendar)
- [ ] Create Google Cloud OAuth 2.0 Desktop App credentials and place `google_oauth_client.json` in `backend/credentials/`
- [ ] Implement `backend/mcp_client/custom_servers/workspace_mcp.py`:
  - [ ] Add interactive OAuth 2.0 token bootstrap & automatic refresh flow (`gmail.readonly`, `gmail.compose`, `calendar.events`) saving to `GOOGLE_TOKEN_PATH`
  - [ ] Implement `summarize_unread_emails` tool
  - [ ] Implement `create_gmail_draft` tool
  - [ ] Implement `send_email` / `reply_email` tools (mapped to `HIGH_RISK_TOOLS` for safety gate confirmation)
  - [ ] Implement `list_upcoming_calendar_events` (and optional event creation) tool
  - [ ] Run `workspace_mcp.py` interactively once to generate `backend/credentials/google_token.json` and test all tools

### 2.5 Telegram Two-Way Bridge
- [ ] Implement `backend/bridges/telegram_bot.py`:
  - [ ] Build async `python-telegram-bot` v21+ `Application` running inside FastAPI's event loop (`initialize`, `start`, `updater.start_polling`, clean shutdown)
  - [ ] Enforce strict `update.effective_chat.id == settings.TELEGRAM_ALLOWED_CHAT_ID` security filter on all handlers
  - [ ] Support slash commands (`/status`, `/vram`, `/mute`, `/unmute`, `/reset`)
  - [ ] Handle incoming text messages → `HybridBrainRouter` → reply with text summary
  - [ ] Handle incoming voice notes (`.ogg`) → `ffmpeg` 16 kHz mono PCM conversion → `BilingualWhisperSTT` → `HybridBrainRouter` → reply with text + `en-GB-RyanNeural` `.ogg` voice note (`bot.send_voice`)
  - [ ] Send `InlineKeyboardMarkup` (`Approve Execution` / `Reject`) on `PRE_EXECUTION_CONFIRM` and handle `CallbackQueryHandler` (`confirm:{req_id}:yes` / `confirm:{req_id}:no`) to resolve `safety_gate`
  - [ ] Verify Phase 2 end-to-end: Egyptian Arabic Telegram voice note + WhatsApp confirmation round-trip

---

## Phase 3 — Ultra-Futuristic 3D HUD & Visual Explanation Engine

### 3.1 Frontend Base Configuration (`hud-frontend/`)
- [ ] Run `npm install` in `hud-frontend/` and add missing toolchain files (`postcss.config.mjs`, `src/app/globals.css`, ESLint config if using `next lint`)
- [ ] Install frontend security/utility packages as needed (e.g., `dompurify` + `@types/dompurify` for SVG sanitization)
- [ ] Configure `hud-frontend/next.config.mjs` (`output: "export"`, `images: { unoptimized: true }`) and `tailwind.config.ts` with cyberpunk HUD color tokens & animations
- [ ] Verify `npx tsc --noEmit` and `npm run build` produce a clean static export in `hud-frontend/out/`

### 3.2 WebSocket Client & Web Audio FFT Analyzer Hooks
- [ ] Implement `hud-frontend/src/hooks/useJarvisSocket.ts`:
  - [ ] Connect to `ws://127.0.0.1:8765/ws/hud` with exponential backoff auto-reconnect and connection state indicator
  - [ ] Parse inbound JSON envelopes (`STATE_CHANGE`, `TRANSCRIPT_*`, `TTS_AUDIO_CHUNK`, `TTS_WORD_BOUNDARY`, `TTS_STREAM_END`, `VISUAL_CANVAS_UPDATE`, `CONFIRMATION_REQUIRED`, `TOOL_STATUS`, `SYSTEM_METRICS`)
  - [ ] Provide outbound action senders (`sendApprovalDecision`, `triggerListening`, `cancelSpeech`, `toggleMicMute`, `sendTextPrompt`)
- [ ] Implement `hud-frontend/src/hooks/useAudioAnalyzer.ts`:
  - [ ] Manage shared `AudioContext`, sequential MP3 chunk decoding queue, gapless scheduled playback, and `AnalyserNode` (`fftSize = 512`, `smoothingTimeConstant = 0.82`)
  - [ ] Track active playback start timestamp (`audioStartTimeMs`) for accurate word-boundary synchronization
  - [ ] Compute normalized frequency bands each animation frame (`subBassEnergy` bins 0–8, `vocalMidEnergy` bins 9–64, `highFreqEnergy` bins 65–128)
  - [ ] Expose `stopAudio()` to flush queued chunks immediately on barge-in

### 3.3 3D Audio-Reactive Particle Core (`ParticleCore3D.tsx`)
- [ ] Implement `hud-frontend/src/components/ParticleCore3D.tsx`:
  - [ ] Generate 6,000-point Fibonacci sphere geometry buffer
  - [ ] Implement custom GLSL vertex & fragment shaders (`uTime`, `uAudioBass`, `uAudioMid`, `uPrimaryColor`, `uSecondaryColor`, trigonometric turbulence, circular glowing point sprites)
  - [ ] Add state-driven color palettes and secondary geometries:
    - [ ] `IDLE` (`#00f0ff` Cyan/Teal, slow laminar rotation + 2 concentric gyroscope rings)
    - [ ] `LISTENING` (`#0077ff` Electric Blue, inward centripetal particle attraction)
    - [ ] `THINKING` (`#ffaa00` Amber Gold, counter-rotating inner icosahedron wireframe + synaptic arcs)
    - [ ] `EXECUTING_TOOL` (`#00ff88` Emerald Green, structured hexagonal lattice shell)
    - [ ] `PRE_EXECUTION_CONFIRM` (`#ff3344` Crimson/Amber alert pulse)
    - [ ] `SPEAKING` (`#00f0ff` → `#ffcc33` Cyan-Gold gradient modulated by `vocalMidEnergy`)
  - [ ] Configure `@react-three/postprocessing` Bloom effect with GPU-friendly budget targeting 60 FPS on RTX 4060

### 3.4 Synchronized Live Captions, Dynamic Visual Canvas, Safety Modal & HUD Shell
- [ ] Implement `hud-frontend/src/components/LiveCaptions.tsx`:
  - [ ] Synchronize `TTS_WORD_BOUNDARY` timeline against `audioContext.currentTime * 1000`
  - [ ] Render glassmorphic lower-third bar (`backdrop-blur-md bg-slate-950/75 border border-cyan-500/30`)
  - [ ] Highlight active word (`text-cyan-300` with cyan glow), spoken words (`text-slate-100`), and upcoming words (`text-slate-400/70`), plus user transcript badge
- [ ] Implement `hud-frontend/src/components/VisualCanvas.tsx`:
  - [ ] Render slide-over holographic drawer (`w-[540px] h-[720px]`) triggered by `VISUAL_CANVAS_UPDATE` with close/pin controls
  - [ ] Support `MERMAID` mode via `mermaid.render()` with custom dark cyberpunk theme and syntax error fallback
  - [ ] Support `RECHARTS` mode (`AreaChart`, `BarChart`, `LineChart`, `RadarChart`) inside `<ResponsiveContainer>`
  - [ ] Support `SVG_ANIMATION` mode with strict XSS sanitization (`DOMPurify` SVG profile) before mounting + CSS stroke-dashoffset animations
  - [ ] Support `CODE_DIFF` mode with formatted diff/code block display and copy button
- [ ] Implement `hud-frontend/src/components/SafetyModal.tsx`:
  - [ ] Display pending `CONFIRMATION_REQUIRED` tool name, formatted arguments, and live countdown timer
  - [ ] Provide Approve / Reject buttons sending resolution back over WebSocket and clearing automatically if resolved via Telegram
- [ ] Assemble `hud-frontend/src/app/layout.tsx` and `hud-frontend/src/app/page.tsx`:
  - [ ] Enforce transparent background (`bg-transparent`) for Tauri desktop overlay
  - [ ] Add compact HUD telemetry bar (connection status, state pill, RTX 4060 VRAM gauge from `SYSTEM_METRICS`, active LLM backend badge, active MCP tool toast)
  - [ ] Add quiet-mode text prompt drawer & quick-action controls (mic mute, interrupt `Esc`, push-to-talk, toggle Visual Canvas)

### 3.5 Tauri v2 Transparent Desktop Overlay Host (`hud-frontend/src-tauri/`)
- [ ] Complete `hud-frontend/src-tauri/` project structure:
  - [ ] Add `build.rs` (`tauri_build::build()`), `capabilities/default.json`, and app icons
  - [ ] Update `Cargo.toml` with Tauri v2 plugins (`tauri-plugin-global-shortcut`, tray icon support, etc.)
  - [ ] Verify `tauri.conf.json` settings (`decorations: false`, `transparent: true`, `alwaysOnTop: true`, `1440x900`)
- [ ] Implement `hud-frontend/src-tauri/src/main.rs`:
  - [ ] Register global hotkey (`Alt+Space`) to focus HUD / trigger `LISTENING` and optional mute hotkey (`Ctrl+Shift+M`)
  - [ ] Implement click-through (`set_ignore_cursor_events`) toggle hotkey/tray action so desktop underneath remains usable
  - [ ] Implement Windows system tray menu (Show/Hide HUD, Toggle Click-Through, Toggle Always-On-Top, Mute Mic, Quit)
- [ ] Verify Phase 3 end-to-end: run `npm run tauri dev`, test 60 FPS particle reactivity, all 6 state transitions, and Mermaid visual canvas rendering

---

## Phase 4 — Google Antigravity IDE Bridge & Windows 11 Autostart

### 4.1 Google Antigravity IDE Integration
- [ ] Implement `backend/mcp_client/custom_servers/antigravity_mcp.py`:
  - [ ] Implement `antigravity_open_workspace` with strict `ALLOWED_PROJECTS_ROOT` path canonicalization check
  - [ ] Implement `antigravity_read_recent_logs` reading latest `*.log` tail from `ANTIGRAVITY_LOG_DIR`
  - [ ] Implement `antigravity_dispatch_task` writing `.jarvis_task.md` and launching/focusing Antigravity IDE
  - [ ] Add `antigravity_run_command` (if enabled) gated inside `HIGH_RISK_TOOLS`
- [ ] Link or align Antigravity IDE MCP config (`%APPDATA%\Antigravity\User\mcp_settings.json` / `C:\Users\fadij\.gemini\antigravity\mcp_config.json`) with `mcp_servers.json`
- [ ] Test voice command: `"Jarvis, open my current project in Antigravity and check the latest build logs"`

### 4.2 Windows 11 Production Packaging & Autostart Daemon
- [ ] Build production Tauri HUD executable (`npm run tauri build` → `hud-frontend/src-tauri/target/release/jarvis-hud.exe`)
- [ ] Finalize `scripts/start_jarvis.bat`:
  - [ ] Launch Ollama with Flash Attention + single loaded model cap
  - [ ] Launch WhatsApp Go bridge (`services/whatsapp-mcp/whatsapp-bridge`)
  - [ ] Launch FastAPI orchestrator (`.venv/Scripts/python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765`)
  - [ ] Launch compiled `jarvis-hud.exe`
  - [ ] Add readiness/port checks so dependent services wait cleanly on startup
- [ ] Finalize `scripts/register_autostart.ps1` to register interactive logon Scheduled Task (`JarvisPersonalAssistant`, `RunLevel Highest`) with Session 1 audio/GPU access
- [ ] (Optional) Configure `docker-compose.yml` if n8n or Redis sidecars are needed
- [ ] Execute `register_autostart.ps1` and verify reboot/sign-in autostart behavior

---

## Phase 5 — Testing, Observability, Security Hardening & CI/CD

### 5.1 Observability, Logging & Latency Profiling
- [ ] Configure structured rotating file logging (`logs/jarvis.log`, excluded from Git) alongside console logs
- [ ] Instrument per-turn stage latency metrics (Wake Word → VAD End → Whisper STT → LLM First Token → MCP Tool Duration → First TTS Byte)
- [ ] Expose `/api/metrics` endpoint (or HUD diagnostics popover) showing recent turn latencies, VRAM history, active model, and connected MCP server health

### 5.2 Automated Test Suite (`tests/`)
- [ ] Set up `pytest` + `pytest-asyncio` for Python backend unit & integration tests:
  - [ ] Test `state_machine.py` transition rules and WebSocket event envelope schema
  - [ ] Test `config.py` `.env` parsing and allowlist validation
  - [ ] Test `safety_gate.py` approval, rejection, timeout, and dual-resolution idempotency
  - [ ] Test `router.py` model selection rules, JSON extraction/repair, and offline fallback (with mocked Ollama/Gemini)
  - [ ] Test `mcp_client/manager.py` tool registry aggregation and safety gate interception (with mocked MCP sessions)
  - [ ] Test FastAPI `/health`, `/api/status`, and `/ws/hud` WebSocket contract
- [ ] Set up frontend tests (`vitest` + `@testing-library/react`) in `hud-frontend/`:
  - [ ] Test `useJarvisSocket` message parsing and reconnect logic
  - [ ] Test `SafetyModal` countdown & approve/reject callbacks
  - [ ] Test `VisualCanvas` XSS-safe SVG sanitization (`<script>` / `onload` stripping)

### 5.3 Security & Privacy Hardening
- [ ] Validate WebSocket origin / local session token on `/ws/hud` so untrusted browser tabs cannot trigger tools or approve `PRE_EXECUTION_CONFIRM`
- [ ] Audit `HIGH_RISK_TOOLS` list and verify every mutating external/filesystem tool requires explicit confirmation
- [ ] Audit path canonicalization checks in `antigravity_mcp.py`, `workspace_mcp.py`, and `@modelcontextprotocol/server-filesystem`
- [ ] Audit `.gitignore`, `.env.example`, and `git status` to ensure zero API keys, OAuth tokens, or WhatsApp SQLite DBs can be committed

### 5.4 CI/CD, End-to-End Verification & Final Release
- [ ] Add GitHub Actions workflow (`.github/workflows/ci.yml`) running Python tests/compile checks, frontend `tsc --noEmit` + `npm run build`, and Rust `cargo check`
- [ ] Run full end-to-end verification suite:
  - [ ] Phase 1 voice round-trip (wake word → Masri/English STT → British TTS + word timestamps)
  - [ ] Phase 2 MCP tools + Telegram voice + dual-channel `PRE_EXECUTION_CONFIRM`
  - [ ] Phase 3 3D HUD 60 FPS + `MERMAID` / `RECHARTS` / `SVG_ANIMATION` rendering
  - [ ] Phase 4 Antigravity IDE bridge + VRAM guard eviction under simulated GPU load
- [ ] Run linters & type checks across all stacks (`ruff`/`compileall`, `tsc --noEmit`, `eslint`, `cargo check` / `clippy`)
- [ ] Update `README.md` with final setup, usage, hotkeys, architecture diagram, and troubleshooting instructions, then push final release to GitHub
