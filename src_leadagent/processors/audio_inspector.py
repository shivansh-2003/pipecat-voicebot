import numpy as np
from loguru import logger

from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class AudioInspector(FrameProcessor):
    def __init__(self, every_n: int = 25, **kwargs):
        super().__init__(**kwargs)
        self._every_n = every_n  # log 1 of every N frames so the console stays readable
        self._count = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, InputAudioRawFrame):
            self._count += 1
            if self._count % self._every_n == 0:
                samples = np.frombuffer(frame.audio, dtype=np.int16)
                duration_ms = len(samples) / frame.sample_rate * 1000
                # RMS volume normalised to 0..1 (32768 = max 16-bit value)
                rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)) / 32768) if len(samples) else 0.0
                bar = "#" * int(rms * 200)
                logger.info(
                    f"[audio #{self._count}] {len(frame.audio)} bytes | {len(samples)} samples | "
                    f"{duration_ms:.0f} ms | {frame.sample_rate} Hz | rms {rms:.4f} {bar}"
                )

        # ALWAYS pass the frame on, otherwise the rest of the pipeline never sees it.
        await self.push_frame(frame, direction)
