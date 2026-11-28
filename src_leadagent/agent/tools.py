"""Tools the LLM can call to fill the lead form.

    save_full_name / save_email / save_pincode / save_career_interest /
    save_date_of_birth / save_years_of_experience   -> validate + store one field
    submit_details                                   -> final check + write to MongoDB

Each tool returns a small dict. On {"ok": false, "error": ...} the LLM reads
the error to the user and asks again; it never decides validity itself.
"""

from loguru import logger

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.services.llm_service import FunctionCallParams

from src_leadagent.agent import validators as v
from src_leadagent.agent.lead_form import FIELDS, LeadForm
from src_leadagent.agent.validators import CAREER_CATEGORIES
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
}


def build_tools() -> ToolsSchema:
    schemas = [
        FunctionSchema(name=tool, description=desc, properties={"value": prop}, required=["value"])
        for tool, (_, prop, desc) in _FIELD_TOOLS.items()
    ]
    schemas.append(
        FunctionSchema(
            name="submit_details",
            description="Save all collected details. Call ONLY after reading every detail back and the user said yes.",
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
}

RULES = {
    "full_name": "2-60 letters; spaces . - ' allowed; max 5 words",
    "email": "one @, valid domain, no '..'; stored lower-case",
    "pincode": "6 digits, cannot start with 0",
    "career_interest": "one of the categories below",
    "date_of_birth": f"YYYY-MM-DD, real date, age {v.MIN_AGE}-{v.MAX_AGE}",
    "years_of_experience": f"0-{v.MAX_EXPERIENCE}, whole or half years, at most age - {v.MIN_WORKING_AGE}",
}


def reference_event() -> dict:
    """Sent once on connect so the page can draw the form, categories and rules."""
    return {
        "type": "lead_reference",
        "fields": [{"key": k, "label": FIELD_LABELS[k], "rule": RULES[k]} for k in FIELDS],
        "categories": list(CAREER_CATEGORIES.values()),
    }


async def _no_notify(message: dict):
    pass


def register_tools(llm, form: LeadForm, session_id: str, notify=_no_notify):
    """notify(dict) sends a JSON event to the browser (lead_update / lead_submitted)."""
    def make_field_handler(tool: str, field_name: str):
        async def handler(params: FunctionCallParams):
            result = form.set(field_name, params.arguments.get("value"))
            logger.info(f"[lead] {tool}({params.arguments.get('value')!r}) -> {result}")
            await notify({
                "type": "lead_update",
                "field": field_name,
                "ok": result["ok"],
                "heard": params.arguments.get("value"),
                "error": result.get("error"),
                "values": form.summary(),
                "missing": form.missing(),
            })
            await params.result_callback(result)

        return handler

    for tool, (field_name, _, _) in _FIELD_TOOLS.items():
        llm.register_function(tool, make_field_handler(tool, field_name))

    async def submit(params: FunctionCallParams):
        error = form.final_check()
        if error:
            result = {"ok": False, "error": error, "still_needed": form.missing()}
        else:
            outcome = await save_customer(form, session_id)
            if outcome is None:
                result = {"ok": False, "error": "The database is unavailable right now. Apologise and say the team will follow up."}
            else:
                form.submitted = True
                result = {"ok": True, "status": outcome, "saved": form.summary()}
        logger.info(f"[lead] submit_details -> {result}")
        await notify({"type": "lead_submitted", "ok": result["ok"], "status": result.get("status"), "error": result.get("error")})
        await params.result_callback(result)

    # Don't let a barge-in cancel the database write halfway.
    llm.register_function("submit_details", submit, cancel_on_interruption=False)
