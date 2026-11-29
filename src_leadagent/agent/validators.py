"""Strict validation for every lead field.

Each validator takes the raw value the LLM passed to a tool and returns the
clean value, or raises ValidationError with a short message the bot can say
out loud. No validator trusts the LLM: it re-checks types, formats and ranges.
"""

import math
import re
from datetime import date, datetime


class ValidationError(ValueError):
    pass


# ---------------- career categories (the bot offers exactly these) ----------------
CAREER_CATEGORIES: dict[str, str] = {
    "software_engineering": "Software Engineering",
    "data_science_ai": "Data Science and AI",
    "product_management": "Product Management",
    "ui_ux_design": "UI UX Design",
    "digital_marketing": "Digital Marketing",
    "sales_business_development": "Sales and Business Development",
    "finance_accounting": "Finance and Accounting",
    "human_resources": "Human Resources",
}

# ---------------- limits ----------------
MIN_AGE = 18
MAX_AGE = 65
MIN_WORKING_AGE = 16  # experience can't start before this age
MAX_EXPERIENCE = 50


def today() -> date:
    return date.today()


def age_on(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


# ---------------- name ----------------
_NAME_PUNCT = set(" .'-")
# Words that mean an email (or a number) was spoken, not a name.
_NOT_NAME_WORDS = {
    "dot", "at", "gmail", "yahoo", "hotmail", "outlook", "com", "email", "underscore",
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred",
}


def validate_name(raw) -> str:
    if not isinstance(raw, str):
        raise ValidationError("The name must be text.")
    name = re.sub(r"\s+", " ", raw).strip()
    if not 2 <= len(name) <= 60:
        raise ValidationError("The name must be between 2 and 60 characters.")
    if any(not (c.isalpha() or c in _NAME_PUNCT) for c in name):
        raise ValidationError("The name can only contain letters, spaces, dots, hyphens and apostrophes.")
    if not name[0].isalpha() or re.search(r"[ .'-]{2,}", name.replace(". ", ".")):
        raise ValidationError("That doesn't look like a valid name.")
    if _NOT_NAME_WORDS & set(name.lower().replace(".", " ").split()):
        raise ValidationError("That sounds like an email or a number, not a name. What is your full name?")
    if len(name.split()) > 5:
        raise ValidationError("That's too many words for a name. Please say just your full name.")
    if sum(c.isalpha() for c in name) < 2:
        raise ValidationError("The name needs at least two letters.")
    return " ".join(part[:1].upper() + part[1:] for part in name.split(" "))


# ---------------- email ----------------
_EMAIL_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9])?"  # local part, 1-64 chars
    r"@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"  # domain labels
    r"[a-z]{2,24}$"  # top-level domain
)


def validate_email(raw) -> str:
    if not isinstance(raw, str):
        raise ValidationError("The email must be text.")
    email = raw.strip().lower()
    # spoken forms that STT sometimes leaves in: "john dot doe at gmail dot com"
    email = re.sub(r"\s+(?:at|at the rate)\s+", "@", email)
    email = re.sub(r"\s+dot\s+", ".", email)
    email = email.replace(" ", "")
    if len(email) > 254 or email.count("@") != 1:
        raise ValidationError("The email needs exactly one at sign.")
    if ".." in email or not _EMAIL_RE.match(email):
        raise ValidationError("That email address isn't valid. Please say it again, slowly.")
    return email


# ---------------- pincode (India, 6 digits) ----------------
def validate_pincode(raw) -> str:
    pin = re.sub(r"[\s-]", "", str(raw))
    if not re.fullmatch(r"[1-9][0-9]{5}", pin):
        raise ValidationError("A pincode must be exactly six digits and cannot start with zero.")
    return pin


# ---------------- PAN (personal) ----------------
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


# ---------------- career interest ----------------
def validate_career_interest(raw) -> str:
    """Returns the category code. Accepts the code or the spoken label."""
    if not isinstance(raw, str):
        raise ValidationError("Please pick one of the career categories.")
    key = re.sub(r"[^a-z]+", "_", raw.lower()).strip("_")
    if key in CAREER_CATEGORIES:
        return key
    for code, label in CAREER_CATEGORIES.items():
        if key == re.sub(r"[^a-z]+", "_", label.lower()).strip("_"):
            return code
    options = ", ".join(CAREER_CATEGORIES.values())
    raise ValidationError(f"That isn't one of the categories. The options are: {options}.")


# ---------------- date of birth ----------------
def validate_dob(raw) -> date:
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
        raise ValidationError("The date of birth must be in year-month-day format, like 1998-04-23.")
    try:
        dob = datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError("That date doesn't exist on the calendar.") from None
    now = today()
    if dob >= now:
        raise ValidationError("The date of birth must be in the past.")
    if dob.year < 1900:
        raise ValidationError("The year of birth must be 1900 or later.")
    age = age_on(dob, now)
    if age < MIN_AGE:
        raise ValidationError(f"You must be at least {MIN_AGE} years old to register.")
    if age > MAX_AGE:
        raise ValidationError(f"We can only register people aged {MAX_AGE} or younger.")
    return dob


# ---------------- years of experience ----------------
def validate_experience(raw) -> float:
    if isinstance(raw, bool):
        raise ValidationError("Years of experience must be a number.")
    try:
        years = float(raw)
    except (TypeError, ValueError):
        raise ValidationError("Years of experience must be a number.") from None
    if math.isnan(years) or math.isinf(years):
        raise ValidationError("Years of experience must be a number.")
    if years < 0:
        raise ValidationError("Years of experience can't be negative.")
    if years > MAX_EXPERIENCE:
        raise ValidationError(f"Years of experience can't be more than {MAX_EXPERIENCE}.")
    if (years * 2) != int(years * 2):
        raise ValidationError("Please give experience in whole or half years, like 3 or 3.5.")
    return years


def check_experience_vs_age(years: float, dob: date) -> None:
    """Cross-field rule: nobody starts working before MIN_WORKING_AGE."""
    max_years = age_on(dob, today()) - MIN_WORKING_AGE
    if years > max_years:
        raise ValidationError(
            f"{years:g} years of experience doesn't fit a date of birth of {dob.isoformat()}. "
            f"At that age the maximum is {max(max_years, 0)} years. Which one should I correct?"
        )
