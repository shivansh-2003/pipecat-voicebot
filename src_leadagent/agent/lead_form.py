"""LeadForm: the state of ONE call's lead, filled field by field through tools.

The LLM never writes to MongoDB directly. It calls save_<field> tools; each one
runs a strict validator here. Only submit_details() writes to customer_details,
and only when every field is present and the cross-field rules pass.
"""

from dataclasses import dataclass, field
from datetime import date

from src_leadagent.agent import validators as v

FIELDS = ["full_name", "email", "pincode", "career_interest", "date_of_birth", "years_of_experience", "pan"]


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
    language: str = "en"  # a key of config.LINES
    submitted: bool = False
    ended: bool = False  # the bot hung up through end_call
    attempts: dict[str, int] = field(default_factory=dict)  # failed tries per field

    def missing(self) -> list[str]:
        return [f for f in FIELDS if getattr(self, f) is None]

    def add_pan(self, raw) -> dict:
        """The caller may give the PAN in pieces: keep them until there are ten, then check the format."""
        if str(raw).strip().lower() == "restart":
            self.pan, self.pan_part, self.submitted = None, "", False
            return {"ok": True, "field": "pan", "complete": False, "have": ""}
        chunk = v.despell(str(raw))
        if not chunk or not chunk.isascii():
            return {"ok": False, "field": "pan", "error": "I didn't catch those characters. Please say them again."}
        # ponytail: a piece that begins with everything held so far counts as "said again from the start"
        whole = chunk if self.pan_part and chunk.startswith(self.pan_part) else self.pan_part + chunk
        self.pan, self.submitted = None, False
        if len(whole) < 10:
            self.pan_part = whole
            return {"ok": True, "field": "pan", "complete": False, "have": whole}
        self.pan_part = ""
        result = self.set("pan", whole)
        if not result["ok"]:
            result["error"] = "Your PAN format is wrong."
        return result

    def set(self, name: str, raw) -> dict:
        """Validate and store one field. Returns the tool result for the LLM."""
        try:
            if name == "full_name":
                value = v.validate_name(raw)
            elif name == "email":
                value = v.validate_email(raw)
            elif name == "pincode":
                value = v.validate_pincode(raw)
            elif name == "career_interest":
                value = v.validate_career_interest(raw)
            elif name == "date_of_birth":
                value = v.validate_dob(raw)
                if self.years_of_experience is not None:
                    v.check_experience_vs_age(self.years_of_experience, value)
            elif name == "years_of_experience":
                value = v.validate_experience(raw)
                if self.date_of_birth is not None:
                    v.check_experience_vs_age(value, self.date_of_birth)
            elif name == "pan":
                value = v.validate_pan(raw)
            else:
                return {"ok": False, "error": f"Unknown field {name}."}
        except v.ValidationError as e:
            self.attempts[name] = self.attempts.get(name, 0) + 1
            return {"ok": False, "field": name, "error": str(e), "failed_attempts": self.attempts[name]}

        setattr(self, name, value)
        self.submitted = False  # any change needs a fresh confirmation + submit
        return {"ok": True, "field": name, "saved_value": self.display(name), "still_needed": self.missing()}

    def display(self, name: str):
        value = getattr(self, name)
        if name == "career_interest" and value:
            return v.CAREER_CATEGORIES[value]
        if name == "date_of_birth" and value:
            return value.isoformat()
        return value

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
