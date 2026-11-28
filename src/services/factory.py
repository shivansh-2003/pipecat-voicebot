"""Service factory: one function per AI service.

Later you can make these read a campaign config and return different
providers (Sarvam, Deepgram, Cartesia...) without touching bot.py.
"""

from pipecat.services.assemblyai.stt import AssemblyAISTTService
from pipecat.services.assemblyai.tts import AssemblyAITTSService
from pipecat.services.ollama.llm import OLLamaLLMService

from src.config import settings
from src.prompts.system_prompt import SYSTEM_PROMPT


def make_stt() -> AssemblyAISTTService:
    """AssemblyAI streaming speech-to-text (Universal-3 Pro)."""
    return AssemblyAISTTService(
        api_key=settings.assemblyai_api_key,
        settings=AssemblyAISTTService.Settings(model=settings.stt_model),
        # True (default) = Pipecat's VAD + Smart Turn decide when you finished
        # speaking. AssemblyAI just returns transcripts fast.
        vad_force_turn_endpoint=True,
    )


def make_llm() -> OLLamaLLMService:
    """Local LLM through Ollama's OpenAI-compatible API."""
    return OLLamaLLMService(
        base_url=settings.ollama_base_url,
        settings=OLLamaLLMService.Settings(
            model=settings.ollama_model,
            system_instruction=SYSTEM_PROMPT,
            temperature=0.6,
        ),
    )


def make_tts() -> AssemblyAITTSService:
    """AssemblyAI streaming text-to-speech."""
    tts_settings = AssemblyAITTSService.Settings(model=settings.tts_model)
    if settings.tts_voice:
        tts_settings = AssemblyAITTSService.Settings(
            model=settings.tts_model, voice=settings.tts_voice
        )
    return AssemblyAITTSService(api_key=settings.assemblyai_api_key, settings=tts_settings)
