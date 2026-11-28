"""All settings in one place.

Only secrets are read from the environment / .env file
(ASSEMBLYAI_API_KEY, MONGODB_URI). Everything else is hardcoded here; edit the values below.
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

    # --- Ollama (local LLM) ---
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "flint:latest"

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

    # --- Silence handling ---
    user_idle_timeout: float = 8
    max_idle_nudges: int = 2

    # --- MongoDB (call history) ---
    # Read from the environment because a real URI can contain a password.
    mongodb_uri: str = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    mongodb_db: str = "voicebot"

    # --- Debug ---
    log_audio_frames: bool = False


settings = Settings()
