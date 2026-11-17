"""Hybrid LLM router selecting between local Ollama and Gemini 2.5 Flash/Pro.

TODO: Implement HybridBrainRouter with VRAM pressure, Arabic complexity, and offline fallback rules.
"""


class HybridBrainRouter:
    """Routes turns to Ollama or Gemini and coordinates MCP tool calls."""

    def select_backend(self, stt_meta: dict, user_text: str) -> str:
        raise NotImplementedError("TODO: Implement HybridBrainRouter.select_backend")

    async def process_turn(self, user_text: str, stt_meta: dict | None = None) -> dict:
        raise NotImplementedError("TODO: Implement HybridBrainRouter.process_turn")
