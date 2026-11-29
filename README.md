# Pipecat voicebot starter

A minimal voice bot you can talk to from your browser:

```
Browser mic ──PCM16 16 kHz──▶ FastAPI /ws ──▶ Pipecat pipeline ──PCM16 24 kHz──▶ Browser speakers
                                              AssemblyAI STT → Ollama (flint) → AssemblyAI TTS
```

| Part | What it uses |
|---|---|
| Speech-to-text | AssemblyAI streaming, model `universal-3-6-pro` |
| LLM | Ollama, model `flint:latest` |
| Text-to-speech | AssemblyAI Streaming TTS, model `assemblyai-tts-1` |
| VAD | Silero (runs locally on CPU) |
| Turn end | Pipecat Smart Turn (default) |

## 1. Prerequisites

- Python 3.10 – 3.13
- [Ollama](https://ollama.com) installed and running
- An AssemblyAI API key (dashboard → API Keys). The same key works for STT and TTS.
- Chrome or Edge recommended (Firefox works too). Use **headphones** so the bot doesn't hear itself.

## 2. Setup

```bash
# unzip, then:
cd pipecat-voicebot-starter

python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows
.venv\Scripts\activate

pip install -r requirements.txt

cp .env.example .env        # Windows: copy .env.example .env
# open .env and paste your ASSEMBLYAI_API_KEY
```

Make sure the Ollama model is available:

```bash
ollama list                 # flint:latest should be listed
ollama serve                # if Ollama isn't already running
```

## 3. Run

```bash
python server.py
```

Open **http://localhost:8000**, click **Connect & talk**, allow the microphone, and speak.

Check that settings loaded: http://localhost:8000/health

## 4. Project layout

```
server.py                         FastAPI: serves the page + /ws WebSocket
static/index.html                 Mic capture, audio playback, live transcript
src/
  config.py                       Reads .env (keys, models, VAD, sample rates)
  bot.py                          Builds and runs the pipeline per connection
  serializers/browser_serializer.py   Browser bytes/JSON <-> Pipecat frames
  services/factory.py             make_stt() / make_llm() / make_tts()
  processors/audio_inspector.py   Prints bytes, ms, volume of audio frames
  processors/ui_events.py         Sends transcripts + status to the page
  handlers/idle.py                Silence nudges, then hang up
  prompts/system_prompt.py        System prompt + greeting
  processors/metrics_recorder.py  Collects TTFB / tokens / usage per call
  storage/schema.py               voicebot-history collection schema + indexes
  storage/mongo.py                Creates the collection, saves each call
src_leadagent/                    Lead agent: form tools, PAN capture, policy search (Pinecone)
                                  English + Hindi; needs OPENAI_API_KEY, CARTESIA_API_KEY and PINECONE_API_KEY in .env
server_leadagent.py               its server, port 8001
kb/docs/                          extra policy docs it searches, with src_leadagent/kb/
tests/test_leadagent.py           python -m tests.test_leadagent [--live]
```

## 5. The WebSocket protocol (what's on the wire)

| Direction | Message type | Content |
|---|---|---|
| Browser → server | binary | Raw PCM, 16-bit LE, mono, 16 kHz. Sent every 20 ms = 320 samples = **640 bytes** |
| Server → browser | binary | Raw PCM, 16-bit LE, mono, 24 kHz (bot voice) |
| Server → browser | text (JSON) | `interrupt`, `user_transcript`, `bot_text`, `status` |

Formula: **bytes = sample_rate × seconds × 2** (16-bit = 2 bytes per sample, mono).

## 6. First experiments

1. **See raw audio frames.** Set `LOG_AUDIO_FRAMES=true` in `.env`, restart, talk. The console prints bytes, ms and an RMS volume bar for your mic frames.
2. **Tune VAD.** Raise `VAD_MIN_VOLUME` to 0.8 and speak softly. Turns stop triggering. Lower `VAD_START_SECS` and short sounds (coughs, "uh") start turns.
3. **Barge-in.** Talk while the bot is speaking. The page shows "interrupted" and playback stops immediately: the server sent `{"type":"interrupt"}` and the browser flushed its queue.
4. **Silence.** Stay quiet. After `USER_IDLE_TIMEOUT` seconds the bot asks "Are you still there?", and hangs up after `MAX_IDLE_NUDGES` nudges.
5. **Change voice.** Set `TTS_VOICE=aai-jane` (or another voice from the AssemblyAI voice library).

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `ASSEMBLYAI_API_KEY is missing` | Create `.env` from `.env.example` and add the key |
| Bot never answers, LLM errors in console | Is `ollama serve` running? Does `ollama list` show `flint:latest`? |
| Bot interrupts itself | Use headphones (speaker audio leaks into the mic) |
| No mic prompt | Open via `http://localhost:8000`. Browsers block the mic on plain `http://` for other hosts |
| Silero / 16 kHz error | Silero only supports 8000 or 16000 Hz input: keep `AUDIO_IN_SAMPLE_RATE=16000` |

## 8. Where we go next (inside `src/`)

- `processors/` – noise filter (`audio_in_filter`), custom VAD logging, recording with `AudioBufferProcessor`
- `turns/` – min-words barge-in, protecting the greeting with mute strategies
- `serializers/` – Exotel / Twilio serializers for real phone calls (8 kHz)
