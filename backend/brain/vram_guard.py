"""NVIDIA RTX 4060 8 GB VRAM & GPU telemetry monitor (pynvml).

Since LLM orchestration runs in the cloud (Groq / OpenRouter), GPU memory hosts faster-whisper
STT (~1.55 GB) and the 3D HUD, so VRAMGuard focuses on live telemetry and low-VRAM warnings.

TODO: Implement periodic pynvml VRAM/utilization polling for SYSTEM_METRICS WebSocket broadcasts.
"""


class VRAMGuard:
    """Monitors RTX 4060 GPU memory and broadcasts SYSTEM_METRICS telemetry."""

    def get_vram_status_mb(self) -> dict:
        raise NotImplementedError("TODO: Implement VRAMGuard.get_vram_status_mb")

    async def monitor_loop(self) -> None:
        raise NotImplementedError("TODO: Implement VRAMGuard.monitor_loop")
