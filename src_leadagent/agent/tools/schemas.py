"""What the LLM and the page are told: tool schemas and the form reference."""

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema

from src_leadagent.agent.domain import CAREER_CATEGORIES
from src_leadagent.agent.fields import SPECS
from src_leadagent.prompts.lines import LINES


def build_tools() -> ToolsSchema:
    schemas = [
        FunctionSchema(name=f.tool, description=f.tool_description, properties={"value": f.schema}, required=["value"])
        for f in SPECS.values()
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


def reference_event() -> dict:
    """Sent once on connect so the page can draw the form, categories and rules."""
    return {
        "type": "lead_reference",
        "fields": [{"key": f.key, "label": f.label, "rule": f.rule} for f in SPECS.values()],
        "categories": list(CAREER_CATEGORIES.values()),
    }
