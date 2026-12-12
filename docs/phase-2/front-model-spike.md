# Front-model spike (Phase 2b, ADR-005)

Measured 12 Dec 2026, about 16:40 to 16:55 UTC, from the target host, through OpenRouter. Script: `spikes/front-model/run.py`; raw results: `spikes/front-model/results-2026-12-12.json`.

## Method

- 40 labelled utterances (20 that need Nod, 20 that do not), each sent once to each of 7 model setups, interleaved in random order. Two warm-up calls per model were not counted.
- Each request: Pip's voice guide (`pip-config` core and internal register), voice rules, made-up recent chat (no real messages), the `ask_pip` tool, streaming, reasoning off or at its lowest setting.
- "First output" is the time from sending the request to the first streamed text or tool-call token, measured in the container on the host. Text-to-speech and the network to the browser are not included.

## Results

| Model (host) | First output median / p90 / max | Handed off when needed | Handed off when not | Errors | Cost for 40 |
|---|---|---|---|---|---|
| Claude Haiku 5.5 | 0.70 / 0.83 / 1.03 s | 20/20 | 0/20 | 0 | $0.0059 |
| Gemini 3.8 Flash | 1.63 / 2.41 / 2.62 s | 19/19 | 0/20 | 1 | $0.0261 |
| Gemini 3.5 Flash-Lite | 0.48 / 0.89 / 1.75 s | 19/20 | 0/20 | 0 | $0.0091 |
| GPT-5.4 mini | 0.50 / 0.71 / 0.88 s | 18/20 | 0/20 | 0 | $0.0228 |
| gpt-oss-120b (Groq) | 0.20 / 0.29 / 0.51 s | 19/20 | 0/20 | 0 | $0.0072 |
| gpt-oss-120b (Cerebras) | 0.45 / 1.30 / 2.50 s | 17/19 | 0/20 | 1 (rate limit) | $0.0101 |
| Qwen4 35B-A3B | 0.39 / 0.68 / 1.83 s | 18/20 | 0/20 | 0 | $0.0017 |

Total spend for the spike: about $0.09.

## What the misses were

- "What's the weather going to be like tomorrow?": four models asked for a location or said check an app instead of handing off. A prompt fix (weather and location are Toby's life).
- "What did I ask you to remember about the boiler?": three models answered from the made-up recent chat, which did contain the answer. Arguably correct, not a miss.
- Qwen twice said "Let me check" without calling the tool: a hollow promise, the worst kind of miss for this design.

## Quality notes

- Claude Haiku 5.5 always said a short bridging line with each handoff ("Let me check your calendar for tomorrow."), which is what the call needs while Nod works. Once it leaked the instruction wording ("General dinner ideas I can handle myself"); a prompt fix.
- gpt-oss on Groq was by far the fastest but usually handed off silently (no spoken line), so the gateway would have to add its own.
