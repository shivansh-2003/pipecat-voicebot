"""Tools the LLM can call to fill the lead form.

    save_full_name / save_email / save_pincode / save_career_interest /
    save_date_of_birth / save_years_of_experience   -> validate + store one field
    save_pan                                         -> collects the PAN, in pieces if needed, with slower turn detection
    switch_language                                  -> English <-> Hindi, when the caller asks
    submit_details                                   -> final check + write to MongoDB
    get_additional_context                           -> search the company policies (Pinecone)
    end_call                                         -> speak the closing line, then disconnect

Every call is logged with its arguments, result and time: "[tool] <name> ..." (PAN values are never logged).

Each tool returns a small dict. On {"ok": false, "error": ...} the LLM reads
the error to the user and asks again; it never decides validity itself.
"""

import asyncio
import time

from loguru import logger

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    EndWorkerFrame,
    FunctionCallResultProperties,
    LLMUpdateSettingsFrame,
    ManuallySwitchServiceFrame,
    TTSSpeakFrame,
    UninterruptibleFrame,
    UserIdleTimeoutUpdateFrame,
    VADParamsUpdateFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.settings import LLMSettings

from src_leadagent.agent import validators as v
from src_leadagent.agent.lead_form import FIELDS, LeadForm
from src_leadagent.agent.validators import CAREER_CATEGORIES
from src_leadagent.config import LINES, settings
from src_leadagent.knowledge import retrieve
from src_leadagent.prompts.system_prompt import build_system_prompt
from src_leadagent.storage.customers import save_customer

_FIELD_TOOLS = {
    "save_full_name": ("full_name", {"type": "string", "description": "Only the person's own name, e.g. 'Priya Sharma'. Never an email, number or place."},
                       "Save the user's full name."),
    "save_email": ("email", {"type": "string", "description": "Email written normally, e.g. 'priya.sharma@gmail.com'. Convert spoken 'at' and 'dot'."},
                   "Save the user's email address."),
    "save_pincode": ("pincode", {"type": "string", "description": "The 6-digit Indian pincode as digits only, e.g. '560034'."},
                     "Save the user's postal pincode."),
    "save_career_interest": ("career_interest", {"type": "string", "enum": list(CAREER_CATEGORIES),
                                                 "description": "Category code the user chose."},
                             "Save the user's career interest. Must be one of the offered categories."),
    "save_date_of_birth": ("date_of_birth", {"type": "string", "description": "Date of birth as YYYY-MM-DD, e.g. '1998-04-23'."},
                           "Save the user's date of birth."),
    "save_years_of_experience": ("years_of_experience", {"type": "number", "description": "Total years of work experience, whole or half years, e.g. 0, 2, 4.5."},
                                 "Save the user's total years of work experience."),
    "save_pan": ("pan", {"type": "string", "description": "ONLY the characters the caller has just said, in English letters and digits, "
                                                "e.g. 'ABCPM' or '1' or '234F'. Pass number words as spoken ('ek do teen chaar F'): "
                                                "the tool converts them. Pass 'restart' only if they ask to start again or say it is wrong, "
                                                "without saying new characters. After a format error, pass their characters. "
                                                "Never join, fix or fill in characters."},
                 "Add the PAN characters the caller just said. Earlier pieces are remembered for you."),
}


def build_tools() -> ToolsSchema:
    schemas = [
        FunctionSchema(name=tool, description=desc, properties={"value": prop}, required=["value"])
        for tool, (_, prop, desc) in _FIELD_TOOLS.items()
    ]
    schemas.append(
        FunctionSchema(
            name="submit_details",
            description="Save the collected details. Call as soon as nothing is still needed.",
            properties={},
            required=[],
        )
    )
    schemas.append(
        FunctionSchema(
            name="get_additional_context",
            description="Search the company's HR policies. Call this for ANY question about the company: "
                        "leave, pay, benefits, hiring, probation, work from home, conduct, and so on.",
            properties={"query": {"type": "string", "description": "The caller's question, as a full sentence."}},
            required=["query"],
        )
    )
    schemas.append(
        FunctionSchema(
            name="switch_language",
            description="Change the language of the call. Call ONLY when the caller asks to speak Hindi or English.",
            properties={"language": {"type": "string", "enum": list(LINES)}},
            required=["language"],
        )
    )
    schemas.append(
        FunctionSchema(
            name="end_call",
            description="Say goodbye and disconnect. Call when the caller has no more questions or wants to stop. "
                        "The closing line is spoken for you.",
            properties={},
            required=[],
        )
    )
    return ToolsSchema(standard_tools=schemas)


FIELD_LABELS = {
    "full_name": "Full name",
    "email": "Email",
    "pincode": "Pincode",
    "career_interest": "Career interest",
    "date_of_birth": "Date of birth",
    "years_of_experience": "Years of experience",
    "pan": "PAN",
}

RULES = {
    "full_name": "2-60 letters; spaces . - ' allowed; max 5 words",
    "email": "one @, valid domain, no '..'; stored lower-case",
    "pincode": "6 digits, cannot start with 0",
    "career_interest": "one of the categories below",
    "date_of_birth": f"YYYY-MM-DD, real date, age {v.MIN_AGE}-{v.MAX_AGE}",
    "years_of_experience": f"0-{v.MAX_EXPERIENCE}, whole or half years, at most age - {v.MIN_WORKING_AGE}",
    "pan": "10 characters: 3 letters, P, 1 letter, 4 digits, 1 letter",
}


def reference_event() -> dict:
    """Sent once on connect so the page can draw the form, categories and rules."""
    return {
        "type": "lead_reference",
        "fields": [{"key": k, "label": FIELD_LABELS[k], "rule": RULES[k]} for k in FIELDS],
        "categories": list(CAREER_CATEGORIES.values()),
    }


class SwitchVoiceFrame(ManuallySwitchServiceFrame, UninterruptibleFrame):
    """A barge-in must not drop the voice change after the language has changed."""


async def _no_notify(message: dict):
    pass


async def set_pan_mode(llm, on: bool):
    """While the PAN is being spoken, wait through longer pauses before ending the caller's turn."""
    stop = settings.pan_vad_stop_secs if on else settings.vad_stop_secs
    idle = settings.pan_idle_timeout if on else settings.user_idle_timeout
    params = VADParams(confidence=settings.vad_confidence, start_secs=settings.vad_start_secs,
                       stop_secs=stop, min_volume=settings.vad_min_volume)
    # upstream: the VAD and idle timer live in the user aggregator, just before the LLM
    await llm.push_frame(VADParamsUpdateFrame(params=params), FrameDirection.UPSTREAM)
    await llm.push_frame(UserIdleTimeoutUpdateFrame(timeout=idle), FrameDirection.UPSTREAM)


def _no_record(key: str, seconds: float):
    pass


def register_tools(llm, form: LeadForm, session_id: str, notify=_no_notify, record=_no_record, voices=None):
    """notify(dict) sends a JSON event to the browser (lead_update / lead_submitted).
    record(key, seconds) collects latencies for the call history.
    voices maps a language to its TTS service in the pipeline's switcher."""
    save_failed = False

    def timing(key: str, start: float) -> str:
        secs = time.perf_counter() - start
        record(key, secs)
        return f"{secs * 1000:.0f} ms"

    def register(name: str, fn, **options):
        """fn(params) returns the tool result; this times it and hands it to the LLM."""
        async def timed(params: FunctionCallParams):
            start = time.perf_counter()
            private = name == "save_pan"  # the PAN, whole or in pieces, never goes to the log
            logger.info(f"[tool] {name} started args={'<hidden>' if private else dict(params.arguments)}")
            try:
                result = await fn(params)
            except BaseException as e:  # includes cancellation by a barge-in
                logger.warning(f"[tool] {name} failed: {type(e).__name__} after {timing(f'tool_{name}', start)}")
                raise
            took = timing(f"tool_{name}", start)
            detail = {k: result[k] for k in ("error", "status", "still_needed", "language") if k in result}
            if "have" in result:
                detail["pan_characters"] = f"{len(result['have'])}/10"
            if "policies" in result:
                detail["policies"] = len(result["policies"])
            log = logger.info if result["ok"] else logger.warning
            log(f"[tool] {name} ok={result['ok']} {took} {detail or ''}")
            if result.get("ended") or result.get("spoken"):  # a fixed line was spoken: the LLM must not reply
                await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
            else:
                await params.result_callback(result)

        llm.register_function(name, timed, **options)

    def make_field_handler(tool: str, field_name: str):
        async def handler(params: FunctionCallParams):
            value = params.arguments.get("value")
            result = form.add_pan(value) if field_name == "pan" else form.set(field_name, value)
            partial = result.get("have")  # set while the PAN is still incomplete
            # Stays on after save_pan, so a correction can be spelled slowly too.
            await set_pan_mode(params.llm, field_name == "pan" or form.missing()[:1] == ["pan"])
            await notify({
                "type": "lead_update",
                "field": field_name,
                "ok": result["ok"],
                "heard": params.arguments.get("value"),
                "error": result.get("error"),
                "partial": partial,
                "values": form.summary(),
                "missing": form.missing(),
            })
            # Everything about the PAN is said by code: the model can't miscount, and its read-back once took 63 s
            line = None
            if partial == "":
                line = "pan_restart"
            elif partial is not None:
                line = "pan_partial"
            elif field_name == "pan" and result["ok"]:
                line = "pan_confirm"
            elif field_name == "pan" and result.get("error") == "Your PAN format is wrong.":
                line = "pan_wrong"
            if line:
                text = LINES[form.language][line].format(
                    n=len(partial or ""), have=" ".join(partial or form.pan or ""), left=10 - len(partial or ""))
                await params.llm.push_frame(TTSSpeakFrame(text))
                result["spoken"] = text
            return result

        return handler

    for tool, (field_name, _, _) in _FIELD_TOOLS.items():
        register(tool, make_field_handler(tool, field_name))

    async def submit(params: FunctionCallParams):
        nonlocal save_failed
        error = form.final_check()
        if error:
            result = {"ok": False, "error": error, "still_needed": form.missing()}
        else:
            start = time.perf_counter()
            outcome = await save_customer(form, session_id)
            logger.info(f"[latency] mongo_save {timing('mongo_save', start)}")
            save_failed = outcome is None
            if save_failed:
                result = {"ok": False, "error": "The database is unavailable right now. Apologise and say the team will follow up."}
            else:
                form.submitted = True
                # no details in the result, so the model has nothing to recite
                result = {"ok": True, "status": outcome, "next": "Ask if they have any questions about the company."}
        await notify({"type": "lead_submitted", "ok": result["ok"], "status": result.get("status"), "error": result.get("error")})
        return result

    async def additional_context(params: FunctionCallParams):
        query = str(params.arguments.get("query", ""))
        start = time.perf_counter()
        try:
            sections = await asyncio.to_thread(retrieve, query)  # off the audio loop
        except Exception as e:  # OpenAI or Pinecone down: the call carries on
            logger.error(f"[kb] search failed: {type(e).__name__}: {e}")
            sections = []
        logger.info(f"[latency] retrieval {timing('retrieval', start)}")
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
        if not form.missing() and not form.submitted and not save_failed:
            return {"ok": False, "error": "The details are not saved yet. Call submit_details first."}
        closing = TTSSpeakFrame(LINES[form.language]["closing_saved" if form.submitted else "closing_unsaved"])
        closing.interruptible = False  # the caller hears the whole goodbye
        await params.llm.push_frame(closing)
        await params.llm.push_frame(EndWorkerFrame(reason="end_call"))  # ends after the goodbye has played
        form.ended = True
        return {"ok": True, "ended": True}

    register("switch_language", switch_language)
    register("get_additional_context", additional_context)
    # Don't let a barge-in cancel the database write or the goodbye halfway.
    register("submit_details", submit, cancel_on_interruption=False)
    register("end_call", end_call, cancel_on_interruption=False)
