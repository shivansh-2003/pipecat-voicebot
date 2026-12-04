"""Service factory: one function per AI service.

Later you can make these read a campaign config and return different
providers (Sarvam, Deepgram, Cartesia...) without touching bot.py.
"""

from pipecat.pipeline.service_switcher import ServiceSwitcher
from pipecat.services.assemblyai.tts import AssemblyAITTSService
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transcriptions.language import Language

from src_leadagent.config import settings
from src_leadagent.prompts.system_prompt import build_system_prompt


def make_stt() -> ElevenLabsRealtimeSTTService:
    """ElevenLabs Scribe streaming speech-to-text."""
    # Default commit strategy is manual: Pipecat's VAD + Smart Turn decide when you finished speaking.
    return ElevenLabsRealtimeSTTService(
        api_key=settings.elevenlabs_api_key,
        settings=ElevenLabsRealtimeSTTService.Settings(
            model=settings.stt_model,
            language=Language(settings.stt_language),
            secondary_languages=list(settings.stt_secondary_languages),
        ),
    )


def make_llm() -> OpenAILLMService:
    """OpenAI through the Chat Completions API."""
    return OpenAILLMService(
        api_key=settings.openai_api_key,
        settings=OpenAILLMService.Settings(
            model=settings.llm_model,
            system_instruction=build_system_prompt(),  # built per call: includes today's date
            extra={"reasoning_effort": settings.llm_reasoning_effort},
        ),
    )


def make_english_tts() -> AssemblyAITTSService:
    """AssemblyAI streaming text-to-speech."""
    tts_settings = AssemblyAITTSService.Settings(model=settings.tts_model)
    if settings.tts_voice:
        tts_settings = AssemblyAITTSService.Settings(
            model=settings.tts_model, voice=settings.tts_voice
        )
    return AssemblyAITTSService(api_key=settings.assemblyai_api_key, settings=tts_settings)


def make_hindi_tts() -> CartesiaTTSService:
    """Cartesia streaming text-to-speech, used only while the call is in Hindi."""
    return CartesiaTTSService(
        api_key=settings.cartesia_api_key,
        settings=CartesiaTTSService.Settings(
            model=settings.cartesia_model, voice=settings.cartesia_voice_id, language=Language.HI),
    )


def make_tts() -> tuple[ServiceSwitcher, dict]:
    """The pipeline's TTS step and its voice per language. The first one (English) starts active."""
    voices = {"en": make_english_tts(), "hi": make_hindi_tts()}
    return ServiceSwitcher(services=list(voices.values())), voices
