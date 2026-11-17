"""CPU wake-word detection (openWakeWord) and Silero VAD utterance segmentation.

TODO: Implement WakeWordAndVADEngine on ONNX Runtime CPUExecutionProvider.
"""


class WakeWordAndVADEngine:
    """Detects wake word and segments active speech utterances."""

    def process_pcm16_chunk(self, pcm_int16, vad_prob: float) -> None:
        raise NotImplementedError("TODO: Implement WakeWordAndVADEngine.process_pcm16_chunk")
