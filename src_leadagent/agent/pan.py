"""Everything about collecting the PAN: despelling, validation, pieces, spoken lines, turn timing.

The log mask for PAN values is separate, in logs.py.
"""

import re

from loguru import logger

from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import UserIdleTimeoutUpdateFrame, VADParamsUpdateFrame
from pipecat.processors.frame_processor import FrameDirection

from src_leadagent.agent.validators import ValidationError
from src_leadagent.config import settings
from src_leadagent.prompts.lines import LINES

_PAN_RE = re.compile(r"[A-Z]{3}P[A-Z][0-9]{4}[A-Z]")  # 3 letters, P, 1 letter, 4 digits, 1 letter


_DIGIT_WORDS = {word: str(n) for words in (
    "zero one two three four five six seven eight nine",
    "shunya ek do teen char paanch chhe saat aath nau",
    "शून्य एक दो तीन चार पांच छह सात आठ नौ",
) for n, word in enumerate(words.split())} | {"oh": "0", "chaar": "4", "panch": "5", "chah": "6", "पाँच": "5", "छः": "6"}
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def despell(text: str) -> str:
    """Spoken characters to a string: 'A for Apple, double four' -> 'A44'."""
    text = re.sub(r"\b([a-z])\s+(?:for|as in)\s+[a-z]+", r"\1", text.lower().translate(_DEVANAGARI_DIGITS))
    out, repeat = "", 1
    # unknown Devanagari words are kept, so they get rejected instead of silently dropped
    for tok in re.findall(r"[a-z0-9]+|[\u0900-\u0963\u0971-\u097f]+", text):
        if tok in ("double", "triple"):
            repeat = 2 if tok == "double" else 3
            continue
        out += _DIGIT_WORDS.get(tok, tok) * repeat
        repeat = 1
    return out.upper()


def validate_pan(raw) -> str:
    pan = despell(str(raw))
    if len(pan) != 10:
        raise ValidationError(f"A PAN has ten characters, but I got {len(pan)}. Please spell it again slowly.")
    if not _PAN_RE.fullmatch(pan):
        if pan[3] != "P":
            raise ValidationError("The fourth letter of a personal PAN must be P.")
        raise ValidationError("A PAN has five letters, then four numbers, then one letter.")
    return pan


def add_pan(form, raw) -> dict:
    """The caller may give the PAN in pieces: keep them in the LeadForm until there are ten, then check the format.

    "line" in the result names the fixed line (a key of LINES) to speak; it is absent if nothing was heard.
    """
    if str(raw).strip().lower() == "restart":
        form.pan, form.pan_part, form.submitted = None, "", False
        return {"ok": True, "field": "pan", "complete": False, "have": "", "line": "pan_restart"}
    chunk = despell(str(raw))
    if not chunk or not chunk.isascii():
        return {"ok": False, "field": "pan", "error": "I didn't catch those characters. Please say them again."}
    # ponytail: a piece that begins with everything held so far counts as "said again from the start"
    whole = chunk if form.pan_part and chunk.startswith(form.pan_part) else form.pan_part + chunk
    form.pan, form.submitted = None, False
    if len(whole) < 10:
        form.pan_part = whole
        return {"ok": True, "field": "pan", "complete": False, "have": whole, "line": "pan_partial"}
    form.pan_part = ""
    result = form.set("pan", whole)
    if result["ok"]:
        return result | {"line": "pan_confirm"}
    return result | {"error": "Your PAN format is wrong.", "line": "pan_wrong"}


def spoken_line(form, line: str, partial: str | None) -> str:
    have = partial or form.pan or ""
    return LINES[form.language][line].format(n=len(partial or ""), have=" ".join(have), left=10 - len(partial or ""))


async def set_pan_mode(llm, on: bool):
    """While the PAN is being spoken, wait through longer pauses before ending the caller's turn."""
    stop = settings.pan_vad_stop_secs if on else settings.vad_stop_secs
    idle = settings.pan_idle_timeout if on else settings.user_idle_timeout
    params = VADParams(confidence=settings.vad_confidence, start_secs=settings.vad_start_secs,
                       stop_secs=stop, min_volume=settings.vad_min_volume)
    logger.debug(f"[lead] PAN turn timing {'on' if on else 'off'}")
    # upstream: the VAD and idle timer live in the user aggregator, just before the LLM
    await llm.push_frame(VADParamsUpdateFrame(params=params), FrameDirection.UPSTREAM)
    await llm.push_frame(UserIdleTimeoutUpdateFrame(timeout=idle), FrameDirection.UPSTREAM)
