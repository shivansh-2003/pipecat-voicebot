"""The `customer_details` collection: one document per person (unique email).

{
  "email":               "priya.sharma@gmail.com",   # unique key, lower-case
  "full_name":           "Priya Sharma",
  "pincode":             "560034",
  "career_interest":     "data_science_ai",
  "career_interest_label": "Data Science and AI",
  "date_of_birth":       ISODate("1998-04-23"),
  "age_at_submission":   27,
  "years_of_experience": 4.5,
  "pan":                 "ABCPE1234F",
  "session_id":          "3f2c...",                  # links to voicebot-history
  "source":              "voice_lead_agent",
  "created_at":          ISODate, "updated_at": ISODate
}

Saving the same email again updates the person instead of creating a duplicate.

Run once by hand (also runs when server_leadagent.py starts):
    python -m src_leadagent.storage.customers
"""

import asyncio
from datetime import datetime, time, timezone

from loguru import logger
from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.errors import PyMongoError

from src_leadagent.agent import domain
from src_leadagent.agent import validators as v
from src_leadagent.config import settings
from src_leadagent.storage.db import get_db

CUSTOMERS = "customer_details"

VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": [
            "email", "full_name", "pincode", "career_interest", "date_of_birth",
            "years_of_experience", "pan", "source", "created_at", "updated_at",
        ],
        "properties": {
            "email": {"bsonType": "string", "pattern": r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,24}$", "maxLength": 254},
            "full_name": {"bsonType": "string", "minLength": 2, "maxLength": 60},
            "pincode": {"bsonType": "string", "pattern": r"^[1-9][0-9]{5}$"},
            "career_interest": {"enum": list(domain.CAREER_CATEGORIES)},
            "career_interest_label": {"enum": list(domain.CAREER_CATEGORIES.values())},
            "date_of_birth": {"bsonType": "date"},
            "age_at_submission": {"bsonType": "int", "minimum": domain.MIN_AGE, "maximum": domain.MAX_AGE},
            "years_of_experience": {"bsonType": ["double", "int"], "minimum": 0, "maximum": domain.MAX_EXPERIENCE},
            # ponytail: PAN in plain text, encrypt before this leaves local development
            "pan": {"bsonType": "string", "pattern": r"^[A-Z]{3}P[A-Z][0-9]{4}[A-Z]$"},
            "session_id": {"bsonType": "string"},
            "source": {"bsonType": "string"},
            "created_at": {"bsonType": "date"},
            "updated_at": {"bsonType": "date"},
        },
    }
}

INDEXES = [
    IndexModel([("email", ASCENDING)], unique=True, name="email_unique"),
    IndexModel([("created_at", DESCENDING)], name="created_at_desc"),
    IndexModel([("career_interest", ASCENDING), ("pincode", ASCENDING)], name="career_pincode"),
]


def _customers():
    return get_db()[CUSTOMERS]


async def ensure_customers_collection() -> bool:
    try:
        db = _customers().database
        if CUSTOMERS in await db.list_collection_names():
            await db.command("collMod", CUSTOMERS, validator=VALIDATOR, validationLevel="strict")
        else:
            await db.create_collection(CUSTOMERS, validator=VALIDATOR, validationLevel="strict")
        await _customers().create_indexes(INDEXES)
        logger.info(f"MongoDB ready: {settings.mongodb_db}.{CUSTOMERS}")
        return True
    except PyMongoError as e:
        logger.warning(f"MongoDB unavailable, customer details will not be saved: {e}")
        return False


async def save_customer(form, session_id: str) -> str | None:
    """Upsert by email. Returns "created", "updated", or None if the write failed."""
    now = datetime.now(timezone.utc)
    doc = {
        "full_name": form.full_name,
        "pincode": form.pincode,
        "career_interest": form.career_interest,
        "career_interest_label": domain.CAREER_CATEGORIES[form.career_interest],
        "date_of_birth": datetime.combine(form.date_of_birth, time.min, tzinfo=timezone.utc),
        "age_at_submission": v.age_on(form.date_of_birth, v.today()),
        "years_of_experience": float(form.years_of_experience),
        "pan": form.pan,
        "session_id": session_id,
        "source": "voice_lead_agent",
        "updated_at": now,
    }
    try:
        res = await _customers().update_one(
            {"email": form.email},
            {"$set": doc, "$setOnInsert": {"email": form.email, "created_at": now}},
            upsert=True,
        )
    except PyMongoError as e:
        logger.error(f"Saving customer {form.email} failed: {e}")
        return None
    return "created" if res.upserted_id else "updated"


if __name__ == "__main__":
    asyncio.run(ensure_customers_collection())
