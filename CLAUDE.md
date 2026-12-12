# Pip Voice Gateway

A live, hands-free voice call mode for Pip, Toby's assistant built on n8n's Nod. Browser audio comes in, the gateway handles turn detection, speech-to-text and text-to-speech, and every request goes to Nod. Full spec and its amendments: `docs/spec.md`. Read the Amendments section first, because it overrides the original text.

## Where things run

- Dev machine: Toby's Mac laptop. This repo lives at `~/Documents/nod-server/pip-voice-gateway`.
- Target host: a 2018 Mac mini running Ubuntu, Intel i5 CPU, 32 GB RAM, no GPU. Reach it with `ssh nod`. Docker Engine and Compose are installed. Your user is in the `docker` group, so Docker needs no sudo.
- Nod runs in Docker under `/opt/nod/<name>`, bound to `127.0.0.1:4310`, reached remotely through a Cloudflare tunnel. Personal n8n runs under `/opt/n8n`.
- Read-only Nod source for reference: `~/Documents/nod-server/nod` (commit 4178ac0 at time of writing; check the version actually deployed on the host).
- Build logs for the public write-up go in `~/Documents/nod-server/pip/docs/build-log/`, following the existing entries' style.

## Hard rules

1. Nod is the only source of truth for anything personal and the only thing that acts. A fast front model may hold the conversation (ADR-005), but its only tool is `ask_pip` (hand off to Nod), it keeps no memory beyond the call, and it never claims to have checked or done anything itself. No other LLM, memory or tool execution in the gateway.
2. Never invent Nod behaviour or endpoints. Cite a source path, doc page or a live observation for every claim about Nod. Mark guesses as guesses.
3. Never send an approval to Nod (no `approvalAnswer`, `cardChoice` or spoken "yes" treated as consent). Approvals stay in Telegram or the Nod web app.
4. Never stop, restart, reconfigure, upgrade or write into the Nod or n8n deployments, their volumes or `.env` files. Read-only inspection only. If something there must change, stop and ask Toby.
5. Secrets: never print, log, commit or paste `NOD_AUTH_TOKEN`, `NOD_VAULT_KEY` or any other secret. Read them into shell variables on the host and use them there. Never mount the Docker socket into a container.
6. `sudo` cannot be typed over SSH. When a step needs it, ask Toby to run it with the `!` prefix, for example `! ssh -t nod 'sudo ...'`.
7. No host installs outside Docker on the Mac mini. Spikes and benchmarks run in throwaway containers.
8. Measured numbers only. Never write a latency, real-time factor or CPU figure you did not measure on the target host, and record how you measured it.
9. Stop and surface any finding that would change the architecture, rather than working around it.

## Style

- UK English. No em dashes. Plain, active voice.
- Small modules, typed interfaces, tests alongside each capability.
- Record consequential choices as ADRs in `docs/decisions/` (`ADR-NNN-short-title.md`: context, options, decision, consequences).
- Do not summarise what you did at the end of a turn beyond what Toby needs to act on.

## Current phase

Phase 2 (conversation UX), started 12 Dec 2026 on branch `phase-2`. Done: interruption, smart turn, got-it tone, call page (`docs/phase-2/`), and the fast front model (ADR-005): Claude Haiku 5.5 via OpenRouter holds the conversation and hands off to Nod through `ask_pip`. Toby will supply a direct Anthropic key later; the front model sits behind `FrontModel` so the client can be swapped. Next: Toby tries the front model on real calls, then the voice picker and remote access. The gateway on the host runs the real Nod adapter with the front model on.
