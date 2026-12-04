"""Checks for src_leadagent. No framework needed.

    python -m tests.test_leadagent          PAN rules and pieces, languages, PAN timing, hang-up
    python -m tests.test_leadagent --live   + ingest and policy search (needs OPENAI_API_KEY and PINECONE_API_KEY)
"""

import asyncio
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    EndWorkerFrame,
    Frame,
    ManuallySwitchServiceFrame,
    TextFrame,
    TTSSpeakFrame,
    UninterruptibleFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.filters.identity_filter import IdentityFilter
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.tests.utils import run_test

from src_leadagent.agent import validators as v
from src_leadagent.agent.lead_form import FIELDS, LeadForm
from src_leadagent.agent.pan import set_pan_mode, validate_pan
from src_leadagent.agent.tools import register_tools
from src_leadagent.config import settings
from src_leadagent.prompts.lines import LINES
from src_leadagent.logs import mask_pan
from src_leadagent.pipeline.event_logger import EventLogger


def pan_rules():
    for spoken in ("ABCPE1234F", "a b c p e 1 2 3 4 f", "A for Apple, B for Ball, C as in Cat, P, E, one two three four F",
                   "A-B-C-P-E-1-2-3-4-F."):
        assert validate_pan(spoken) == "ABCPE1234F", spoken
    assert validate_pan("A B C P E double one two two F") == "ABCPE1122F"
    for bad in ("ABCCE1234F", "ABCPE123F", "ABCPE12345", "AB1PE1234F", "ABCPE1234FF", ""):
        try:
            validate_pan(bad)
        except v.ValidationError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    form = LeadForm()
    assert FIELDS[-1] == "pan" and "pan" in form.missing()
    assert form.set("pan", "ABCCE1234F")["ok"] is False and form.pan is None
    assert form.set("pan", "abcpe1234f")["ok"] and form.pan == "ABCPE1234F"


async def pan_pieces():
    """PAN given in pieces, and the language switch, through the real tool handlers."""
    tools, pushed, results, switched = {}, [], [], []
    voices = {"en": FrameProcessor(), "hi": FrameProcessor()}

    async def push(frame, *a):
        if isinstance(frame, TTSSpeakFrame):
            pushed.append(frame.text)
        elif isinstance(frame, ManuallySwitchServiceFrame):
            assert isinstance(frame, UninterruptibleFrame)
            switched.append(frame.service)

    async def callback(result, properties=None):
        results.append((result, properties))

    prompts = []

    async def queue(frame):
        prompts.append(frame.delta.system_instruction)

    llm = SimpleNamespace(register_function=lambda name, fn, **kw: tools.__setitem__(name, fn),
                          push_frame=push, queue_frame=queue)
    form = LeadForm()
    register_tools(llm, form, "test", voices=voices)

    async def say(value, tool="save_pan", key="value"):
        pushed.clear()
        await tools[tool](SimpleNamespace(llm=llm, arguments={key: value}, result_callback=callback))
        result, properties = results[-1]
        assert bool(pushed) == bool(properties and properties.run_llm is False), (value, pushed)
        return pushed[0] if pushed else None

    assert await say("ABCPM") == ("You have given 5 of the 10 characters: A B C P M. "
                                  "Please tell me the remaining 5.")
    assert "6 of the 10" in await say("1") and form.pan is None
    assert await say("234F") == "Your PAN is A B C P M 1 2 3 4 F. Is that right?" and form.pan == "ABCPM1234F" and form.pan_part == ""
    assert await say("restart") == LINES["en"]["pan_restart"] and form.pan is None
    await say("ABCPM")
    assert (await say("A B C P M 1 2 3 4 F")).startswith("Your PAN is") and form.pan == "ABCPM1234F"  # said again in full
    await say("ABCPM")  # a correction after a saved PAN starts over
    assert form.pan is None and await say("ABCPM12") and form.pan_part == "ABCPM12"  # repeated from the start
    assert await say("34567") == LINES["en"]["pan_wrong"] and form.pan_part == ""  # too long
    assert await say("ABCCE1234F") == LINES["en"]["pan_wrong"] and form.pan is None
    assert await say("लेकिन") is None and not results[-1][0]["ok"]

    assert await say("hi", "switch_language", "language") is None and form.language == "hi"
    assert (await say("ए बी") is None) and form.pan_part == ""
    assert "बाकी 5" in await say("ABCPM")
    assert await say("एक दो तीन चार") and form.pan_part == "ABCPM1234"
    assert (await say("F")).startswith("आपका PAN है: A B C P M")
    assert form.pan == "ABCPM1234F"
    await say("en", "switch_language", "language")
    assert form.language == "en"
    assert ["NOW IN HINDI" in p for p in prompts] == [True, False]
    assert switched == [voices["hi"], voices["en"]]
    await say("fr", "switch_language", "language")
    assert form.language == "en" and not results[-1][0]["ok"]


async def pan_timing():
    """set_pan_mode, called from the LLM's position, really changes the VAD in the user aggregator."""
    vad = SileroVADAnalyzer()
    user = LLMContextAggregatorPair(LLMContext(), user_params=LLMUserAggregatorParams(vad_analyzer=vad)).user()
    seen = []

    class FakeLLM(FrameProcessor):
        async def process_frame(self, frame: Frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, TextFrame):
                await set_pan_mode(self, frame.text == "on")
                await asyncio.sleep(0.1)
                seen.append(vad.params.stop_secs)
            await self.push_frame(frame, direction)

    await run_test(Pipeline([user, FakeLLM()]), frames_to_send=[TextFrame("on"), TextFrame("off")])
    assert seen == [settings.pan_vad_stop_secs, settings.vad_stop_secs], seen


async def ending():
    """end_call: refuses unsaved complete forms, speaks the goodbye before ending, and every call is timed."""
    tools, pushed, results, timed = {}, [], [], []

    async def push(frame, *a):
        pushed.append(frame)

    async def callback(result, properties=None):
        results.append((result, properties))

    llm = SimpleNamespace(register_function=lambda name, fn, **kw: tools.__setitem__(name, fn), push_frame=push)

    async def call(form):
        pushed.clear()
        register_tools(llm, form, "test", record=lambda key, secs: timed.append(key))
        await tools["end_call"](SimpleNamespace(llm=llm, arguments={}, result_callback=callback))
        return results[-1]

    full = LeadForm(full_name="a", email="a", pincode="a", career_interest="a", date_of_birth="a",
                    years_of_experience=0, pan="a")
    result, _ = await call(full)
    assert not result["ok"] and not pushed and not full.ended
    for form, line in ((LeadForm(), LINES["en"]["closing_unsaved"]),
                       (replace(full, submitted=True, language="hi"), LINES["hi"]["closing_saved"])):
        result, properties = await call(form)
        assert result["ok"] and form.ended and properties.run_llm is False
        assert [type(f) for f in pushed] == [TTSSpeakFrame, EndWorkerFrame]
        assert pushed[0].text == line and pushed[0].interruptible is False
    assert timed == ["tool_end_call"] * 3

    for text in ("pan ABCPE1234F.", "A B C P E 1 2 3 4 F"):
        record = {"message": text}
        mask_pan(record)
        assert "[PAN]" in record["message"] and "1" not in record["message"], record


async def event_log():
    """EventLogger writes each event once, and keeps what was said out of INFO."""
    lines = []
    sink = logger.add(lines.append, level="INFO", format="{message}", filter="src_leadagent.pipeline.event_logger")
    try:
        await run_test(Pipeline([IdentityFilter(), IdentityFilter()]), observers=[EventLogger()],
                       frames_to_send=[TextFrame("x"), TTSSpeakFrame("Your PAN is A B C P M")])
    finally:
        logger.remove(sink)
    assert sum("fixed line queued" in line for line in lines) == 1, lines
    assert not any("A B C P M" in line for line in lines), lines


async def search_filler():
    """Only the policy search speaks a filler, and the LLM still replies afterwards."""
    tools, pushed, results = {}, [], []

    async def push(frame, *a):
        pushed.append(frame)

    async def callback(result, properties=None):
        results.append(properties)

    llm = SimpleNamespace(register_function=lambda name, fn, **kw: tools.__setitem__(name, fn), push_frame=push)
    register_tools(llm, LeadForm(), "test")
    with patch("src_leadagent.agent.tools.call.retrieve", lambda query: ["a policy"]):
        await tools["get_additional_context"](SimpleNamespace(llm=llm, arguments={"query": "leave?"}, result_callback=callback))
    assert [f.text for f in pushed] == [LINES["en"]["filler_search"]] and pushed[0].append_to_context is False
    assert results == [None]


def search():
    from src_leadagent.knowledge import ingest, pack, retrieve
    parts = [f"T{i}\n" + "x" * 160 for i in range(7)]
    chunks = pack(parts)
    assert [s for c in chunks for s in c] == parts  # nothing lost, split or reordered
    assert all(300 <= len("\n\n".join(c)) <= 600 for c in chunks), chunks
    count = ingest()
    assert count == ingest() and count > 30, count  # re-runnable
    for question, heading in [
        ("How many paid leaves do I get?", "Paid leave"), ("What is the notice period?", "Notice period"),
        ("Can I work from home?", "Hybrid work policy"), ("How long is maternity leave?", "Maternity leave"),
        ("When is salary credited?", "Salary date"), ("Is there health insurance?", "Health insurance"),
        ("Why do you need my PAN?", "PAN and income tax"), ("Can I take a second job?", "Moonlighting and second jobs"),
        ("How much is the referral bonus?", "Employee referral programme"),
        ("Where do I collect my laptop?", ("Collecting your laptop", "Laptop and equipment")), ("Which days is the office closed?", "Holiday list"),
    ]:
        got = [s.splitlines()[0] for chunk in retrieve(question) for s in chunk.split("\n\n")]
        assert any(g.startswith(heading) for g in got), (question, got)  # kb/docs titles are longer copies
    print(f"{count} policy chunks searched")


if __name__ == "__main__":
    pan_rules()
    asyncio.run(pan_pieces())
    asyncio.run(pan_timing())
    asyncio.run(ending())
    asyncio.run(event_log())
    asyncio.run(search_filler())
    if "--live" in sys.argv:
        search()
    print("all checks passed")
