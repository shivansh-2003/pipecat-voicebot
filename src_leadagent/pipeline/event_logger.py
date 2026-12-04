"""Logs what happens in a call, without adding any step to the pipeline.

    EventLogger        an observer: one line per frame worth knowing about, tagged by area
    log_turn_events()  the user / assistant turn decisions, which are events and not frames

What the caller or bot SAID is logged only at DEBUG (INFO shows its length), because it can
hold the PAN in pieces that the log file's mask would not recognise.
"""

import time

import numpy as np
from loguru import logger

from pipecat.frames import frames as f
from pipecat.observers.base_observer import BaseObserver, FramePushed

# frames where the fact that it happened is the whole message
_PLAIN = {
    f.StartFrame: "[pipeline] started",
    f.EndFrame: "[pipeline] ending",
    f.CancelFrame: "[pipeline] cancelled",
    f.InterruptionFrame: "[turn] interruption: bot output is dropped",
    f.UserStartedSpeakingFrame: "[turn] user started speaking",
    f.UserStoppedSpeakingFrame: "[turn] user stopped speaking",
    f.VADUserStartedSpeakingFrame: "[vad] voice detected",
    f.VADUserStoppedSpeakingFrame: "[vad] voice ended",
    f.LLMUpdateSettingsFrame: "[llm] settings updated",
}


class EventLogger(BaseObserver):
    def __init__(self, audio_every_secs: float = 10, **kwargs):
        super().__init__(observe_every_push=False, **kwargs)  # each frame once, not once per hop
        self._audio_every = audio_every_secs
        self._audio: list[float] = []  # loudness of each mic frame since the last summary
        self._audio_since = time.monotonic()
        self._broadcasts: set[int] = set()  # ids whose twin, sent the other way, is already logged
        self._since: dict[str, float] = {}  # start time of what is in progress
        self._reply: list[str] = []  # LLM tokens of the reply being generated

    def _took(self, key: str) -> str:
        start = self._since.pop(key, None)
        return "?" if start is None else f"{(time.monotonic() - start) * 1000:.0f} ms"

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if frame.id in self._broadcasts:
            self._broadcasts.discard(frame.id)
            return
        if frame.broadcast_sibling_id is not None:
            self._broadcasts.add(frame.broadcast_sibling_id)

        if type(frame) in _PLAIN:
            logger.info(_PLAIN[type(frame)])
        elif isinstance(frame, f.InputAudioRawFrame):
            self._mic(frame)
        elif isinstance(frame, f.InterimTranscriptionFrame):
            logger.debug(f"[stt] interim: {frame.text!r}")
        elif isinstance(frame, f.TranscriptionFrame):
            logger.info(f"[stt] final transcript, {len(frame.text)} chars")
            logger.debug(f"[stt] final: {frame.text!r}")
        elif isinstance(frame, f.LLMContextFrame):
            logger.info(f"[llm] request sent, {len(frame.context.get_messages())} messages in context")
        elif isinstance(frame, f.LLMFullResponseStartFrame):
            self._since["llm"], self._reply = time.monotonic(), []
            logger.info("[llm] response started")
        elif isinstance(frame, f.LLMTextFrame):
            self._reply.append(frame.text)
        elif isinstance(frame, f.LLMFullResponseEndFrame):
            text = "".join(self._reply)
            logger.info(f"[llm] response ended after {self._took('llm')}, {len(text)} chars")
            if text:
                logger.debug(f"[llm] reply: {text!r}")
        elif isinstance(frame, f.TTSSpeakFrame):
            logger.info(f"[tts] fixed line queued, {len(frame.text)} chars")
            logger.debug(f"[tts] line: {frame.text!r}")
        elif isinstance(frame, f.TTSStartedFrame):
            self._since["tts"] = time.monotonic()
            logger.info(f"[tts] synthesis started ({data.source.name})")
        elif isinstance(frame, f.TTSStoppedFrame):
            logger.info(f"[tts] synthesis ended after {self._took('tts')}")
        elif isinstance(frame, f.BotStartedSpeakingFrame):
            self._since["bot"] = time.monotonic()
            logger.info("[turn] bot started speaking")
        elif isinstance(frame, f.BotStoppedSpeakingFrame):
            logger.info(f"[turn] bot stopped speaking after {self._took('bot')}")
        elif isinstance(frame, f.FunctionCallsStartedFrame):
            logger.info(f"[llm] asked for tools: {[c.function_name for c in frame.function_calls]}")
        elif isinstance(frame, f.FunctionCallInProgressFrame):
            logger.info(f"[tool] {frame.function_name} in progress")
        elif isinstance(frame, f.FunctionCallResultFrame):
            logger.info(f"[tool] {frame.function_name} result returned to the context")
        elif isinstance(frame, f.FunctionCallCancelFrame):
            logger.warning(f"[tool] {frame.function_name} cancelled")
        elif isinstance(frame, f.VADParamsUpdateFrame):
            logger.info(f"[vad] end-of-speech silence set to {frame.params.stop_secs} s")
        elif isinstance(frame, f.UserIdleTimeoutUpdateFrame):
            logger.info(f"[turn] idle timeout set to {frame.timeout} s")
        elif isinstance(frame, f.ManuallySwitchServiceFrame):
            logger.info(f"[tts] voice switched to {frame.service.name}")
        elif isinstance(frame, f.EndWorkerFrame):
            logger.info(f"[pipeline] hang-up requested, reason={frame.reason}")
        elif isinstance(frame, f.ErrorFrame):
            logger.error(f"[error] from {data.source.name} fatal={frame.fatal}: {frame.error}")

    def _mic(self, frame):
        """Mic audio arrives 50 times a second, so it is summarised. Levels are after noise filtering."""
        if not self._audio and "mic" not in self._since:
            self._since["mic"] = time.monotonic()  # never popped: marks that audio has arrived
            self._audio_since = time.monotonic()
            logger.info(f"[audio] first mic audio received, {frame.sample_rate} Hz")
        samples = np.frombuffer(frame.audio, dtype=np.int16).astype(np.float32)
        self._audio.append(float(np.sqrt(np.mean(samples**2))) / 32768 if len(samples) else 0.0)
        if time.monotonic() - self._audio_since >= self._audio_every:
            logger.info(f"[audio] mic: {len(self._audio)} frames, volume avg {sum(self._audio) / len(self._audio):.4f} "
                        f"max {max(self._audio):.4f}")
            self._audio, self._audio_since = [], time.monotonic()


def log_turn_events(user_aggregator, assistant_aggregator):
    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        logger.info(f"[turn] user turn started by {type(strategy).__name__}")

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        logger.info(f"[turn] user turn ended by {type(strategy).__name__}, {len(message.content or '')} chars")

    @user_aggregator.event_handler("on_user_turn_stop_timeout")
    async def on_user_turn_stop_timeout(aggregator):
        logger.warning("[turn] user turn ended by timeout: no strategy decided it was over")

    @assistant_aggregator.event_handler("on_assistant_turn_started")
    async def on_assistant_turn_started(aggregator):
        logger.info("[turn] assistant turn started")

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        logger.info(f"[turn] assistant turn ended, interrupted={message.interrupted}, {len(message.content or '')} chars")
