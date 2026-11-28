# Learning Pipecat through this voicebot

A step-by-step guide to the Pipecat concepts used in this project. Each chapter
explains one idea, then shows exactly where it lives in our code.

| # | Chapter | Files |
|---|---|---|
| 1 | [Frames, processors, pipeline](#chapter-1--frames-processors-pipeline) | `src/bot.py`, `src/processors/audio_inspector.py` |
| 2 | Server and transport | `server.py`, `src/bot.py` |
| 3 | The serializer | `src/serializers/browser_serializer.py` |
| 4 | VAD, turn detection, context aggregators | `src/bot.py` |
| 5 | STT, LLM and TTS services | `src/services/factory.py` |
| 6 | Writing custom processors | `src/processors/` |
| 7 | Interruptions (barge-in) end to end | serializer, aggregators, `static/index.html` |
| 8 | Events and the idle handler | `src/handlers/idle.py` |
| 9 | Worker and runner lifecycle | `src/bot.py` |
| 10 | The browser client | `static/index.html` |

---

## Chapter 1 — Frames, processors, pipeline

Pipecat is built on one idea:

> **Everything is a frame. Processors pass frames down a line.**

Once you understand that sentence, the rest of Pipecat is details.

```mermaid
flowchart LR
    A["Frame"] --> B["Processor 1"]
    B --> C["Processor 2"]
    C --> D["Processor 3"]
    D --> E["..."]
```

### 1.1 Frames: packets of data

A **frame** is a small Python object (a dataclass) that carries one thing:
a chunk of audio, a piece of text, or a signal like "the user started talking".
Nothing in Pipecat talks to anything else directly; it only sends frames.

The frames that flow through our bot:

| Frame | Carries | Created by |
|---|---|---|
| `InputAudioRawFrame` | 20 ms of mic audio (640 bytes at 16 kHz) | transport input |
| `UserStartedSpeakingFrame` | signal: the user began talking | user aggregator (VAD) |
| `UserStoppedSpeakingFrame` | signal: the user's turn ended | user aggregator (turn detection) |
| `InterimTranscriptionFrame` | partial text, e.g. `"what's the wea"` | STT |
| `TranscriptionFrame` | final text, e.g. `"what's the weather"` | STT |
| `LLMTextFrame` | one token from the LLM, e.g. `" sunny"` | LLM |
| `TTSAudioRawFrame` | a chunk of the bot's voice | TTS |
| `TTSTextFrame` | the word the bot is speaking right now | TTS |
| `TTSSpeakFrame` | "say this exact text" (skips the LLM) | our code (greeting, idle nudges) |
| `InterruptionFrame` | stop everything, the user barged in | user aggregator |
| `StartFrame` / `EndFrame` / `CancelFrame` | lifecycle: start, finish cleanly, kill now | worker |

A frame is just data. For example, what the mic produces every 20 ms:

```python
InputAudioRawFrame(
    audio=b"\x12\x00\xf3\xff...",   # 640 bytes of PCM16
    sample_rate=16000,
    num_channels=1,
)
```

#### The three kinds of frame

Pipecat sorts frames into three families, and they behave differently:

```mermaid
flowchart TB
    F["Frame"] --> S["SystemFrame"]
    F --> D["DataFrame"]
    F --> C["ControlFrame"]

    S --> S1["InputAudioRawFrame"]
    S --> S2["InterruptionFrame"]
    S --> S3["UserStartedSpeakingFrame"]
    S --> S4["StartFrame / CancelFrame"]

    D --> D1["TranscriptionFrame"]
    D --> D2["LLMTextFrame"]
    D --> D3["TTSAudioRawFrame"]
    D --> D4["TTSSpeakFrame"]

    C --> C1["EndFrame"]
    C --> C2["LLMFullResponseStartFrame"]
```

| Kind | Handling | Why it matters |
|---|---|---|
| **SystemFrame** | Processed **immediately**, skips the queue | Mic audio and interruptions are never stuck behind slow work. Barge-in feels instant. |
| **DataFrame** | Queued, processed **in order** | Text and audio come out in the right sequence. |
| **ControlFrame** | Queued, in order | An `EndFrame` arrives *after* everything sent before it, so the bot finishes its sentence before hanging up. |

When an interruption happens, every processor **throws away its queued
DataFrames and most ControlFrames** (frames marked uninterruptible, such as
`EndFrame`, are kept). That is how the bot stops mid-sentence: the audio it
was about to play simply never gets sent.

### 1.2 Processors: workers on the line

A **processor** is a class that receives frames, optionally does something with
them, and pushes frames onward. Every processor subclasses `FrameProcessor` and
overrides one method:

```python
from pipecat.frames.frames import Frame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class MyProcessor(FrameProcessor):
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)   # 1. let Pipecat do its bookkeeping

        # 2. look at the frame, maybe act on it
        ...

        await self.push_frame(frame, direction)         # 3. pass it to the next processor
```

The three numbered steps are the whole contract:

1. **`super().process_frame(...)`**: always first. The base class handles
   lifecycle frames such as `StartFrame` and interruptions.
2. **Your logic**: inspect, transform, log, send a message, and so on.
3. **`push_frame(...)`**: hand the frame on. **If you forget this, the frame
   stops here** and everything after you goes silent. There is no error.

#### The simplest real processor in our project

`src/processors/audio_inspector.py` only *watches* audio. It never changes it:

```python
class AudioInspector(FrameProcessor):
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, InputAudioRawFrame):
            # ... compute bytes, duration, RMS volume and log it ...

        # ALWAYS pass the frame on, otherwise the rest of the pipeline never sees it.
        await self.push_frame(frame, direction)
```

Notice that it pushes **every** frame, including the ones it doesn't care about
(`StartFrame`, transcripts, etc.). A processor sits in the middle of the line;
everything has to pass through it.

#### What a processor can do with a frame

```mermaid
flowchart LR
    IN["frame in"] --> P{"Processor"}
    P -->|"pass unchanged"| O1["same frame out<br/>(AudioInspector, UIEventSender)"]
    P -->|"transform"| O2["different frames out<br/>(STT: audio to text)"]
    P -->|"swallow"| O3["nothing out"]
    P -->|"create extra"| O4["original + new frames<br/>(UIEventSender adds JSON messages)"]
```

The AI services are just processors that transform:

| Service | Consumes | Produces |
|---|---|---|
| STT (`AssemblyAISTTService`) | `InputAudioRawFrame` | `InterimTranscriptionFrame`, `TranscriptionFrame` |
| LLM (`OLLamaLLMService`) | context update from the user aggregator | `LLMTextFrame` tokens |
| TTS (`AssemblyAITTSService`) | `LLMTextFrame`, `TTSSpeakFrame` | `TTSAudioRawFrame`, `TTSTextFrame` |

Frames a service doesn't consume are passed straight through. The LLM never
touches audio frames; it just forwards them.

### 1.3 Pipeline: processors in order

A **pipeline** is an ordered list of processors. Pipecat links each one to the
next. Our pipeline is built in `src/bot.py`:

```python
processors = [transport.input()]
if settings.log_audio_frames:
    processors.append(AudioInspector())
processors += [
    stt,
    UIEventSender(transport.output(), watch="user"),
    aggregators.user(),
    llm,
    tts,
    transport.output(),
    UIEventSender(transport.output(), watch="bot"),
    aggregators.assistant(),
]
pipeline = Pipeline(processors)
```

Drawn as a picture:

```mermaid
flowchart TB
    BIN(["Browser mic"]) -->|"PCM bytes"| TI["transport.input()<br/>bytes to InputAudioRawFrame"]
    TI --> AI["AudioInspector<br/>(optional, logs audio)"]
    AI --> STT["stt (AssemblyAI)<br/>audio to TranscriptionFrame"]
    STT --> UIU["UIEventSender (user)<br/>sends transcript + status to page"]
    UIU --> UA["aggregators.user()<br/>VAD + turn end, writes user text to context"]
    UA --> LLM["llm (Ollama)<br/>context to LLMTextFrame tokens"]
    LLM --> TTS["tts (AssemblyAI)<br/>text to TTSAudioRawFrame"]
    TTS --> TO["transport.output()<br/>audio frames to PCM bytes, real-time pacing"]
    TO -->|"PCM bytes"| BOUT(["Browser speakers"])
    TO --> UIB["UIEventSender (bot)<br/>sends spoken words to page"]
    UIB --> AA["aggregators.assistant()<br/>writes bot reply to context"]
```

**Order matters.** Each processor only sees what the processors above it
produced. For example, `UIEventSender(bot)` sits **below** `tts`, so it can
see `TTSTextFrame`. Moved above `tts`, it would never see one, because that
frame doesn't exist yet at that point in the line.

#### Direction: downstream and upstream

Frames normally flow **downstream** (top to bottom). Some flow **upstream**
(bottom to top) to send information back to earlier processors.

```mermaid
flowchart LR
    subgraph Pipeline
      direction TB
      A["transport.input()"] --> B["stt"] --> C["user aggregator"] --> D["llm"] --> E["tts"] --> F["transport.output()"]
    end
    F -. "BotStartedSpeakingFrame (upstream)" .-> C
```

`transport.output()` emits `BotStartedSpeakingFrame` / `BotStoppedSpeakingFrame`
in **both** directions, so processors above it (like the user aggregator)
know the bot is talking. That is why `ui_events.py` de-duplicates status:

```python
if status != self._last_status:  # these frames can pass twice (up + down)
```

The `direction` argument in `process_frame` / `push_frame` is how a processor
knows, and keeps, which way a frame is travelling.

### 1.4 The context: the bot's memory

The LLM doesn't remember anything by itself. The conversation history lives in
an `LLMContext` object, created in `run_bot()`:

```python
context = LLMContext()
aggregators = build_aggregators(context)   # both aggregators share this one context
```

- The **user aggregator** appends `{"role": "user", "content": "..."}` when your
  turn ends, then tells the LLM to run.
- The **assistant aggregator** (at the very end of the pipeline) appends
  `{"role": "assistant", "content": "..."}` with what the bot *actually* said.

```mermaid
flowchart LR
    UA["user aggregator"] -->|"append user message"| CTX[("LLMContext<br/>system prompt<br/>user: hello<br/>assistant: Hi there!<br/>user: ...")]
    AA["assistant aggregator"] -->|"append assistant message"| CTX
    CTX -->|"full history each turn"| LLM["llm"]
```

The assistant aggregator sits *after* `transport.output()` on purpose. If you
interrupt the bot halfway, only the words that were actually spoken get saved,
so the LLM knows what you heard.

### 1.5 One sentence, start to finish

You say **"hello"**. Here is every frame that moves:

```mermaid
sequenceDiagram
    participant B as Browser
    participant TI as transport.input
    participant STT as stt
    participant UI as UIEventSender(user)
    participant UA as user aggregator
    participant LLM as llm
    participant TTS as tts
    participant TO as transport.output
    participant AA as assistant aggregator

    B->>TI: PCM bytes (every 20 ms)
    TI->>STT: InputAudioRawFrame x N
    Note over UA: VAD hears speech
    UA-->>UI: UserStartedSpeakingFrame
    UI-->>B: {"type":"status","status":"user_speaking"}
    STT->>UI: InterimTranscriptionFrame("hel")
    UI-->>B: {"type":"user_transcript","final":false}
    STT->>UA: TranscriptionFrame("hello")
    Note over UA: silence + Smart Turn says "complete"
    UA->>UA: context += user: "hello"
    UA->>LLM: run with context
    LLM->>TTS: LLMTextFrame("Hi") LLMTextFrame(" there!")
    TTS->>TO: TTSAudioRawFrame x N + TTSTextFrame
    TO->>B: PCM bytes, paced in real time
    TO->>AA: TTSTextFrame("Hi"), ("there!")
    AA->>AA: context += assistant: "Hi there!"
```

### 1.6 Something the logs already showed

When the bot starts, the console prints how processors are linked:

```text
Linking Pipeline#0::Source -> FastAPIWebsocketInputTransport#0
Linking FastAPIWebsocketInputTransport#0 -> AssemblyAISTTService#0
Linking AssemblyAISTTService#0 -> UIEventSender#0
...
Linking voicebot::Source -> RTVIProcessor#0
Linking RTVIProcessor#0 -> Pipeline#0
```

The first lines are exactly the list in `bot.py`. The last two show a processor
**we never added**: `PipelineWorker` automatically puts an `RTVIProcessor` in
front of our pipeline. RTVI is Pipecat's standard client protocol (used by its
official JS/React SDKs). Our page speaks its own simple JSON instead, so RTVI
just passes frames through.

### 1.7 Summary

| Concept | One-line definition | In our code |
|---|---|---|
| Frame | A packet of data or a signal | `InputAudioRawFrame`, `TranscriptionFrame`, ... |
| SystemFrame | Urgent frame, skips queues | audio input, `InterruptionFrame` |
| DataFrame / ControlFrame | Ordered frames, dropped on interruption | text, bot audio, `EndFrame` |
| Processor | Receives frames, pushes frames | `AudioInspector`, `UIEventSender`, services |
| `push_frame` | Pass a frame to the next processor | every processor, always |
| Pipeline | Ordered list of processors | `Pipeline(processors)` in `bot.py` |
| Direction | Downstream (default) or upstream | `BotStartedSpeakingFrame` goes both ways |
| Context | Conversation history shared by both aggregators | `LLMContext()` in `run_bot()` |

### 1.8 Check yourself

1. Why does `AudioInspector` call `push_frame` even for frames it ignores?
2. If `UIEventSender(watch="bot")` were moved above `tts`, would it see
   `TTSTextFrame`? Why?
3. Which processor writes your words into the conversation history?
4. Why is `InterruptionFrame` a SystemFrame and not a DataFrame?
5. Why does the assistant aggregator come *after* `transport.output()`?

<details>
<summary>Answers</summary>

1. It sits in the middle of the line. Any frame it doesn't push never reaches
   STT, the LLM, TTS or the output, so the bot would go silent.
2. No. `TTSTextFrame` is created by `tts`; processors above `tts` never see it.
3. The user aggregator (`aggregators.user()`).
4. It must act immediately. If it waited in a queue behind the audio it is
   supposed to cancel, barge-in would be late.
5. So only words that were actually played get saved. If you interrupt, the
   unspoken rest of the reply is not added to the context.

</details>

### Try it

Create a processor that logs every final transcript, and add it right after
`stt` in `bot.py`:

```python
from loguru import logger
from pipecat.frames.frames import TranscriptionFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class TranscriptLogger(FrameProcessor):
    async def process_frame(self, frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame):
            logger.info(f"USER SAID: {frame.text}")
        await self.push_frame(frame, direction)
```

Then delete the `push_frame` line, restart and talk: the bot stops answering.
That is the most common Pipecat bug, and now you have seen it on purpose.

---

*Next: Chapter 2 — Server and transport.*
