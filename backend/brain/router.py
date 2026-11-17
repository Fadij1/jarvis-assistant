"""Cloud LLM orchestrator router using Groq and OpenRouter (with optional Gemini fallback).

JARVIS acts purely as a fast personal-assistant orchestrator and tool-caller without running local
LLMs on the RTX 4060 GPU, leaving VRAM free for faster-whisper STT and the 3D HUD.

TODO: Implement HybridBrainRouter with Groq/OpenRouter AsyncOpenAI client, optional Gemini fallback,
      and MCP tool-calling loop.
"""


class HybridBrainRouter:
    """Routes turns across Groq, OpenRouter, or Gemini and coordinates MCP tool calls."""

    def select_backend(self, stt_meta: dict, user_text: str) -> str:
        raise NotImplementedError("TODO: Implement HybridBrainRouter.select_backend")

    async def process_turn(self, user_text: str, stt_meta: dict | None = None) -> dict:
        raise NotImplementedError("TODO: Implement HybridBrainRouter.process_turn")
