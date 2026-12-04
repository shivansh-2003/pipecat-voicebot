"""UIEventSender: sends small JSON events to the HTML page so you can watch the bot think.

It watches frames passing through the pipeline and, for the interesting ones,
sends a JSON message straight to the browser through the transport output.
It never changes or blocks frames: every frame is pushed on unchanged.

We use two instances:
  * after STT              -> user transcripts + speaking/listening status
  * after transport.output -> the words the bot actually spoke (TTSTextFrame)
"""

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterimTranscriptionFrame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

_STATUS = {
    UserStartedSpeakingFrame: "user_speaking",
    UserStoppedSpeakingFrame: "user_stopped",
    BotStartedSpeakingFrame: "bot_speaking",
    BotStoppedSpeakingFrame: "bot_stopped",
}


class UIEventSender(FrameProcessor):
    def __init__(self, transport_output, watch: str, **kwargs):
        """watch = "user" (transcripts + status) or "bot" (spoken bot text)."""
        super().__init__(**kwargs)
        self._out = transport_output
        self._watch = watch
        self._last_status = None

    async def _send(self, message: dict):
        await self._out.send_message(OutputTransportMessageUrgentFrame(message=message))

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if self._watch == "user":
            if isinstance(frame, InterimTranscriptionFrame):
                await self._send({"type": "user_transcript", "text": frame.text, "final": False})
            elif isinstance(frame, TranscriptionFrame):
                await self._send({"type": "user_transcript", "text": frame.text, "final": True})
            elif type(frame) in _STATUS:
                status = _STATUS[type(frame)]
                if status != self._last_status:  # these frames can pass twice (up + down)
                    self._last_status = status
                    await self._send({"type": "status", "status": status})

        elif self._watch == "bot" and isinstance(frame, TTSTextFrame):
            await self._send({"type": "bot_text", "text": frame.text})

        await self.push_frame(frame, direction)
