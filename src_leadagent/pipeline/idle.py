"""Silence handling: nudge the user when they go quiet, hang up after too many nudges.

Pipecat fires "on_user_turn_idle" when the user has been silent for
`user_idle_timeout` seconds (set on LLMUserAggregatorParams in bot.py).
Pipecat doesn't count retries for you, so this class does.
"""

from loguru import logger

from pipecat.frames.frames import EndWorkerFrame, TTSSpeakFrame
from pipecat.processors.frame_processor import FrameDirection

from src_leadagent.prompts.lines import LINES


class IdleHandler:
    def __init__(self, max_nudges: int = 2, language=lambda: "en"):
        self.language = language  # the call's current language, read when speaking
        self.max_nudges = max_nudges
        self.nudges = 0
        self.hung_up = False  # True once we end the call for silence

    def attach(self, user_aggregator):
        @user_aggregator.event_handler("on_user_turn_idle")
        async def on_user_turn_idle(aggregator):
            self.nudges += 1
            logger.info(f"User idle (nudge {self.nudges}/{self.max_nudges})")
            if self.nudges <= self.max_nudges:
                await aggregator.push_frame(TTSSpeakFrame(LINES[self.language()]["still_there"]))
            else:
                self.hung_up = True
                await aggregator.push_frame(TTSSpeakFrame(LINES[self.language()]["idle_goodbye"]))
                await aggregator.push_frame(EndWorkerFrame(), FrameDirection.DOWNSTREAM)

        @user_aggregator.event_handler("on_user_turn_started")
        async def on_user_turn_started(aggregator, strategy):
            self.nudges = 0  # the user spoke, so start counting again
