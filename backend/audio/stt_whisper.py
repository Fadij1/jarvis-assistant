"""Bilingual Egyptian Arabic + English speech-to-text via faster-whisper.

TODO: Implement BilingualWhisperSTT using deepdml/faster-whisper-large-v3-turbo-ct2 (INT8/FP16 on CUDA).
"""


class BilingualWhisperSTT:
    """Code-switched Arabic/English transcriber."""

    def transcribe_pcm16(self, pcm_int16) -> dict:
        raise NotImplementedError("TODO: Implement BilingualWhisperSTT.transcribe_pcm16")
