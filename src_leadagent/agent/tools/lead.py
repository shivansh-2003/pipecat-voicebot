"""Tools that fill and save the lead form: save_<field> and submit_details."""

import time

from loguru import logger

from pipecat.frames.frames import TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams

from src_leadagent.agent import pan
from src_leadagent.agent.fields import SPECS
from src_leadagent.agent.lead_form import LeadForm
from src_leadagent.agent.tools.instrument import Instrument
from src_leadagent.storage.customers import save_customer


def register_lead_tools(instrument: Instrument, form: LeadForm, session_id: str, notify):
    def make_field_handler(field_name: str):
        async def handler(params: FunctionCallParams):
            value = params.arguments.get("value")
            result = pan.add_pan(form, value) if field_name == "pan" else form.set(field_name, value)
            line = result.pop("line", None)  # for this code, not the LLM
            partial = result.get("have")  # set while the PAN is still incomplete
            # Stays on after save_pan, so a correction can be spelled slowly too.
            await pan.set_pan_mode(params.llm, field_name == "pan" or form.missing()[:1] == ["pan"])
            await notify({
                "type": "lead_update",
                "field": field_name,
                "ok": result["ok"],
                "heard": value,
                "error": result.get("error"),
                "partial": partial,
                "values": form.summary(),
                "missing": form.missing(),
            })
            # Everything about the PAN is said by code: the model can't miscount, and its read-back once took 63 s
            if line:
                text = pan.spoken_line(form, line, partial)
                await params.llm.push_frame(TTSSpeakFrame(text))
                result["spoken"] = text
            return result

        return handler

    for spec in SPECS.values():
        instrument.register(spec.tool, make_field_handler(spec.key))

    async def submit(params: FunctionCallParams):
        error = form.final_check()
        if error:
            result = {"ok": False, "error": error, "still_needed": form.missing()}
        else:
            start = time.perf_counter()
            outcome = await save_customer(form, session_id)
            logger.info(f"[latency] mongo_save {instrument.timing('mongo_save', start)}")
            form.save_failed = outcome is None
            if form.save_failed:
                result = {"ok": False, "error": "The database is unavailable right now. Apologise and say the team will follow up."}
            else:
                form.submitted = True
                # no details in the result, so the model has nothing to recite
                result = {"ok": True, "status": outcome, "next": "Ask if they have any questions about the company."}
        await notify({"type": "lead_submitted", "ok": result["ok"], "status": result.get("status"), "error": result.get("error")})
        return result

    # Don't let a barge-in cancel the database write halfway.
    instrument.register("submit_details", submit, cancel_on_interruption=False)
