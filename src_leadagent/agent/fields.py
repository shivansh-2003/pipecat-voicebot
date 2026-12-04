"""One entry per lead field: what the page shows, what the LLM is told, how the value is checked.

Adding a field also needs: an attribute on LeadForm, the Mongo validator and document
(storage/customers.py), and the prompts.
"""

from collections.abc import Callable
from dataclasses import dataclass

from src_leadagent.agent import validators as v
from src_leadagent.agent.domain import CAREER_CATEGORIES, MAX_AGE, MAX_EXPERIENCE, MIN_AGE, MIN_WORKING_AGE
from src_leadagent.agent.pan import validate_pan


@dataclass(frozen=True)
class Field:
    key: str
    label: str  # shown on the page
    rule: str  # shown on the page
    tool_description: str
    schema: dict  # JSON schema of the tool's "value"
    validate: Callable
    show: Callable | None = None  # stored value -> what the page and the LLM see

    @property
    def tool(self) -> str:
        return f"save_{self.key}"


def _text(description: str) -> dict:
    return {"type": "string", "description": description}


SPECS: dict[str, Field] = {f.key: f for f in (
    Field("full_name", "Full name", "2-60 letters; spaces . - ' allowed; max 5 words",
          "Save the user's full name.",
          _text("Only the person's own name, e.g. 'Priya Sharma'. Never an email, number or place."),
          v.validate_name),
    Field("email", "Email", "one @, valid domain, no '..'; stored lower-case",
          "Save the user's email address.",
          _text("Email written normally, e.g. 'priya.sharma@gmail.com'. Convert spoken 'at' and 'dot'."),
          v.validate_email),
    Field("pincode", "Pincode", "6 digits, cannot start with 0",
          "Save the user's postal pincode.",
          _text("The 6-digit Indian pincode as digits only, e.g. '560034'."),
          v.validate_pincode),
    Field("career_interest", "Career interest", "one of the categories below",
          "Save the user's career interest. Must be one of the offered categories.",
          {"type": "string", "enum": list(CAREER_CATEGORIES), "description": "Category code the user chose."},
          v.validate_career_interest, show=CAREER_CATEGORIES.get),
    Field("date_of_birth", "Date of birth", f"YYYY-MM-DD, real date, age {MIN_AGE}-{MAX_AGE}",
          "Save the user's date of birth.",
          _text("Date of birth as YYYY-MM-DD, e.g. '1998-04-23'."),
          v.validate_dob, show=lambda d: d.isoformat()),
    Field("years_of_experience", "Years of experience",
          f"0-{MAX_EXPERIENCE}, whole or half years, at most age - {MIN_WORKING_AGE}",
          "Save the user's total years of work experience.",
          {"type": "number", "description": "Total years of work experience, whole or half years, e.g. 0, 2, 4.5."},
          v.validate_experience),
    Field("pan", "PAN", "10 characters: 3 letters, P, 1 letter, 4 digits, 1 letter",
          "Add the PAN characters the caller just said. Earlier pieces are remembered for you.",
          _text("ONLY the characters the caller has just said, in English letters and digits, "
                "e.g. 'ABCPM' or '1' or '234F'. Pass number words as spoken ('ek do teen chaar F'): "
                "the tool converts them. Pass 'restart' only if they ask to start again or say it is wrong, "
                "without saying new characters. After a format error, pass their characters. "
                "Never join, fix or fill in characters."),
          validate_pan),
)}
