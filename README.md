# J.A.R.V.I.S. Personal AI Assistant

Project architecture scaffold for the Windows 11 Personal AI Assistant ("JARVIS"), targeting an 8 GB VRAM GPU budget with hybrid local/cloud inference, MCP tool integrations, Telegram two-way bridge, and a 3D Tauri + Next.js HUD.

See [jarvis_implementation_plan.txt](./jarvis_implementation_plan.txt) for the full specification.

## Architecture Overview

- `backend/` — FastAPI orchestrator, deterministic state machine, audio pipeline (openWakeWord, Silero VAD, faster-whisper, edge-tts/Kokoro), hybrid LLM router (Ollama + Gemini), VRAM guard, pre-execution safety gate, MCP client pool, custom MCP servers, and Telegram bridge.
- `services/whatsapp-mcp/` — External WhatsApp Go bridge (`whatsmeow`) and Python MCP server.
- `hud-frontend/` — Next.js 15 + Tailwind + React Three Fiber 3D HUD packaged with Tauri v2.
- `scripts/` — Windows setup, logon autostart registration, and launcher scripts.
