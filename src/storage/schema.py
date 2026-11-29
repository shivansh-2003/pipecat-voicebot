"""Schema for the `voicebot-history` MongoDB collection.

One document = one browser call (one WebSocket session).

{
  "session_id":   "3f2c...",                       # uuid4, unique
  "status":       "active" | "completed",
  "end_reason":   "client_disconnected" | "idle_hangup" | "error" | null,
  "error":        "Traceback text..." | null,
  "started_at":   ISODate,
  "ended_at":     ISODate | null,
  "duration_secs": 42.7 | null,

  "config": {                                      # what this call ran with
    "stt_model": "universal-3-6-pro", "llm_model": "flint:latest",
    "tts_model": "assemblyai-tts-1",  "tts_voice": "",
    "audio_in_sample_rate": 16000,    "audio_out_sample_rate": 24000,
    "vad": {"confidence": 0.7, "start_secs": 0.2, "stop_secs": 0.2, "min_volume": 0.6}
  },

  "messages": [                                    # chat history, appended live
    {"role": "user",      "content": "hello",  "timestamp": ISODate, "interrupted": false},
    {"role": "assistant", "content": "Hi! ...", "timestamp": ISODate, "interrupted": true}
  ],

  "metrics": {                                     # written when the call ends
    "user_turns": 3, "bot_turns": 4, "interruptions": 1, "idle_nudges": 0,
    "latency": {                                   # seconds, per service
      "stt_ttfb": {"count": 3, "avg": 0.21, "min": 0.18, "max": 0.25},
      "llm_ttfb": {...}, "tts_ttfb": {...}
    },
    "llm_tokens": {"prompt": 812, "completion": 96, "total": 908},
    "stt_audio_secs": 41.3,
    "tts_characters": 214
  }
}
"""

from pymongo import ASCENDING, DESCENDING, IndexModel

COLLECTION_NAME = "voicebot-history"

_STATS = {
    "bsonType": "object",
    "required": ["count", "avg", "min", "max"],
    "properties": {
        "count": {"bsonType": "int", "minimum": 0},
        "avg": {"bsonType": "double"},
        "min": {"bsonType": "double"},
        "max": {"bsonType": "double"},
    },
}

_NUM = {"bsonType": ["double", "int", "long"]}
_COUNT = {"bsonType": ["int", "long"], "minimum": 0}

VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["session_id", "status", "started_at", "config", "messages"],
        "properties": {
            "session_id": {"bsonType": "string"},
            "status": {"enum": ["active", "completed"]},
            "end_reason": {"enum": ["client_disconnected", "idle_hangup", "bot_hangup", "error", None]},
            "error": {"bsonType": ["string", "null"]},
            "started_at": {"bsonType": "date"},
            "ended_at": {"bsonType": ["date", "null"]},
            "duration_secs": {"bsonType": ["double", "null"]},
            "config": {
                "bsonType": "object",
                "required": ["stt_model", "llm_model", "tts_model"],
                "properties": {
                    "stt_model": {"bsonType": "string"},
                    "llm_model": {"bsonType": "string"},
                    "tts_model": {"bsonType": "string"},
                    "tts_voice": {"bsonType": "string"},
                    "audio_in_sample_rate": {"bsonType": "int"},
                    "audio_out_sample_rate": {"bsonType": "int"},
                    "vad": {"bsonType": "object"},
                },
            },
            "messages": {
                "bsonType": "array",
                "items": {
                    "bsonType": "object",
                    "required": ["role", "content", "timestamp"],
                    "properties": {
                        "role": {"enum": ["user", "assistant"]},
                        "content": {"bsonType": "string"},
                        "timestamp": {"bsonType": "date"},
                        "interrupted": {"bsonType": "bool"},
                    },
                },
            },
            "metrics": {
                "bsonType": "object",
                "properties": {
                    "user_turns": _COUNT,
                    "bot_turns": _COUNT,
                    "interruptions": _COUNT,
                    "idle_nudges": _COUNT,
                    "latency": {"bsonType": "object", "additionalProperties": _STATS},
                    "llm_tokens": {
                        "bsonType": "object",
                        "properties": {"prompt": _COUNT, "completion": _COUNT, "total": _COUNT},
                    },
                    "stt_audio_secs": _NUM,
                    "tts_characters": _COUNT,
                },
            },
        },
    }
}

INDEXES = [
    IndexModel([("session_id", ASCENDING)], unique=True, name="session_id_unique"),
    IndexModel([("started_at", DESCENDING)], name="started_at_desc"),
    IndexModel([("status", ASCENDING), ("started_at", DESCENDING)], name="status_started_at"),
]
