"""bot.py (lead agent): collects name, email, pincode, career interest, DOB and
experience over voice, validates each through tools, saves to customer_details.

Same pipeline as src/bot.py; the differences are the LLM tools (agent/tools/)
and the per-call LeadForm that holds the validated answers.

Frame flow (top to bottom = downstream):

    transport.input()      browser PCM bytes -> RNNoise -> InputAudioRawFrame (+ Silero VAD runs on these)
    AudioInspector         (optional) prints bytes / ms / volume of each audio frame
    stt                    InputAudioRawFrame -> TranscriptionFrame  (AssemblyAI)
    UIEventSender(user)    sends transcripts + speaking status to the page
    user aggregator        VAD + turn detection; on end of turn adds your text to the context
    llm                    context -> LLMTextFrame tokens  (OpenAI)
    tts                    text -> TTSAudioRawFrame  (AssemblyAI; Cartesia while in Hindi)
    transport.output()     audio frames -> browser PCM bytes, paced in real time
    UIEventSender(bot)     sends the words the bot actually spoke
    assistant aggregator   stores the bot's reply in the context
    MetricsRecorder        collects TTFB / tokens / usage for MongoDB (voicebot-history)
"""

import traceback

from fastapi import WebSocket
from loguru import logger

from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import OutputTransportMessageUrgentFrame, TTSSpeakFrame
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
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

from src_leadagent.agent.lead_form import LeadForm
from src_leadagent.agent.tools import build_tools, reference_event, register_tools
from src_leadagent.config import ROOT, settings
from src_leadagent.pipeline.event_logger import EventLogger, log_turn_events
from src_leadagent.pipeline.idle import IdleHandler
from src_leadagent.pipeline.audio_inspector import AudioInspector
from src_leadagent.pipeline.metrics import MetricsRecorder
from src_leadagent.pipeline.ui_events import UIEventSender
from src_leadagent.prompts.system_prompt import GREETING
from src_leadagent.pipeline.serializer import BrowserFrameSerializer
from src_leadagent.services.factory import make_llm, make_stt, make_tts
from src_leadagent.storage.calls import CallRecorder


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
            audio_in_filter=RNNoiseFilter() if settings.noise_filter else None,  # one per call: it keeps state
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
    stt, llm = make_stt(), make_llm()
    tts, voices = make_tts()  # tts switches between the voices

    context = LLMContext(tools=build_tools())
    aggregators = build_aggregators(context)
    form = LeadForm()  # this caller's answers, filled only through validated tools
    idle = IdleHandler(max_nudges=settings.max_idle_nudges, language=lambda: form.language)
    idle.attach(aggregators.user())
    log_turn_events(aggregators.user(), aggregators.assistant())

    recorder = CallRecorder()
    recorder.attach(aggregators.user(), aggregators.assistant())

    async def notify(message: dict):  # JSON event -> browser (see static/leadagent.html)
        await transport.output().send_message(OutputTransportMessageUrgentFrame(message=message))

    register_tools(llm, form, recorder.session_id, notify, recorder.add_latency, voices)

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
        MetricsRecorder(recorder, {stt.name: "stt", llm.name: "llm",
                                   voices["en"].name: "tts", voices["hi"].name: "tts_hi"}),
    ]
    pipeline = Pipeline(processors)
    logger.info(f"[pipeline] built: {' -> '.join(p.name for p in processors)}")
    logger.info(f"[audio] noise filter {'on (RNNoise)' if settings.noise_filter else 'off'}")

    turn_latency = UserBotLatencyObserver()

    @turn_latency.event_handler("on_latency_measured")
    async def on_latency_measured(observer, seconds):  # what the caller actually waits
        recorder.add_latency("turn_response", seconds)
        log = logger.warning if seconds > 5 else logger.info
        log(f"[turn] caller stopped -> bot speaking {seconds * 1000:.0f} ms")

    worker = PipelineWorker(
        pipeline,
        name="leadagent",
        observers=[turn_latency, EventLogger()],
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
        await notify(reference_event())
        await worker.queue_frames([TTSSpeakFrame(GREETING)])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, ws):
        logger.info("Browser disconnected, stopping pipeline")
        await runner.cancel()

    await recorder.start()
    logger.info(f"[lead] call started, session {recorder.session_id}")
    try:
        await runner.add_workers(worker)
        await runner.run()
    except Exception:
        await recorder.finish("error", traceback.format_exc())
        raise
    else:
        await recorder.finish("bot_hangup" if form.ended else "idle_hangup" if idle.hung_up else "client_disconnected")
    finally:
        for key, s in sorted(recorder.latency_summary().items()):
            logger.info(f"[latency] summary {key}: count={s['count']} avg={s['avg'] * 1000:.0f} ms max={s['max'] * 1000:.0f} ms")
        logger.info(f"[lead] call ended, submitted={form.submitted}, missing={form.missing()}")
        logger.info(f"[lead] log file for this call: {ROOT / settings.log_file}")
