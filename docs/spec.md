# Pip Voice Gateway: specification

## Amendments (11 Dec 2026). These override the original text below.

A first look at the Nod source (commit 4178ac0) showed that Nod already does more than the original spec assumes. Phase 0 must confirm each point against the live instance.

1. **Nod already has local speech.** Nod ships Whisper-base (speech-to-text) and Kokoro-82M (text-to-speech) running on CPU (`src/providers/local-speech/`), and voice notes already work in web, Telegram and WhatsApp. The gateway's job is only what Nod lacks: a live call mode with continuous listening, turn detection and barge-in.
2. **Nod's interface is mostly known (section 6).** Candidates: `POST /api/messages` (text turn, bearer auth via `NOD_AUTH_TOKEN`), `GET /api/events` (server-sent events with streaming text `delta` events for the web channel), `POST /api/thread/stop` (stops the current turn). Phase 0 verifies these rather than researching from scratch. Design for streaming from the start; the "complete-response pipeline" is a fallback only.
3. **Text-to-speech: benchmark Kokoro alongside Piper, leaning Kokoro**, so Pip has one voice across Telegram replies and calls.
4. **Speech-to-text: start with Whisper base, benchmark small.** The i5 is shared with Nod.
5. **No approvals by voice.** The gateway never sends approval answers or card choices. A mis-heard "yes" must not approve a side effect. This is an acceptance test.
6. **Speakable replies.** Nod writes for reading. Voice turns need short, speakable answers: prefer a Nod standing instruction or skill for voice turns, plus formatting stripped in the gateway as a fallback.
7. **Thread choice.** Nod needs a thread for each message. Toby decides between his main web thread (shared context) and a dedicated voice thread.
8. **Remote access.** The host uses a Cloudflare tunnel today, not Tailscale. WebRTC media needs a UDP path that a Cloudflare tunnel does not carry. Phase 0 must decide: Tailscale, a TURN server, or WebSocket audio transport.
9. **n8n stays out of the live audio path.** The adapter interface is the agent-agnostic seam.
10. **Telemetry v1 is smaller.** Keep correlated events, SQLite, configuration snapshots, a live developer panel and CSV export. The historical dashboards, confidence intervals and comparison UI move to an optional Phase 3, after a go/no-go on Phase 1's measured latency.
11. **A fast front model holds the conversation (12 Dec 2026, ADR-005).** This replaces the guiding principle that Pipecat adds no LLM. A fast cloud model, speaking as Pip, handles the flow of the call and hands anything personal or actionable to Nod through one tool. Nod remains the only source of truth for personal data and the only thing that acts. Approvals stay out of voice.

---

# Pip Voice Gateway — Technical Implementation Specification

**Version:** 1.0  
**Project type:** Independent, self-hosted Pipecat integration for Nod  
**Deployment:** Existing Ubuntu Mac mini  
**Delivery approach:** Agent-led development  
**Primary objective:** Natural, low-cost voice interaction with Pip, with extensive performance instrumentation from day one.

This specification is intended to be handed directly to a coding agent. It consolidates the architectural decisions, implementation requirements, execution brief, assumptions, and acceptance criteria for the Pip Voice Gateway.

> **Guiding principle:** Pipecat provides the communications layer, while Nod remains the intelligence layer. This project extends Pip; it does not build a competing assistant.

## 1. Project background

Pip is an existing personal AI assistant running on Nod. Nod already provides the intelligence, memory, tools, integrations, and agent capabilities required by the user.

The objective is to extend Pip with a real-time conversational voice interface comparable in interaction style to ChatGPT Voice, without significant recurring costs or dependencies on commercial voice platforms. The project should also serve as an experimental platform for evaluating voice technologies and potentially contributing a native Pipecat integration back to the Nod open-source project.

### 1.1 Design principles

- Local-first speech processing.
- Zero additional recurring API costs wherever practical.
- No unnecessary duplication of Nod functionality.
- No dependency on Nod changes for the initial implementation.
- Interchangeable speech-processing components.
- Extensive telemetry and reproducible benchmarking.
- Simple, containerised deployment.
- Secure remote access.
- Future support for multimodal interaction.
- Maintainability by AI coding agents.

## 2. Existing infrastructure

| Component | Specification |
|---|---|
| Host | Apple Mac mini, 2018 |
| Processor | Intel Core i5 |
| Memory | 32 GB |
| Architecture | x86-64 |
| Operating system | Ubuntu, T2-compatible distribution |
| Container runtime | Docker |
| Existing assistant | Nod |
| Assistant name | Pip |
| Existing interfaces | Web, Telegram, WhatsApp |
| Hosting | Local home server |
| Cloud infrastructure | Not required |

The implementation must not assume Apple Silicon, Metal acceleration, CUDA, or a dedicated GPU. The existing Nod installation must remain operational throughout development.

## 3. Target architecture

The precise Nod communication interface must be established during technical discovery.

```mermaid
flowchart LR
    U[Browser / PWA] <-->|WebRTC audio + control| G[Pip Voice Gateway]
    subgraph Gateway
      V[Silero VAD] --> S[Faster Whisper STT]
      S --> A[Nod adapter]
      A --> T[Piper TTS]
      T --> P[Audio output]
      M[Telemetry collector]
    end
    A <-->|Supported Nod interface| N[Nod / Pip]
    V -.events.-> M
    S -.events.-> M
    A -.events.-> M
    T -.events.-> M
    P -.client events.-> M
    M --> D[(SQLite)]
    D --> R[Reports / benchmarks / exports]
```

### 3.1 Separation of responsibilities

| Responsibility | Owner |
|---|---|
| Audio transport | Pipecat |
| Voice activity detection | Silero |
| Speech recognition | Faster Whisper |
| Conversation intelligence | Nod |
| Memory and context | Nod |
| Tool execution | Nod |
| LLM selection | Nod |
| Speech synthesis | Piper |
| Interruptions | Pipecat |
| Voice user interface | Gateway web app |
| Performance monitoring | Gateway telemetry subsystem |

Pipecat must not maintain a competing long-term memory, independently execute personal-assistant tools, or introduce an additional LLM into the production conversation pipeline.

## 4. Technology selection

### 4.1 Initial technology stack

| Layer | Technology |
|---|---|
| Backend language | Python |
| Real-time framework | Pipecat |
| HTTP API | FastAPI |
| Audio transport | SmallWebRTC, subject to validation |
| Voice activity detection | Silero VAD |
| Speech recognition | Faster Whisper |
| Speech synthesis | Piper |
| Frontend | React and TypeScript |
| Frontend integration | Pipecat client SDK where suitable |
| Telemetry database | SQLite |
| Instrumentation | Pipecat metrics and OpenTelemetry |
| System monitoring | psutil and container metrics |
| Deployment | Docker Compose |
| Remote access | Tailscale or existing secure-access infrastructure |
| Version control | GitHub |
| Testing | pytest and Playwright |

The coding agent must verify current package versions, compatibility, licensing, and officially supported integrations before implementation. Where Pipecat does not provide a suitable native integration, implement a thin adapter using supported service abstractions.

### 4.2 Interchangeable components

| Function | Initial choice | Future candidates |
|---|---|---|
| Voice detection | Silero | WebRTC VAD |
| Turn completion | VAD-based | Smart Turn |
| Speech recognition | Faster Whisper | whisper.cpp, sherpa-onnx, Vosk |
| Speech synthesis | Piper | Kokoro |
| Transport | SmallWebRTC | Other WebRTC transports, telephony |
| Intelligence | Nod | Mock backend for testing |

Cloud speech services may be introduced later for comparative benchmarking but must not be required for normal operation.

## 5. Functional requirements

| ID | Requirement |
|---|---|
| FR-01 | Open the web app, initiate a session, and converse continuously without manually submitting each message. |
| FR-02 | Detect speech start and stop; expose configurable silence duration, confidence threshold, and minimum speech duration. |
| FR-03 | Transcribe locally with Faster Whisper: English, small model initially, CPU, INT8 where supported, configurable parameters, and model preloading. Benchmark tiny, base, and small. |
| FR-04 | Forward every conversational request to Nod with authenticated user, conversation, and request identity. Nod decides actions and responses. |
| FR-05 | Convert Nod responses to audio with Piper; evaluate a British English voice and deliver audio incrementally where supported. |
| FR-06 | Permit barge-in while Pip speaks; stop playback, clear queued audio, and process the new utterance. Cancel Nod work only when Nod exposes safe cancellation semantics. |
| FR-07 | Reuse Pip identity, memory, and relevant context where Nod supports it; do not assume cross-channel conversation IDs are shared. |
| FR-08 | Provide start/end, mute, stop playback, transcript, and developer-mode controls. Ending releases microphone and server resources. |

## 6. Nod integration specification

This is the most important area of technical uncertainty.

### 6.1 Mandatory discovery exercise

Before implementing the production adapter, inspect the installed Nod version and corresponding source code. Document findings in `docs/nod-integration.md`.

| Question | Required finding |
|---|---|
| Message submission | Supported API or internal interface |
| Authentication | Required credentials and identity mapping |
| Session management | How conversation IDs are created and reused |
| Response retrieval | Synchronous, asynchronous, or event-driven |
| Streaming | Whether partial responses are available |
| Cancellation | Whether requests can be cancelled safely |
| Tool execution | How progress and completion are represented |
| Errors | Error formats and retry behaviour |
| Concurrency | Handling of simultaneous requests |
| Memory | Whether context is shared across channels |

Do not invent an endpoint or assume Nod is OpenAI-compatible. Prefer supported interfaces over direct database access, internal implementation dependencies, or browser automation.

### 6.2 Adapter abstraction

```python
from dataclasses import dataclass
from typing import AsyncIterator

@dataclass(frozen=True)
class AdapterCapabilities:
    streaming: bool
    cancellation: bool
    progress_events: bool

class AssistantAdapter:
    capabilities: AdapterCapabilities

    async def connect(self) -> None: ...
    async def health_check(self) -> bool: ...
    async def create_session(self, user_id: str) -> str: ...
    async def send_message(
        self, session_id: str, message: str, request_id: str
    ) -> str: ...
    async def stream_response(
        self, session_id: str, message: str, request_id: str
    ) -> AsyncIterator[str]: ...
    async def cancel(self, request_id: str) -> bool: ...
```

### 6.3 Response pipelines

Initial complete-response pipeline:

```mermaid
sequenceDiagram
    participant U as User
    participant G as Gateway
    participant N as Nod
    participant T as Piper
    U->>G: Utterance ends
    G->>G: STT completes
    G->>N: Complete transcript
    N-->>G: Complete response
    G->>T: Response text
    T-->>U: First and subsequent audio
```

Future streaming pipeline:

```mermaid
sequenceDiagram
    participant G as Gateway
    participant N as Nod
    participant T as TTS segmenter + Piper
    G->>N: Transcript
    loop Partial response
      N-->>G: Text delta
      G->>G: Buffer to phrase/sentence boundary
      G->>T: Speakable segment
      T-->>G: Audio chunk
    end
```

Partial text must be buffered into suitable speech segments rather than synthesised token by token.

### 6.4 Failure handling

Handle Nod unavailability, authentication failures, timeouts, malformed responses, duplicate requests, and tool failures. Do not automatically retry requests that may trigger duplicate external actions. A disconnected voice session must not cause actions such as sending email or creating calendar events twice.

## 7. Web application specification

Build a lightweight, responsive, installable Progressive Web App for desktop Safari/Chrome, iPhone Safari, and other supported modern browsers. Prioritise the voice experience over a traditional chatbot layout.

### 7.1 Static conversational-interface wireframe

```text
┌──────────────────────────────────────────────┐
│ Pip — Your personal assistant     ● Connected│
│                                              │
│                 Listening…                   │
│            Speak naturally to Pip            │
│                                              │
│      [ Mute ] [ Transcript ] [ End call ]    │
│                                              │
│ Session 00:42               [Developer mode] │
└──────────────────────────────────────────────┘
```

### 7.2 Conversation states

- [ ] Disconnected
- [ ] Connecting
- [ ] Listening
- [ ] Transcribing
- [ ] Waiting for Nod
- [ ] Speaking
- [ ] Interrupted
- [ ] Error with actionable recovery guidance

The user must never be left unsure whether the system heard them or is processing a request.

### 7.3 PWA requirements

- Web app manifest, icons, responsive layout, and home-screen installation.
- HTTPS for microphone access outside localhost.
- Clear microphone-permission handling.
- Background microphone operation and screen-locked iOS conversations are out of scope for initial acceptance because of browser/OS restrictions.

## 8. Telemetry and observability

**Telemetry is a first-class deliverable, not an optional enhancement.** It must support live troubleshooting, historical comparison, and reproducible experiments.

### 8.1 Telemetry architecture

```mermaid
flowchart TD
    P[Instrumented Pipecat pipeline] -->|native metrics + custom events| C[Telemetry collector]
    C -->|normalise, correlate, validate| S[(SQLite)]
    S --> L[Live monitoring]
    S --> H[Historical analytics]
    S --> B[Benchmarking]
    S --> E[CSV / JSON export]
```

### 8.2 Correlation identifiers

```text
session_id
conversation_id
turn_id
request_id
trace_id
configuration_id
benchmark_run_id  # optional
```

Use UTC timestamps for records and monotonic clocks for durations. Do not assume browser and server clocks are synchronised; browser-observed end-to-end latency must use browser timestamps.

### 8.3 Mandatory event instrumentation

| Event | Purpose |
|---|---|
| `session.started`, `session.ended` | Establishment and duration |
| `speech.started`, `speech.ended` | Detected user speech interval |
| `turn.confirmed` | Turn committed for processing |
| `stt.started`, `stt.completed` | Transcription interval |
| `nod.request.started` | Nod request submission |
| `nod.response.first_token` | Future streaming metric |
| `nod.response.completed` | Complete response received |
| `tts.started`, `tts.first_audio`, `tts.completed` | Synthesis milestones |
| `audio.playback.started`, `audio.playback.completed` | Client-observed playback |
| `interruption.detected`, `interruption.completed` | Barge-in interval |
| `request.cancelled` | Confirmed cancellation only |
| `error.occurred` | Structured failure |
| `system.sampled` | Resource consumption |

Unsupported events must be marked unsupported or absent, never recorded as zero-duration.

### 8.4 Performance metrics

| Metric | Definition |
|---|---|
| End-to-end latency | User speech ending to first response audio |
| Endpointing latency | Actual speech ending to confirmed turn |
| STT latency | Transcription processing duration |
| Nod latency | Submission to complete response |
| Nod TTFT | Submission to first token, when supported |
| TTS TTFA | Synthesis start to first generated audio |
| Playback latency | Generated audio to client playback, where measurable |
| Interruption latency | User interruption to playback stopping |
| STT real-time factor | Processing duration ÷ input audio duration |
| TTS real-time factor | Synthesis duration ÷ generated audio duration |
| Error rate | Failed turns ÷ attempted turns |
| Turn completion rate | Completed turns ÷ attempted turns |
| Session reliability | Unexpected disconnect frequency |

Live speech-end timestamps and browser playback are estimates/proxies; prerecorded benchmarks have known speech boundaries. Store the measurement method with every metric.

### 8.5 System monitoring and configuration

Sample every five seconds during active sessions, configurable. Record host CPU, system/gateway/Nod memory, accessible container CPU, disk, system load, and available CPU temperature. Do not mount an unrestricted Docker socket.

```yaml
configuration:
  gateway_version:
  git_commit:
  pipecat_version:
  transport:
  vad_provider:
  vad_parameters: {}
  stt_provider:
  stt_model:
  stt_quantisation:
  stt_thread_count:
  tts_provider:
  tts_voice:
  nod_adapter_version:
  nod_streaming_enabled:
  host_architecture:
```

## 9. Reporting dashboard

The reporting subsystem should receive disproportionate attention. The goal is a small voice-technology laboratory, not merely a functional demonstration. All values below are illustrative, not measured.

### 9.1 Live developer mode

| Latest turn | Value |
|---|---:|
| End-to-end latency | 2.84 s |
| Endpointing | 420 ms |
| STT | 710 ms |
| Nod | 1,280 ms |
| TTS first audio | 180 ms |
| Playback transport | 250 ms |
| Host CPU | 38% |
| Configuration | Whisper small INT8 · Piper |

### 9.2 Historical overview

Time ranges: current session, 24 hours, 7 days, 30 days, and all data.

| Summary card | Illustrative value |
|---|---:|
| Median response | 2.4 s |
| 95th percentile | 4.8 s |
| Successful turns | 98.2% |
| Conversations | 42 |

```mermaid
xychart-beta
    title "Illustrative median response latency by day"
    x-axis [Mon, Tue, Wed, Thu, Fri, Sat, Sun]
    y-axis "Milliseconds" 0 --> 5000
    line [3100, 2800, 2600, 2900, 2300, 2200, 2400]
```

Report sample counts beside percentiles and warn about small or incomparable datasets.

### 9.3 Turn explorer

Provide a searchable/filterable table and full event timeline. Filters: session, date, model, configuration, error status, and latency range. Each record exposes timings, errors, configuration, and associated resource samples.

### 9.4 Configuration comparison

| Metric | Piper | Kokoro |
|---|---:|---:|
| First audio | 180 ms | 420 ms |
| Synthesis real-time factor | 0.12 | 0.38 |
| Peak CPU | 22% | 48% |
| Voice-quality rating | 3/5 | 5/5 |
| API cost | £0 | £0 |

### 9.5 Export checklist

- [ ] CSV and JSON for individual turns
- [ ] Aggregated metrics
- [ ] Benchmark runs and cases
- [ ] Configuration snapshots
- [ ] Errors, with secrets and sensitive content redacted

## 10. Telemetry database

Use SQLite in WAL mode with indexes, versioned migrations, retention controls, and asynchronous/queued writes. Telemetry must never block the real-time audio pipeline.

### 10.1 Core tables

| Table | Purpose |
|---|---|
| `sessions` | Voice-session metadata |
| `turns` | Conversational turns and derived metrics |
| `events` | Detailed timestamped events |
| `configurations` | Immutable configuration snapshots |
| `system_samples` | Host/container resource samples |
| `benchmark_runs` | Benchmark execution metadata |
| `benchmark_cases` | Individual benchmark results |
| `errors` | Structured failures |

### 10.2 Minimum schema rules

- UUID/ULID primary identifiers; foreign keys enabled.
- Integer monotonic durations in nanoseconds or microseconds; documented units.
- UTC wall-clock timestamps in ISO 8601 or integer epoch form.
- Immutable configuration rows keyed by a stable content hash.
- Indexes on time, session, turn, configuration, benchmark, and error type.
- Raw transcript/audio storage disabled by default.
- Migration and backup/restore tests included.

## 11. Benchmarking framework

Provide a repeatable, non-interactive benchmark runner using prerecorded WAV files with known speech boundaries and expected transcripts.

### 11.1 Corpus

- Short commands, questions, numbers, names, dates, and longer natural phrases.
- Quiet and representative background-noise variants.
- British English samples where licensing and consent permit.
- No sensitive personal recordings in the repository.

### 11.2 Run controls and outputs

```yaml
benchmark:
  corpus_version: v1
  warmup_runs: 2
  repetitions: 5
  randomise_order: true
  capture_transcripts: true
  capture_audio: false
  configuration_ids: []
```

Report per-case and aggregate latency, word error rate where a reference exists, real-time factors, CPU/memory, errors, and confidence intervals/sample sizes. Compare only like-for-like runs unless clearly labelled exploratory.

## 12. Privacy and data governance

Default to data minimisation.

- Do not persist raw microphone audio.
- Do not persist transcripts or response text unless the user explicitly enables content logging.
- Provide separate switches for content logging and diagnostic metadata.
- Redact secrets, tokens, credentials, and recognised sensitive fields from logs and exports.
- Document retention; provide deletion by date/session and full telemetry reset.
- Keep telemetry local unless explicitly exported.
- Display a visible indicator whenever microphone capture is active.

## 13. Security

- Bind services to loopback or the private network by default.
- Require HTTPS and authenticated access outside localhost.
- Prefer Tailscale or the existing trusted private-access layer; do not expose the gateway publicly by default.
- Store secrets in environment files or a secret store excluded from version control.
- Enforce origin checks, secure cookies/tokens, rate limits, input-size limits, and dependency scanning.
- Run containers as non-root with read-only filesystems where practical, minimal capabilities, and explicit volumes.
- Never expose an unrestricted Docker socket.
- Threat-model microphone access, session hijacking, replay/duplicate requests, prompt injection through transcripts, and telemetry leakage.

## 14. Reliability and error handling

Define timeouts for transport, STT, Nod, and TTS. A single component failure must terminate or recover the current turn without corrupting later turns.

| Condition | Required behaviour |
|---|---|
| WebRTC disconnect | Stop capture/playback, release resources, mark session outcome |
| STT failure | Inform user, retain session, allow retry as a new turn |
| Nod timeout | Do not silently resubmit; show recoverable error |
| TTS failure | Show textual response when available |
| Telemetry queue full | Drop/aggregate low-priority samples; never block audio |
| Database unavailable | Continue voice session with degraded telemetry if safe |
| Duplicate request | Enforce idempotency/deduplication at adapter boundary |

## 15. Performance requirements

Performance targets are goals to validate on the actual Intel host, not guarantees.

| Area | Target |
|---|---|
| Simple-turn end-to-end latency | Aspirational median ≤ 2.0 s after speech end |
| Interruption response | Playback stops promptly; target ≤ 250 ms where browser permits |
| STT | Real-time factor < 1.0 for selected model |
| TTS | Real-time factor < 1.0 for selected voice |
| Cold start | Models preloaded before session is marked ready |
| Telemetry overhead | No material audio underruns; quantify CPU and latency overhead |

If the two-second goal is not achievable without Nod streaming, report the measured constraint rather than hiding it.

## 16. API and event contracts

Version all gateway HTTP and WebSocket/control endpoints under `/api/v1`. Generate OpenAPI documentation for HTTP endpoints.

Suggested logical endpoints (adapt after validating Pipecat transport patterns):

| Method/path | Purpose |
|---|---|
| `POST /api/v1/sessions` | Create authenticated voice session |
| `DELETE /api/v1/sessions/{id}` | End session and release resources |
| `GET /api/v1/health` | Liveness/readiness and dependency capability summary |
| `GET /api/v1/reports/turns` | Filtered turn list |
| `GET /api/v1/reports/turns/{id}` | Turn timeline |
| `GET /api/v1/reports/summary` | Aggregates for a time range |
| `POST /api/v1/benchmarks` | Start local benchmark run |
| `GET /api/v1/exports` | Produce approved CSV/JSON export |

Example event envelope:

```json
{
  "schema_version": 1,
  "event_id": "01...",
  "event_type": "stt.completed",
  "occurred_at": "2026-01-01T12:00:00.000Z",
  "monotonic_ns": 123456789,
  "session_id": "01...",
  "turn_id": "01...",
  "request_id": "01...",
  "trace_id": "...",
  "configuration_id": "sha256:...",
  "attributes": {"duration_ms": 710, "measurement_method": "server_monotonic"}
}
```

## 17. Repository and code structure

```text
pip-voice-gateway/
├── apps/
│   ├── gateway/                 # FastAPI/Pipecat application
│   └── web/                     # React/TypeScript PWA
├── packages/
│   ├── nod_adapter/
│   ├── telemetry/
│   └── benchmark/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── e2e/
│   └── fixtures/audio/
├── docs/
│   ├── architecture.md
│   ├── nod-integration.md
│   ├── telemetry.md
│   ├── operations.md
│   └── decisions/
├── deploy/
│   └── compose.yaml
├── scripts/
├── .env.example
├── README.md
└── LICENSE
```

Use typed interfaces, dependency injection at service boundaries, structured logging, small modules, and architecture decision records for consequential choices.

## 18. Containerisation and deployment

Use Docker Compose with explicit health checks and persistent volumes for telemetry/models as appropriate. Keep Nod outside the gateway stack unless the existing deployment already manages it there.

Deployment checklist:

- [ ] Pin container base images and application dependencies.
- [ ] Confirm x86-64 CPU support for every model/runtime.
- [ ] Pre-download models through a documented setup step.
- [ ] Configure resource limits after baseline measurement.
- [ ] Persist SQLite safely and document backup/restore.
- [ ] Provide `.env.example` without secrets.
- [ ] Support clean startup, shutdown, restart, and upgrade.
- [ ] Verify Nod remains operational during gateway deployment.
- [ ] Document Tailscale/private-network access and HTTPS termination.

## 19. Testing strategy

### 19.1 Automated tests

- Unit tests for adapters, event correlation, derived metrics, redaction, and configuration hashing.
- Contract tests for the discovered Nod interface and a deterministic mock adapter.
- Integration tests for VAD → STT → mock Nod → TTS.
- Database migration, concurrency, failure, and retention tests.
- Playwright tests for session controls, state transitions, permissions messaging, reports, and exports.
- Benchmark-regression checks with tolerances appropriate to shared CPU hosts.

### 19.2 Manual validation matrix

| Scenario | Desktop Chrome | Desktop Safari | iPhone Safari |
|---|---:|---:|---:|
| Start/end session | ✓ | ✓ | ✓ |
| Microphone permission/recovery | ✓ | ✓ | ✓ |
| Continuous turns | ✓ | ✓ | ✓ |
| Barge-in | ✓ | ✓ | ✓ |
| Network interruption | ✓ | ✓ | ✓ |
| Install PWA | where supported | where supported | ✓ |
| Developer metrics | ✓ | ✓ | ✓ |

## 20. Documentation requirements

Deliver:

- `README.md` with prerequisites, setup, run, test, benchmark, and upgrade instructions.
- `docs/nod-integration.md` with evidence from discovery and capability mapping.
- Architecture and sequence diagrams in Mermaid.
- Telemetry event dictionary, metric formulas, units, and caveats.
- Operations runbook covering health checks, logs, backup/restore, model changes, and common failures.
- Security/privacy notes and data-retention controls.
- ADRs for transport, Nod interface, model selections, and telemetry schema.

## 21. Development phases

### Phase 0 — Discovery and baseline

- Validate Nod interface, Pipecat packages, SmallWebRTC, model licensing, x86-64 support, browser constraints, and host performance.
- Produce discovery documents and a minimal end-to-end spike with a mock adapter.

### Phase 1 — Instrumented vertical slice

- One browser, one user, one turn: microphone → VAD → STT → mock/Nod → TTS → playback.
- Emit correlated events and store them in SQLite from the first working slice.

### Phase 2 — Conversation UX

- Continuous sessions, visible states, transcripts, mute/end controls, interruption, error recovery, and PWA support.

### Phase 3 — Reporting laboratory

- Live developer view, historical overview, turn explorer, configuration comparisons, benchmark runner, and exports.

### Phase 4 — Hardening

- Security, privacy controls, retention, fault injection, browser matrix, deployment automation, documentation, and measured acceptance run.

## 22. Deliverables

- [ ] Working containerised gateway and PWA source.
- [ ] Production Nod adapter plus deterministic mock adapter.
- [ ] Local Silero, Faster Whisper, and Piper pipeline.
- [ ] Continuous conversation and safe interruption.
- [ ] SQLite telemetry store with migrations.
- [ ] Live and historical reporting UI.
- [ ] Reproducible benchmark corpus/runner and comparison reports.
- [ ] CSV/JSON export.
- [ ] Automated tests and browser validation evidence.
- [ ] Deployment and operations documentation.
- [ ] Nod discovery report and ADRs.
- [ ] Baseline performance report from the actual Mac mini.

## 23. Acceptance criteria

The implementation is accepted only when all applicable criteria are demonstrated on the target host.

### 23.1 Functional

- [ ] A user can securely open the PWA, start a session, speak naturally, and hear Pip respond through Nod.
- [ ] At least five consecutive turns complete without manual submission or resource leakage.
- [ ] The UI accurately reflects all conversation states.
- [ ] The user can mute, inspect transcripts, stop playback, interrupt speech, and end the session.
- [ ] Ending/disconnecting releases microphone, transport, pipeline, and server resources.
- [ ] Nod remains the sole intelligence/tool/memory layer.

### 23.2 Safety and reliability

- [ ] Duplicate/replayed requests cannot execute a side effect twice through gateway retry behaviour.
- [ ] Nod, STT, TTS, transport, and telemetry failures produce defined degraded behaviour.
- [ ] No unrestricted Docker socket or unnecessary public listener exists.
- [ ] Raw audio and content are not persisted by default; retention/deletion controls work.

### 23.3 Telemetry and reporting

- [ ] Every attempted turn has correlated session, turn, request, trace, and configuration identifiers.
- [ ] Mandatory supported events and all derived metrics have correct units and formulas.
- [ ] Unsupported events are absent/unsupported, not zero.
- [ ] Live turn timings update during a session.
- [ ] Historical filters, percentiles with sample counts, turn timelines, and configuration comparison work.
- [ ] CSV/JSON exports can be analysed without production access and contain no secrets.
- [ ] Telemetry degradation does not block the real-time pipeline.

### 23.4 Performance and compatibility

- [ ] A baseline report records median/p95 end-to-end and component latency, error rate, real-time factors, and CPU/memory.
- [ ] Faster Whisper and Piper operate at real-time factor below 1.0 for the selected production configuration, or the measured exception is documented with an approved alternative.
- [ ] Interruption latency and the aspirational two-second response target are measured and reported honestly.
- [ ] Core flows pass the agreed desktop/iPhone browser matrix.

### 23.5 Delivery quality

- [ ] Fresh installation from documentation succeeds on the target host.
- [ ] Automated test suite passes; known limitations are documented.
- [ ] Schema migrations and backup/restore are verified.
- [ ] Nod discovery findings and all consequential decisions are recorded.

## 24. Assumptions, constraints, risks, and open questions

### 24.1 Assumptions

- The Mac mini has sufficient CPU capacity for one active local voice session.
- Nod exposes a supported or sufficiently stable message interface.
- The authenticated user can access the gateway through localhost/LAN/Tailscale with HTTPS where required.
- A suitable redistributable British English Piper voice is available.
- Single-user operation is the initial scope.

### 24.2 Constraints

- CPU-only x86-64; no CUDA, Metal, or dedicated GPU.
- No required paid speech API or cloud infrastructure.
- Initial Nod responses may be non-streaming.
- iOS browser restrictions limit locked-screen/background capture.
- Existing Nod services must not be disrupted.

### 24.3 Principal risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Nod interface unavailable/unstable | Blocks production adapter | Discovery first; mock adapter; isolate contract |
| Whisper too slow on Intel CPU | High latency | Benchmark tiny/base/small, INT8, threads; consider whisper.cpp/sherpa-onnx |
| Non-streaming Nod response | Delayed first audio | Instrument separately; future streaming-ready adapter and segmenter |
| Browser/WebRTC differences | Unreliable sessions | Early browser spike and explicit compatibility matrix |
| VAD false endpoints | Broken conversational flow | Configurable thresholds, benchmark corpus, later Smart Turn evaluation |
| Telemetry distorts performance | Misleading results | Queue writes, sample overhead, compare enabled/disabled baselines |
| Duplicate side effects | User harm | Idempotency, no unsafe automatic retries, truthful cancellation state |
| Sensitive data in logs | Privacy breach | Content off by default, structured redaction, retention/deletion controls |

### 24.4 Open questions to resolve in Phase 0

1. What exact supported Nod interface, authentication, identity, and session semantics are available?
2. Does Nod stream response tokens, expose progress, or support safe cancellation?
3. Which SmallWebRTC/Pipecat versions and browser combinations are supported now?
4. Which Piper British English model best balances licence, quality, and CPU performance?
5. What is the host’s measured baseline under simultaneous Nod, STT, and TTS load?
6. Which resource metrics are available without privileged Docker access?
7. What telemetry retention period and optional content-logging policy does the user want?

## 25. Coding-agent execution brief

### 25.1 Mission

Implement the Pip Voice Gateway as a secure, local-first, instrumented extension to Nod. Deliver a working vertical slice early, but do not defer telemetry: correlation, configuration snapshots, and component timings begin with the first end-to-end turn.

### 25.2 Required execution order

1. Inspect the repository, host constraints, running Nod installation, and current official dependency documentation.
2. Complete Phase 0 discovery; write `docs/nod-integration.md` and ADRs before committing to the production adapter or transport.
3. Establish typed interfaces and a deterministic mock Nod adapter.
4. Build an instrumented one-turn vertical slice and verify event correlation/database writes.
5. Add continuous sessions, browser state UX, interruptions, and production Nod integration.
6. Build reporting, benchmarks, configuration comparison, and exports.
7. Harden privacy, security, reliability, deployment, tests, and documentation.
8. Run the acceptance suite and produce the real-host baseline report.

### 25.3 Agent rules

- Do not invent Nod behaviour, endpoints, success metrics, or measured results.
- Treat all dashboard values in this document as examples only.
- Preserve the boundary: Nod owns intelligence, memory, tools, and LLM selection.
- Prefer supported public interfaces and small replaceable adapters.
- Record uncertainties and decisions; stop and surface blockers that would materially change architecture.
- Keep the existing Nod service operational and avoid destructive migrations.
- Never trade real-time audio reliability for telemetry completeness.
- Add tests with each capability and verify on the actual CPU-only x86-64 host.

### 25.4 Definition of done

The work is done when every applicable acceptance checkbox in Section 23 is supported by test output, screenshots or exported reports, configuration/commit identifiers, and a concise limitations statement. A demo that speaks without reproducible telemetry, safe failure behaviour, documentation, and target-host evidence is not complete.

---

**End of specification**
