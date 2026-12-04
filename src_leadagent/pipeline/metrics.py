"""MetricsRecorder: catches Pipecat MetricsFrames and adds them to the CallRecorder.

Every service (STT, LLM, TTS) pushes MetricsFrames downstream when
enable_metrics / enable_usage_metrics are on, so this sits at the END of the
pipeline where all of them pass. Frames are passed on unchanged.
"""

from loguru import logger

from pipecat.frames.frames import Frame, MetricsFrame
from pipecat.metrics.metrics import (
    LLMUsageMetricsData,
    ProcessingMetricsData,
    STTUsageMetricsData,
    TTFBMetricsData,
    TTSUsageMetricsData,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from src_leadagent.storage.calls import CallRecorder


class MetricsRecorder(FrameProcessor):
    def __init__(self, recorder: CallRecorder, service_names: dict[str, str], **kwargs):
        """service_names maps a processor name (e.g. stt.name) to a short key ("stt")."""
        super().__init__(**kwargs)
        self._rec = recorder
        self._names = service_names
        self._llm_calls = 0
        self._llm = {}  # what is known about the LLM call in progress

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, MetricsFrame):
            for d in frame.data:
                key = self._names.get(d.processor, d.processor)
                if isinstance(d, TTFBMetricsData) and d.value > 0:
                    self._rec.add_latency(f"{key}_ttfb", d.value)
                    if key == "llm":
                        self._llm["first"] = f"{d.value * 1000:.0f} ms"
                    logger.info(f"[latency] {key}_ttfb {d.value * 1000:.0f} ms")
                elif isinstance(d, ProcessingMetricsData) and d.value > 0:
                    self._rec.add_latency(f"{key}_processing", d.value)
                    if key == "llm":  # arrives last, so the call's one summary line is written here
                        self._llm_calls += 1
                        log = logger.warning if d.value > 5 else logger.info  # slow replies stand out
                        log(f"[llm] call {self._llm_calls} {d.model}: first token {self._llm.get('first', '?')}, "
                            f"total {d.value * 1000:.0f} ms, {self._llm.get('tokens', 'tokens ?')}")
                        self._llm = {}
                elif isinstance(d, LLMUsageMetricsData):
                    self._rec.llm_tokens["prompt"] += d.value.prompt_tokens
                    self._rec.llm_tokens["completion"] += d.value.completion_tokens
                    self._rec.llm_tokens["total"] += d.value.total_tokens
                    self._llm["tokens"] = (f"tokens in={d.value.prompt_tokens} "
                                           f"(cached {d.value.cache_read_input_tokens or 0}) out={d.value.completion_tokens}")
                elif isinstance(d, STTUsageMetricsData):
                    self._rec.stt_audio_secs += d.value.audio_seconds
                elif isinstance(d, TTSUsageMetricsData):
                    self._rec.tts_characters += d.value

        await self.push_frame(frame, direction)
