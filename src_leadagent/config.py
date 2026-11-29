"""All settings in one place.

Only secrets are read from the environment / .env file
(ASSEMBLYAI_API_KEY, CARTESIA_API_KEY, OPENAI_API_KEY,
PINECONE_API_KEY, MONGODB_URI). Everything else is hardcoded here; edit the values below.
Every other module imports `settings`.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    # --- AssemblyAI (used for BOTH speech-to-text and text-to-speech) ---
    # Secret: the only value taken from the environment.
    assemblyai_api_key: str = os.getenv("ASSEMBLYAI_API_KEY", "")
    stt_model: str = "universal-3-6-pro"
    tts_model: str = "assemblyai-tts-1"
    # Empty = AssemblyAI default voice (Audrey). Try a library slug like "aai-jane".
    tts_voice: str = ""
    stt_languages: tuple[str, ...] = ("en", "hi")  # what callers may speak

    # --- Cartesia: text-to-speech while the call is in Hindi (AssemblyAI has no Hindi voice) ---
    cartesia_api_key: str = os.getenv("CARTESIA_API_KEY", "")
    cartesia_model: str = "sonic-3.6"
    cartesia_voice_id: str = "0f14d8cb-f039-41fe-a813-a9b4bee7eed8"  # Meera - Bright Companion

    # --- OpenAI (LLM) ---
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    llm_model: str = "gpt-6-luna"
    # Chat Completions only allows tool calls for this model with "none". Also the fastest setting.
    llm_reasoning_effort: str = "none"
    cartesia_api_key: str = os.getenv("CARTESIA_API_KEY", "")

    # --- Audio: sample rates on the browser <-> server WebSocket ---
    # Browser mic is captured at 16 kHz; bot audio is sent to the browser at 24 kHz.
    # Keep these in sync with SAMPLE_RATE_IN / SAMPLE_RATE_OUT in static/index.html.
    audio_in_sample_rate: int = 16000
    audio_out_sample_rate: int = 24000

    # --- VAD (Silero) ---
    vad_confidence: float = 0.7
    vad_start_secs: float = 0.2
    vad_stop_secs: float = 0.2
    vad_min_volume: float = 0.6

    # --- Company policy search (get_additional_context) ---
    pinecone_api_key: str = os.getenv("PINECONE_API_KEY", "")
    # the index must embed its chunk_text field itself, with text-embedding-3-small (cosine)
    pinecone_index: str = "voice"
    # ingest() deletes whatever else is in this namespace, so keep it for the policies only
    pinecone_namespace: str = "leadagent-policies"
    kb_dirs: tuple[str, ...] = ("src_leadagent/kb", "kb/docs")  # every .md inside, from the project root
    # closing_scripts is call dialogue; privacy promises the PAN is never read back, but this bot reads it back
    kb_skip: tuple[str, ...] = ("closing_scripts.md", "privacy.md")
    # characters per chunk; neighbouring `##` sections are joined to reach them (run ingest after a change)
    chunk_min_chars: int = 300
    chunk_target_chars: int = 400
    chunk_max_chars: int = 600
    policy_top_k: int = 5  # the kb folders overlap, so copies of a section take slots
    # cosine; only drops clearly unrelated text, the LLM judges the rest.
    # ponytail: a first guess for text-embedding-3-small; tune it with `python -m tests.test_leadagent --live`
    policy_max_distance: float = 0.7

    # --- PAN step: callers spell it slowly ---
    pan_vad_stop_secs: float = 1.5  # silence that ends a turn (normal: vad_stop_secs)
    pan_idle_timeout: float = 20  # silence before "Are you still there?" (normal: user_idle_timeout)

    # --- Silence handling ---
    user_idle_timeout: float = 8
    max_idle_nudges: int = 2

    # --- MongoDB (call history) ---
    # Read from the environment because a real URI can contain a password.
    mongodb_uri: str = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    mongodb_db: str = "voicebot"

    # --- Log files (the console is unchanged) ---
    log_file: str = "logs/leadagent.log"  # relative to the project root
    log_level: str = "INFO"  # DEBUG also writes full transcripts, including the PAN
    log_rotation: str = "00:00"  # new file daily
    log_retention: str = "7 days"

    # --- Debug ---
    log_audio_frames: bool = False


settings = Settings()


# Fixed lines, spoken word for word. The call starts in "en"; the switch_language tool changes it.
LINES = {
    "en": {
        "closing_saved": "Thank you for registering. Our team will reach out to you by email. Goodbye!",
        "closing_unsaved": "Thanks for your time. Goodbye!",
        "still_there": "Are you still there?",
        "idle_goodbye": "Okay, I'll hang up now. Goodbye!",
        "pan_partial": "You have given {n} of the 10 characters: {have}. Please tell me the remaining {left}.",
        "pan_confirm": "Your PAN is {have}. Is that right?",
        "pan_wrong": "Your PAN format is wrong. Please spell it again from the start.",
        "pan_restart": "Okay, please spell your PAN again from the start.",
    },
    "hi": {
        "closing_saved": "रजिस्टर करने के लिए धन्यवाद। हमारी टीम आपसे ईमेल पर संपर्क करेगी। नमस्ते!",
        "closing_unsaved": "आपके समय के लिए धन्यवाद। नमस्ते!",
        "still_there": "क्या आप सुन रहे हैं?",
        "idle_goodbye": "ठीक है, मैं अब कॉल बंद कर रही हूँ। नमस्ते!",
        "pan_partial": "आपने 10 में से {n} characters बताए हैं: {have}। कृपया बाकी {left} characters बताइए।",
        "pan_confirm": "आपका PAN है: {have}। क्या यह सही है?",
        "pan_wrong": "आपका PAN format गलत है। कृपया शुरू से दोबारा बोलिए।",
        "pan_restart": "ठीक है, कृपया अपना PAN शुरू से दोबारा बोलिए।",
    },
}
