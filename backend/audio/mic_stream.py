"""Sounddevice 16 kHz mono microphone capture and ring buffer.

TODO: Implement continuous PCM16 audio capture stream feeding wake-word and VAD engines.
"""


class MicStream:
    """16 kHz mono microphone input stream."""

    def start(self) -> None:
        raise NotImplementedError("TODO: Implement MicStream.start")

    def stop(self) -> None:
        raise NotImplementedError("TODO: Implement MicStream.stop")
