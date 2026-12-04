"""Tools that run the call: switch_language, get_additional_context and end_call."""

import asyncio
import time

from loguru import logger

from pipecat.frames.frames import (
    EndWorkerFrame,
    LLMUpdateSettingsFrame,
    ManuallySwitchServiceFrame,
    TTSSpeakFrame,
    UninterruptibleFrame,
)
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.settings import LLMSettings

from src_leadagent.agent.lead_form import LeadForm
from src_leadagent.agent.tools.instrument import Instrument
from src_leadagent.config import settings
from src_leadagent.knowledge import retrieve
from src_leadagent.prompts.lines import LINES
from src_leadagent.prompts.system_prompt import build_system_prompt


class SwitchVoiceFrame(ManuallySwitchServiceFrame, UninterruptibleFrame):
    """A barge-in must not drop the voice change after the language has changed."""


def register_call_tools(instrument: Instrument, form: LeadForm, voices=None):
    async def additional_context(params: FunctionCallParams):
        query = str(params.arguments.get("query", ""))
        if settings.search_filler:  # kept out of the context, so the model never sees it
            logger.info("[filler] searching the policies")
            await params.llm.push_frame(TTSSpeakFrame(LINES[form.language]["filler_search"], append_to_context=False))
        start = time.perf_counter()
        try:
            sections = await asyncio.to_thread(retrieve, query)  # off the audio loop
        except Exception as e:  # OpenAI or Pinecone down: the call carries on
            logger.error(f"[kb] search failed: {type(e).__name__}: {e}")
            sections = []
        logger.info(f"[latency] retrieval {instrument.timing('retrieval', start)}")
        if sections:
            return {"ok": True, "policies": sections}
        return {"ok": False, "error": "No policy found. Say HR will follow up by email."}

    async def switch_language(params: FunctionCallParams):
        language = params.arguments.get("language")
        if language not in LINES:
            return {"ok": False, "error": "Only English (en) and Hindi (hi) are supported."}
        form.language = language
        if voices:
            await params.llm.push_frame(SwitchVoiceFrame(service=voices[language]))
        # queued to the LLM itself, so it applies before the reply to this tool result
        await params.llm.queue_frame(LLMUpdateSettingsFrame(
            delta=LLMSettings(system_instruction=build_system_prompt(language))))
        logger.info(f"[lead] language -> {language}")
        style = ("Reply only in Hindi, in Devanagari script, for example 'आपका नाम क्या है?'."
                 if language == "hi" else "Reply only in English.")
        return {"ok": True, "language": language, "next": f"{style} Now repeat your current question."}

    async def end_call(params: FunctionCallParams):
        if not form.missing() and not form.submitted and not form.save_failed:
            return {"ok": False, "error": "The details are not saved yet. Call submit_details first."}
        closing = TTSSpeakFrame(LINES[form.language]["closing_saved" if form.submitted else "closing_unsaved"])
        closing.interruptible = False  # the caller hears the whole goodbye
        await params.llm.push_frame(closing)
        await params.llm.push_frame(EndWorkerFrame(reason="end_call"))  # ends after the goodbye has played
        form.ended = True
        return {"ok": True, "ended": True}

    instrument.register("switch_language", switch_language)
    instrument.register("get_additional_context", additional_context)
    # Don't let a barge-in cancel the goodbye halfway.
    instrument.register("end_call", end_call, cancel_on_interruption=False)
