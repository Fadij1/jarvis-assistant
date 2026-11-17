"""NVIDIA RTX 4060 8 GB VRAM monitor (pynvml) and dynamic Ollama unloader.

TODO: Implement periodic VRAM polling and keep_alive=0 eviction when free VRAM < VRAM_MIN_FREE_MB.
"""


class VRAMGuard:
    """Monitors GPU memory and evicts local Ollama models under VRAM pressure."""

    def get_vram_status_mb(self) -> dict:
        raise NotImplementedError("TODO: Implement VRAMGuard.get_vram_status_mb")

    async def unload_ollama_if_needed(self) -> None:
        raise NotImplementedError("TODO: Implement VRAMGuard.unload_ollama_if_needed")
