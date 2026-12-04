"""LeadForm: the state of ONE call's lead, filled field by field through tools.

The LLM never writes to MongoDB directly. It calls save_<field> tools; each one
runs a strict validator here. Only submit_details() writes to customer_details,
and only when every field is present and the cross-field rules pass.
"""

from dataclasses import dataclass, field
from datetime import date

from src_leadagent.agent import validators as v
from src_leadagent.agent.fields import SPECS

FIELDS = list(SPECS)  # in the order they are asked


@dataclass
class LeadForm:
    full_name: str | None = None
    email: str | None = None
    pincode: str | None = None
    career_interest: str | None = None  # category code
    date_of_birth: date | None = None
    years_of_experience: float | None = None
    pan: str | None = None
    pan_part: str = ""  # PAN characters given so far, while there are fewer than ten
    language: str = "en"  # a key of prompts.lines.LINES
    submitted: bool = False
    save_failed: bool = False  # the last database write failed
    ended: bool = False  # the bot hung up through end_call
    attempts: dict[str, int] = field(default_factory=dict)  # failed tries per field

    def missing(self) -> list[str]:
        return [f for f in FIELDS if getattr(self, f) is None]

    def set(self, name: str, raw) -> dict:
        """Validate and store one field. Returns the tool result for the LLM."""
        spec = SPECS.get(name)
        if spec is None:
            return {"ok": False, "error": f"Unknown field {name}."}
        try:
            value = spec.validate(raw)
            if name == "date_of_birth" and self.years_of_experience is not None:
                v.check_experience_vs_age(self.years_of_experience, value)
            if name == "years_of_experience" and self.date_of_birth is not None:
                v.check_experience_vs_age(value, self.date_of_birth)
        except v.ValidationError as e:
            self.attempts[name] = self.attempts.get(name, 0) + 1
            return {"ok": False, "field": name, "error": str(e), "failed_attempts": self.attempts[name]}

        setattr(self, name, value)
        self.submitted = False  # any change needs a fresh confirmation + submit
        return {"ok": True, "field": name, "saved_value": self.display(name), "still_needed": self.missing()}

    def display(self, name: str):
        value = getattr(self, name)
        show = SPECS[name].show
        return show(value) if show and value else value

    def summary(self) -> dict:
        return {f: self.display(f) for f in FIELDS}

    def final_check(self) -> str | None:
        """Re-validate everything right before saving. Returns an error or None."""
        if self.missing():
            return f"Still missing: {', '.join(self.missing())}."
        try:
            v.validate_dob(self.date_of_birth.isoformat())  # age limits, re-checked today
            v.check_experience_vs_age(self.years_of_experience, self.date_of_birth)
        except v.ValidationError as e:
            return str(e)
        return None
