"""MongoDB access for call history.

    ensure_collection()  create `voicebot-history` with its schema + indexes (safe to re-run)
    CallRecorder         one per call: inserts the document, appends messages, saves metrics

Run once by hand (also runs automatically when server_leadagent.py starts):
    python -m src_leadagent.storage.mongo

If MongoDB is down the bot keeps working; writes just log a warning.
"""

import asyncio
import uuid
from datetime import datetime, timezone

from loguru import logger
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from src_leadagent.config import settings
from src_leadagent.storage.schema import COLLECTION_NAME, INDEXES, VALIDATOR

_client: AsyncMongoClient | None = None


def get_collection():
    global _client
    if _client is None:
        _client = AsyncMongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=2000, tz_aware=True)
    return _client[settings.mongodb_db][COLLECTION_NAME]


async def ensure_collection() -> bool:
    """Create the collection (or update its validator) and its indexes."""
    try:
        coll = get_collection()
        db = coll.database
        if COLLECTION_NAME in await db.list_collection_names():
            await db.command("collMod", COLLECTION_NAME, validator=VALIDATOR, validationLevel="moderate")
        else:
            await db.create_collection(COLLECTION_NAME, validator=VALIDATOR, validationLevel="moderate")
        await coll.create_indexes(INDEXES)
        logger.info(f"MongoDB ready: {settings.mongodb_db}.{COLLECTION_NAME}")
        return True
    except PyMongoError as e:
        logger.warning(f"MongoDB unavailable, call history will not be saved: {e}")
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(ts: str | None) -> datetime:
    try:
        dt = datetime.fromisoformat(ts) if ts else _now()
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return _now()


class CallRecorder:
    """Collects chat history and metrics for one call and writes them to MongoDB."""

    def __init__(self):
        self.session_id = str(uuid.uuid4())
        self.started_at = _now()
        self._coll = get_collection()
        self.user_turns = 0
        self.bot_turns = 0
        self.interruptions = 0
        self.idle_nudges = 0
        self._latency: dict[str, list[float]] = {}
        self.llm_tokens = {"prompt": 0, "completion": 0, "total": 0}
        self.stt_audio_secs = 0.0
        self.tts_characters = 0

    async def _write(self, op: str, *args, **kwargs):
        try:
            await getattr(self._coll, op)(*args, **kwargs)
        except PyMongoError as e:
            logger.warning(f"MongoDB {op} failed for session {self.session_id}: {e}")

    # ---------- lifecycle ----------
    async def start(self):
        await self._write(
            "insert_one",
            {
                "session_id": self.session_id,
                "status": "active",
                "end_reason": None,
                "error": None,
                "started_at": self.started_at,
                "ended_at": None,
                "duration_secs": None,
                "config": {
                    "agent": "leadagent",
                    "stt_model": settings.stt_model,
                    "llm_model": settings.llm_model,
                    "tts_model": settings.tts_model,
                    "tts_voice": settings.tts_voice,
                    "audio_in_sample_rate": settings.audio_in_sample_rate,
                    "audio_out_sample_rate": settings.audio_out_sample_rate,
                    "vad": {
                        "confidence": settings.vad_confidence,
                        "start_secs": settings.vad_start_secs,
                        "stop_secs": settings.vad_stop_secs,
                        "min_volume": settings.vad_min_volume,
                    },
                },
                "messages": [],
            },
        )
        logger.info(f"Recording call {self.session_id}")

    async def finish(self, end_reason: str, error: str | None = None):
        ended_at = _now()
        await self._write(
            "update_one",
            {"session_id": self.session_id},
            {
                "$set": {
                    "status": "completed",
                    "end_reason": end_reason,
                    "error": error,
                    "ended_at": ended_at,
                    "duration_secs": round((ended_at - self.started_at).total_seconds(), 3),
                    "metrics": self._metrics_doc(),
                }
            },
        )
        logger.info(f"Saved call {self.session_id} ({end_reason})")

    # ---------- chat history ----------
    async def add_message(self, role: str, content: str | None, timestamp: str | None, interrupted: bool = False):
        if not content or not content.strip():
            return
        if role == "user":
            self.user_turns += 1
        else:
            self.bot_turns += 1
            self.interruptions += int(interrupted)
        msg = {"role": role, "content": content.strip(), "timestamp": _parse_ts(timestamp), "interrupted": interrupted}
        await self._write("update_one", {"session_id": self.session_id}, {"$push": {"messages": msg}})

    def attach(self, user_aggregator, assistant_aggregator):
        @user_aggregator.event_handler("on_user_turn_stopped")
        async def _on_user(aggregator, strategy, message):
            await self.add_message("user", message.content, message.timestamp)

        @assistant_aggregator.event_handler("on_assistant_turn_stopped")
        async def _on_bot(aggregator, message):
            await self.add_message("assistant", message.content, message.timestamp, message.interrupted)

        @user_aggregator.event_handler("on_user_turn_idle")
        async def _on_idle(aggregator):
            self.idle_nudges += 1

    # ---------- metrics (fed by MetricsRecorder) ----------
    def add_latency(self, key: str, seconds: float):
        self._latency.setdefault(key, []).append(float(seconds))

    def latency_summary(self) -> dict:
        return {
            k: {"count": len(v), "avg": round(sum(v) / len(v), 4), "min": round(min(v), 4), "max": round(max(v), 4)}
            for k, v in self._latency.items()
            if v
        }

    def _metrics_doc(self) -> dict:
        return {
            "user_turns": self.user_turns,
            "bot_turns": self.bot_turns,
            "interruptions": self.interruptions,
            "idle_nudges": self.idle_nudges,
            "latency": self.latency_summary(),
            "llm_tokens": self.llm_tokens,
            "stt_audio_secs": round(self.stt_audio_secs, 3),
            "tts_characters": self.tts_characters,
        }


if __name__ == "__main__":
    asyncio.run(ensure_collection())
