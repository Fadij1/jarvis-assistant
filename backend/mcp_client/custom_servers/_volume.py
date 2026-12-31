"""Read and set the real Windows volume and mute state, instead of pressing keys that only toggle."""

from __future__ import annotations

import ctypes
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_ENUMERATOR_CLASS = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
_CLSCTX_ALL = 23


def _guid(text: str) -> Any:
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def _call(obj: ctypes.c_void_p, slot: int, *args: tuple[Any, Any]) -> None:
    """Call method number `slot` of a COM object; each argument comes with its C type."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    types = [kind for kind, _value in args]
    method = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[slot])
    method(obj, *(value for _kind, value in args))  # raises OSError on failure


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)


class Speakers:
    """The default output device."""

    def __init__(self, endpoint: ctypes.c_void_p) -> None:
        self._endpoint = endpoint

    @property
    def level(self) -> int:
        value = ctypes.c_float()
        _call(self._endpoint, 9, (ctypes.c_void_p, ctypes.byref(value)))
        return round(value.value * 100)

    @level.setter
    def level(self, percent: int) -> None:
        fraction = max(0, min(100, int(percent))) / 100
        _call(self._endpoint, 7, (ctypes.c_float, fraction), (ctypes.c_void_p, None))

    @property
    def muted(self) -> bool:
        value = ctypes.c_int()
        _call(self._endpoint, 15, (ctypes.c_void_p, ctypes.byref(value)))
        return bool(value.value)

    @muted.setter
    def muted(self, muted: bool) -> None:
        _call(self._endpoint, 14, (ctypes.c_int, int(muted)), (ctypes.c_void_p, None))


@contextmanager
def open_speakers() -> Iterator[Speakers]:
    """Connect to the default speakers. Raises OSError when there are none."""
    ole32 = ctypes.windll.ole32
    started = ole32.CoInitializeEx(None, 0) >= 0
    enumerator, device, endpoint = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    try:
        result = ole32.CoCreateInstance(
            _guid(_ENUMERATOR_CLASS), None, _CLSCTX_ALL, _guid(_ENUMERATOR), ctypes.byref(enumerator)
        )
        if result < 0:
            raise OSError(f"Windows audio is unavailable (0x{result & 0xFFFFFFFF:08X}).")
        pointer = ctypes.c_void_p
        _call(enumerator, 4, (ctypes.c_int, 0), (ctypes.c_int, 1), (pointer, ctypes.byref(device)))
        _call(
            device, 3, (pointer, ctypes.addressof(_volume_id)), (ctypes.c_ulong, _CLSCTX_ALL), (pointer, None),
            (pointer, ctypes.byref(endpoint)),
        )  # fmt: skip
        yield Speakers(endpoint)
    finally:
        for obj in (endpoint, device, enumerator):
            _release(obj)
        if started:
            ole32.CoUninitialize()


_volume_id = _guid(_ENDPOINT_VOLUME)
