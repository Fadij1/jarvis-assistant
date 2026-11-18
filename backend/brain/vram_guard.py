"""NVIDIA RTX 4060 8 GB VRAM & system telemetry monitor (pynvml + psutil)."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import psutil

from backend.config import Settings

logger = logging.getLogger(__name__)

MetricsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]


class VRAMGuard:
    """Monitors RTX 4060 GPU memory and system metrics for SYSTEM_METRICS broadcasts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def get_vram_status_mb(self) -> dict[str, Any]:
        """Query GPU VRAM, utilization, temperature, and host CPU/RAM telemetry."""
        total_mb = 0
        used_mb = 0
        free_mb = 0
        gpu_util = 0
        gpu_temp = 0
        gpu_name = "NVIDIA GPU"

        try:
            import pynvml

            pynvml.nvmlInit()
            try:
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                raw_name = pynvml.nvmlDeviceGetName(handle)
                gpu_name = raw_name.decode("utf-8", errors="ignore") if isinstance(raw_name, bytes) else str(raw_name)
                mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
                total_mb = int(mem.total) // (1024 * 1024)
                used_mb = int(mem.used) // (1024 * 1024)
                free_mb = int(mem.free) // (1024 * 1024)
                with contextlib.suppress(Exception):
                    rates = pynvml.nvmlDeviceGetUtilizationRates(handle)
                    gpu_util = int(rates.gpu)
                with contextlib.suppress(Exception):
                    gpu_temp = int(
                        pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
                    )
            finally:
                pynvml.nvmlShutdown()
        except Exception as exc:  # noqa: BLE001
            logger.debug("pynvml telemetry query failed: %s", exc)

        vm = psutil.virtual_memory()
        low_vram = free_mb > 0 and free_mb < self.settings.VRAM_MIN_FREE_MB
        return {
            "gpu_name": gpu_name,
            "total_mb": total_mb,
            "used_mb": used_mb,
            "free_mb": free_mb,
            "gpu_util_percent": gpu_util,
            "gpu_temp_c": gpu_temp,
            "cpu_percent": float(psutil.cpu_percent(interval=None)),
            "ram_percent": float(vm.percent),
            "low_vram": low_vram,
        }

    async def monitor_loop(
        self,
        ws_broadcast_fn: MetricsBroadcastFn,
        interval_sec: float = 3.0,
    ) -> None:
        """Continuously emit SYSTEM_METRICS over WebSocket every `interval_sec` seconds."""
        self._stop_event.clear()
        while not self._stop_event.is_set():
            metrics = await asyncio.to_thread(self.get_vram_status_mb)
            try:
                res = ws_broadcast_fn("SYSTEM_METRICS", metrics)
                if inspect.isawaitable(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed broadcasting SYSTEM_METRICS: %s", exc)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_sec)
            except asyncio.TimeoutError:
                continue

    def start(self, ws_broadcast_fn: MetricsBroadcastFn, interval_sec: float = 3.0) -> asyncio.Task[None]:
        """Start the background telemetry polling task."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self.monitor_loop(ws_broadcast_fn, interval_sec))
        return self._task

    async def stop(self) -> None:
        """Stop the background telemetry polling task cleanly."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
