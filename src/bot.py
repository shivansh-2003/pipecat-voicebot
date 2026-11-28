"""bot.py: builds the Pipecat pipeline for ONE browser connection and runs it.

Frame flow (top to bottom = downstream):

    transport.input()      browser PCM bytes -> InputAudioRawFrame (+ Silero VAD runs on these)
    AudioInspector         (optional) prints bytes / ms / volume of each audio frame
    stt                    InputAudioRawFrame -> TranscriptionFrame  (AssemblyAI)
    UIEventSender(user)    sends transcripts + speaking status to the page
    user aggregator        VAD + turn detection; on end of turn adds your text to the context
    llm                    context -> LLMTextFrame tokens  (Ollama)
    tts                    text -> TTSAudioRawFrame  (AssemblyAI)
    transport.output()     audio frames -> browser PCM bytes, paced in real time
    UIEventSender(bot)     sends the words the bot actually spoke
    assistant aggregator   stores the bot's reply in the context
    MetricsRecorder        collects TTFB / tokens / usage for MongoDB (voicebot-history)
"""

import traceback

from fastapi import WebSocket
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.workers.runner import WorkerRunner

from src.config import settings
from src.handlers.idle import IdleHandler
from src.processors.audio_inspector import AudioInspector
from src.processors.metrics_recorder import MetricsRecorder
from src.processors.ui_events import UIEventSender
from src.prompts.system_prompt import GREETING
from src.serializers.browser_serializer import BrowserFrameSerializer
from src.services.factory import make_llm, make_stt, make_tts
from src.storage.mongo import CallRecorder


def build_transport(websocket: WebSocket) -> FastAPIWebsocketTransport:
    return FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,  # we send raw PCM, the page knows the format
            serializer=BrowserFrameSerializer(
                audio_in_sample_rate=settings.audio_in_sample_rate,
                audio_out_sample_rate=settings.audio_out_sample_rate,
            ),
            # audio_in_filter=...  <- noise filter (Krisp/RNNoise) goes here later
        ),
    )


def build_aggregators(context: LLMContext) -> LLMContextAggregatorPair:
    vad = SileroVADAnalyzer(
        params=VADParams(
            confidence=settings.vad_confidence,
            start_secs=settings.vad_start_secs,
            stop_secs=settings.vad_stop_secs,
            min_volume=settings.vad_min_volume,
        )
    )
    return LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=vad,
            user_idle_timeout=settings.user_idle_timeout,
            # Defaults: VAD starts a turn, Smart Turn decides when it ends,
            # interruptions (barge-in) are ON. You'll customise these in later lessons.
        ),
    )


async def run_bot(websocket: WebSocket):
    transport = build_transport(websocket)
    stt, llm, tts = make_stt(), make_llm(), make_tts()

    context = LLMContext()
    aggregators = build_aggregators(context)
    idle = IdleHandler(max_nudges=settings.max_idle_nudges)
    idle.attach(aggregators.user())

    recorder = CallRecorder()
    recorder.attach(aggregators.user(), aggregators.assistant())

    processors = [transport.input()]
    if settings.log_audio_frames:
        processors.append(AudioInspector())
    processors += [
        stt,
        UIEventSender(transport.output(), watch="user"),
        aggregators.user(),
        llm,
        tts,
        transport.output(),
        UIEventSender(transport.output(), watch="bot"),
        aggregators.assistant(),
        MetricsRecorder(recorder, {stt.name: "stt", llm.name: "llm", tts.name: "tts"}),
    ]
    pipeline = Pipeline(processors)

    worker = PipelineWorker(
        pipeline,
        name="voicebot",
        params=PipelineParams(
            audio_in_sample_rate=settings.audio_in_sample_rate,
            audio_out_sample_rate=settings.audio_out_sample_rate,
            enable_metrics=True,  # logs time-to-first-byte for STT/LLM/TTS
            enable_usage_metrics=True,  # LLM tokens, STT audio seconds, TTS characters
        ),
    )
    runner = WorkerRunner(handle_sigint=False)  # FastAPI/uvicorn owns Ctrl+C

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, ws):
        logger.info("Browser connected, sending greeting")
        await worker.queue_frames([TTSSpeakFrame(GREETING)])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, ws):
        logger.info("Browser disconnected, stopping pipeline")
        await runner.cancel()

    await recorder.start()
    try:
        await runner.add_workers(worker)
        await runner.run()
    except Exception:
        await recorder.finish("error", traceback.format_exc())
        raise
    else:
        await recorder.finish("idle_hangup" if idle.hung_up else "client_disconnected")
