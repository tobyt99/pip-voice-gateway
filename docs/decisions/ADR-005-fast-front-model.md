# ADR-005: A fast front model holds the conversation; Nod does the work

Status: Accepted (12 Dec 2026, Toby). Supersedes hard rule 1 ("Nod is the only intelligence layer") and the spec's guiding principle that Pipecat adds no LLM.

## Context

Phase 1 and the first Phase 2 calls measured where the time goes (`docs/phase-1/report.md`, `docs/phase-1/latency-run.md`):

- The gateway's own share of a turn is about 1 s (smart-turn endpointing about 0.3 s, Whisper about 0.55 s, Piper about 0.1 s).
- Nod takes about 7 s to Pip's first word on a simple question, 13 to 40 s with tools, and twice in about 30 turns the model went silent for minutes. For calendar and email questions Pip often says "I'll check" and answers a minute later from a background task.

A live call cannot flow like that. Toby's first real call on 12 Dec stalled in Nod's model step and felt "way too long". With Nod as the only brain, the only lever left is Nod's model choice, which changes Pip everywhere. Toby chose to let a fast model hold the conversation instead and hand off to Nod only when needed.

## Options

1. **Keep Nod as the only brain** and accept about 9 s per turn (walkie-talkie style).
2. **A faster model inside Nod.** Changes Pip on every channel; still pays Nod's per-turn overhead (about 1.1 s before the model starts) and loads Pip's whole context on every turn.
3. **A fast front model in the gateway** that talks, and hands anything personal or actionable to Nod through one tool.
4. **A speech-to-speech cloud model** (audio in, audio out) in front of Nod. Most natural, but the highest cost, a cloud voice, and a rebuild of the speech pipeline.

## Decision

Option 3, with these choices (Toby, 12 Dec 2026):

- **Front model:** Claude Haiku 5.5 through OpenRouter (Toby, 12 Dec 2026), chosen on the Phase 2b spike (`docs/phase-2/front-model-spike.md`): 0.70 s median to first output from the host, 20/20 correct handoffs and 0/20 false ones, and it says a short bridging line when it hands off. Local Whisper and Piper stay. The OpenRouter key lives in `~/pvg/gateway.env` on the host.
- **What it knows:** Pip's voice guide from `pip-config` (`core.md`, `registers/internal.md`), mounted read-only, plus the last few messages of the Nod chat, read once at call start through the existing read-only `GET /api/state`.
- **It is Pip.** One name and one voice. It says "let me check", not "I'll ask Pip". The split shows only in the chat and telemetry.
- **Handoff:** the front model has exactly one tool, `ask_pip(request)`. Anything about Toby's life, memory, calendar, email, messages, home, files, or any action or change goes to Nod. General conversation, clarifying questions and general knowledge stay with the front model.
- **Nod's answers are retold.** Nod's reply (and later background follow-ups) go into the front model's conversation, and it says them briefly in the flow. The full answer is always in the chat.
- **The Nod chat gets** each handoff as a 🎙️ message (as now), plus one short summary of the rest of the call when it ends, so Pip's memory stays in step.

## Boundaries that do not change

- **Nod is the only source of truth for anything personal and the only thing that acts.** The front model has no tools besides `ask_pip`, no memory beyond the call, and must never claim to have done or checked something itself.
- **No approvals by voice.** The approval guard stays in the adapter. The front model is told an approval exists only as "it's waiting in Telegram or the app", and `ask_pip` never carries an approval answer.
- **The gateway stores no words or audio** (ADR-004). Call text exists in memory for the call and goes only to the front-model provider and to Nod.

## Consequences

- Most turns should start speaking in about 1 to 2 s instead of 9 s; handoffs still take Nod's time, but the call keeps talking while it waits. To be measured.
- Conversation text goes to a second provider (the front-model API) as well as Nod's model provider. A per-call API cost appears. A key is needed in the gateway's environment file; Toby adds it.
- Two brains can disagree. Mitigations: the front model defers to Nod on anything personal, Nod's answers are fed back verbatim into its context, and the call summary keeps Nod informed.
- Prompt injection through the recent chat or Nod's replies can at most make the front model call `ask_pip`; Nod's own approval gates still apply.
- The approval guard, follow-up watching, holding behaviour and speakable clean-up from Phases 1 and 2 are reused; the turn processor's "send every transcript to Nod" path becomes the `ask_pip` tool.
- The spec's 2 s target becomes reachable for front-model turns and is measured separately for handoff turns.
