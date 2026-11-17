"""British English TTS engine (edge-tts en-GB-RyanNeural + Kokoro-82M offline fallback).

TODO: Implement JarvisTTSEngine streaming MP3 audio chunks and WordBoundary timestamps.
"""


class JarvisTTSEngine:
    """Streams synthesized speech and word-level timing metadata to the HUD."""

    async def stream_to_hud(self, text: str, ws_broadcast_fn) -> None:
        raise NotImplementedError("TODO: Implement JarvisTTSEngine.stream_to_hud")
