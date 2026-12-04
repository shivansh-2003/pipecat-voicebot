"""Tools the LLM can call to fill the lead form.

    save_full_name / save_email / save_pincode / save_career_interest /
    save_date_of_birth / save_years_of_experience   -> validate + store one field
    save_pan                                         -> collects the PAN, in pieces if needed, with slower turn detection (agent/pan.py)
    switch_language                                  -> English <-> Hindi, when the caller asks
    submit_details                                   -> final check + write to MongoDB
    get_additional_context                           -> search the company policies (Pinecone)
    end_call                                         -> speak the closing line, then disconnect

Every call is logged with its arguments, result and time: "[tool] <name> ..." (PAN values are never logged).

Each tool returns a small dict. On {"ok": false, "error": ...} the LLM reads
the error to the user and asks again; it never decides validity itself.
"""

from src_leadagent.agent.lead_form import LeadForm
from src_leadagent.agent.tools.call import register_call_tools
from src_leadagent.agent.tools.instrument import Instrument
from src_leadagent.agent.tools.lead import register_lead_tools
from src_leadagent.agent.tools.schemas import build_tools, reference_event

__all__ = ["build_tools", "reference_event", "register_tools"]


async def _no_notify(message: dict):
    pass


def _no_record(key: str, seconds: float):
    pass


def register_tools(llm, form: LeadForm, session_id: str, notify=_no_notify, record=_no_record, voices=None):
    """notify(dict) sends a JSON event to the browser (lead_update / lead_submitted).
    record(key, seconds) collects latencies for the call history.
    voices maps a language to its TTS service in the pipeline's switcher."""
    instrument = Instrument(llm, record)
    register_lead_tools(instrument, form, session_id, notify)
    register_call_tools(instrument, form, voices)
