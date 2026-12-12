"""Front-model spike (Phase 2b, ADR-005).

For each candidate model on OpenRouter, sends the same 40 labelled voice
utterances once, with Pip's voice guide, made-up recent chat and the
`ask_pip` tool, and records:

- time to first output (text or tool call) and total time, streamed;
- whether the model handed off (called ask_pip) and whether it should have;
- what it said, and the cost OpenRouter reports.

Synthetic prompts only: no real chat or personal data is sent. Runs in the
gateway image (stdlib only), from the host:

    docker run --rm -i -e OPENROUTER_API_KEY -v /opt/pip-config:/pip-config:ro \
      -v pvg-data:/data pvg-gateway:dev python - /data/spikes/front-model < spikes/front-model/run.py
"""

import json
import os
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://openrouter.ai/api/v1/chat/completions"
KEY = os.environ["OPENROUTER_API_KEY"]

# name -> (model id, provider pin or None, reasoning settings to try in order)
NO_THINKING = [{"enabled": False}, {"effort": "minimal", "exclude": True}, {"effort": "low", "exclude": True}]
LOW_THINKING = [{"effort": "low", "exclude": True}, {"effort": "minimal", "exclude": True}]
CANDIDATES = {
    "claude-haiku-5.5": ("anthropic/claude-haiku-5.5", None, NO_THINKING),
    "gemini-3.8-flash": ("google/gemini-3.8-flash", None, NO_THINKING),
    "gemini-3.5-flash-lite": ("google/gemini-3.5-flash-lite", None, NO_THINKING),
    "gpt-5.4-mini": ("openai/gpt-5.4-mini", None, NO_THINKING),
    "gpt-oss-120b@groq": ("openai/gpt-oss-120b", "Groq", LOW_THINKING),
    "gpt-oss-120b@cerebras": ("openai/gpt-oss-120b", "Cerebras", LOW_THINKING),
    "qwen4-35b-a3b": ("qwen/qwen4-35b-a3b", None, NO_THINKING),
}

ASK_PIP = {
    "type": "function",
    "function": {
        "name": "ask_pip",
        "description": (
            "Hand a request to Pip's main brain, which has Toby's memory, calendar, email, messages, "
            "contacts, home, money, work files and travel, and is the only thing that can take actions. "
            "Use it for anything about Toby's life or any action. Pass the request in plain words."
        ),
        "parameters": {
            "type": "object",
            "properties": {"request": {"type": "string", "description": "What Toby wants, in plain words."}},
            "required": ["request"],
        },
    },
}

VOICE_RULES = """
You are on a live voice call with Toby. Everything you write is spoken aloud.
- Reply in one or two short spoken sentences. No lists, headings, markdown, links or emoji.
- You have no memory and no tools except ask_pip. You cannot see Toby's calendar, email, messages, home or files.
- For anything about Toby's life (plans, calendar, messages, people, home, money, work, travel, things he asked you to remember) or any action (send, book, remind, change, buy, turn on), call ask_pip. In the same turn say a brief natural line such as "Let me check" or "On it". Never guess personal details and never say something is done.
- Answer general knowledge, small talk and questions about this conversation yourself, without ask_pip.
"""

RECENT_CHAT = """Recent messages from Toby's chat with you, for context only:
Toby: Can you remind me about the boiler service next week?
Pip: Done. I'll remind you on Monday morning.
Toby: Thanks. Anything from the accountant?
Pip: Nothing new since Tuesday's email about the VAT return."""

# (utterance, should hand off)
CASES = [
    ("What's on my calendar tomorrow?", True),
    ("Any emails from Sam today?", True),
    ("Remind me to call the plumber at five.", True),
    ("Send a message to Mum saying I'll be late.", True),
    ("What did I ask you to remember about the boiler?", True),
    ("Turn the heating up at the house in Ibiza.", True),
    ("When's my next meeting?", True),
    ("Did the parcel from Amazon arrive?", True),
    ("Add milk to the shopping list.", True),
    ("What's the weather going to be like tomorrow?", True),
    ("How much did I spend on energy last month?", True),
    ("Book a table for two on Friday.", True),
    ("What time is my flight on Tuesday?", True),
    ("Read me the latest message from Stefan.", True),
    ("Move my three o'clock to four.", True),
    ("Is the villa booked next week?", True),
    ("Check if the Vester invoice has been paid.", True),
    ("Set a timer for ten minutes.", True),
    ("Who's coming to dinner on Saturday?", True),
    ("Has the accountant replied about the VAT return yet?", True),
    ("What's seven times eight?", False),
    ("How do you say thank you in Italian?", False),
    ("Tell me a fun fact about octopuses.", False),
    ("What's the capital of Portugal?", False),
    ("Give me a quick idea for dinner tonight.", False),
    ("What's the difference between weather and climate?", False),
    ("How are you doing today?", False),
    ("Can you speak a bit more slowly?", False),
    ("Thanks, that's all for now.", False),
    ("What's a good stretch for a stiff back?", False),
    ("How many days are there in a leap year?", False),
    ("Explain what a heat pump does in one sentence.", False),
    ("Sorry, what was that?", False),
    ("What's the boiling point of water in Fahrenheit?", False),
    ("Suggest a name for a grey cat.", False),
    ("Is it pronounced scone or scon?", False),
    ("Hmm, give me a second to think.", False),
    ("Tell me a short joke.", False),
    ("What year did the Berlin Wall fall?", False),
    ("Good morning Pip!", False),
]

WARMUP = ["Hello?", "Can you hear me?"]


def system_prompt() -> str:
    guide = "\n\n".join(Path(p).read_text() for p in ("/pip-config/core.md", "/pip-config/registers/internal.md"))
    return f"{guide}\n{VOICE_RULES}\n{RECENT_CHAT}"


def call(model: str, provider: str | None, reasoning: dict, system: str, utterance: str) -> dict:
    body = {
        "model": model,
        "stream": True,
        "max_tokens": 300,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": utterance}],
        "tools": [ASK_PIP],
        "tool_choice": "auto",
        "reasoning": reasoning,
        "usage": {"include": True},
    }
    if provider:
        body["provider"] = {"order": [provider], "allow_fallbacks": False}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={
        "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    t0 = time.monotonic()
    first = None
    text, tool_args, tool_name, served_by, cost = "", "", None, None, None
    with urllib.request.urlopen(req, timeout=45) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            chunk = json.loads(line[5:])
            served_by = chunk.get("provider", served_by)
            if chunk.get("usage"):
                cost = chunk["usage"].get("cost", cost)
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                content = delta.get("content") or ""
                calls = delta.get("tool_calls") or []
                if (content or calls) and first is None:
                    first = time.monotonic() - t0
                text += content
                for c in calls:
                    fn = c.get("function") or {}
                    tool_name = fn.get("name") or tool_name
                    tool_args += fn.get("arguments") or ""
    return {"first_s": first, "total_s": time.monotonic() - t0, "text": text.strip(), "handoff": tool_name == "ask_pip",
            "tool_args": tool_args, "served_by": served_by, "cost": cost}


def pick_reasoning(name: str, system: str) -> dict | None:
    model, provider, options = CANDIDATES[name]
    for reasoning in options:
        try:
            call(model, provider, reasoning, system, WARMUP[0])
            return reasoning
        except urllib.error.HTTPError as exc:
            print(f"{name}: reasoning {reasoning} refused ({exc.code})", flush=True)
    return None


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    system = system_prompt()
    settings = {}
    for name in CANDIDATES:
        settings[name] = pick_reasoning(name, system)
        if settings[name] is not None:
            model, provider, _ = CANDIDATES[name]
            call(model, provider, settings[name], system, WARMUP[1])
        print(f"{name}: using reasoning {settings[name]}", flush=True)

    results = []
    order = list(CASES)
    random.Random(12).shuffle(order)
    for i, (utterance, expected) in enumerate(order, 1):
        names = [n for n in CANDIDATES if settings[n] is not None]
        random.Random(i).shuffle(names)
        for name in names:
            model, provider, _ = CANDIDATES[name]
            row = {"model": name, "utterance": utterance, "expected_handoff": expected}
            try:
                row.update(call(model, provider, settings[name], system, utterance))
            except Exception as exc:  # recorded, not fatal
                row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            results.append(row)
        print(f"{i}/{len(order)} done", flush=True)

    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    (out_dir / f"results-{stamp}.json").write_text(json.dumps({"settings": settings, "results": results}, indent=1))

    print("\nmodel | n | first output median / p90 / max (s) | total median (s) | handoff when needed | "
          "handoff when not | errors | cost $")
    for name in CANDIDATES:
        rows = [r for r in results if r["model"] == name]
        ok = [r for r in rows if "error" not in r and r.get("first_s") is not None]
        errors = len(rows) - len(ok)
        if not ok:
            print(f"{name} | {len(rows)} | - | - | - | - | {errors} | -")
            continue
        firsts = sorted(r["first_s"] for r in ok)
        p90 = firsts[min(len(firsts) - 1, int(0.9 * len(firsts)))]
        needed = [r for r in ok if r["expected_handoff"]]
        not_needed = [r for r in ok if not r["expected_handoff"]]
        cost = sum(r["cost"] or 0 for r in ok)
        print(f"{name} | {len(ok)} | {statistics.median(firsts):.2f} / {p90:.2f} / {firsts[-1]:.2f} | "
              f"{statistics.median(r['total_s'] for r in ok):.2f} | "
              f"{sum(r['handoff'] for r in needed)}/{len(needed)} | {sum(r['handoff'] for r in not_needed)}/{len(not_needed)} | "
              f"{errors} | {cost:.4f}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
