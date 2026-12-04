"""BrowserFrameSerializer: translates between our HTML page and Pipecat frames.

A serializer is the "translator" at the edge of the pipeline:

    browser bytes/JSON  --deserialize()-->  Pipecat Frame   (coming IN)
    Pipecat Frame       --serialize()---->  browser bytes/JSON (going OUT)

Our wire protocol is deliberately simple so you can see the raw audio:

  Browser -> server
    * binary message = raw PCM, 16-bit signed little-endian, mono, 16 kHz
                       (20 ms of audio = 320 samples = 640 bytes)
    * text message   = JSON, e.g. {"type": "ping"} (ignored for now)

  Server -> browser
    * binary message = raw PCM, 16-bit signed little-endian, mono, 24 kHz
    * text message   = JSON events:
        {"type": "interrupt"}                       -> stop playing bot audio now
        {"type": "user_transcript", ...}            -> what you said
        {"type": "bot_text", ...}                   -> what the bot is saying
        {"type": "status", ...}                     -> speaking / listening state
"""

import json

from loguru import logger

from pipecat.frames.frames import (
    AudioRawFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer


class BrowserFrameSerializer(FrameSerializer):
    def __init__(self, audio_in_sample_rate: int = 16000, audio_out_sample_rate: int = 24000):
        # Telling the base class the wire rates makes it resample for us:
        #   incoming 16 kHz -> pipeline input rate
        #   pipeline output -> 24 kHz for the browser
        super().__init__(
            FrameSerializer.InputParams(
                audio_in_sample_rate=audio_in_sample_rate,
                audio_out_sample_rate=audio_out_sample_rate,
            )
        )

    # ---------------- Pipecat -> browser ----------------
    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, InterruptionFrame):
            # User barged in: drop audio still inside the resampler and
            # tell the browser to flush its playback queue.
            await self._reset_audio_out()
            logger.info("[audio] telling the browser to flush its playback")
            return json.dumps({"type": "interrupt"})

        if isinstance(frame, AudioRawFrame):
            pcm = await self._resample_audio_out(frame)
            return pcm or None  # raw bytes -> sent as a binary WebSocket message

        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            if self.should_ignore_frame(frame):
                return None
            return json.dumps(frame.message)

        return None  # everything else stays inside the pipeline

    # ---------------- browser -> Pipecat ----------------
    async def deserialize(self, data: str | bytes) -> Frame | None:
        if isinstance(data, (bytes, bytearray)):
            if len(data) % 2:  # PCM16 must be an even number of bytes
                logger.warning(f"Dropping odd-sized audio chunk ({len(data)} bytes)")
                return None
            audio = await self._resample_audio_in(bytes(data))
            if not audio:
                return None
            return InputAudioRawFrame(audio=audio, num_channels=1, sample_rate=self._sample_rate)

        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            logger.warning(f"Ignoring non-JSON text message: {data!r}")
            return None
        logger.debug(f"Client message: {message}")
        return None
