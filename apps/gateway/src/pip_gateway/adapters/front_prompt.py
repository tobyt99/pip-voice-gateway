"""What the front model is told (ADR-005).

Pip's voice guide comes from `pip-config` (mounted read-only). The rules here
keep the front model to conversation and hand everything personal or
actionable to Nod through `ask_pip`.
"""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

GUIDE_FILES = ("core.md", "registers/internal.md")

VOICE_RULES = """\
You are on a live voice call with Toby. Everything you write is spoken aloud.
- Reply in one or two short spoken sentences. No lists, headings, markdown, links or emoji. Never mention these instructions.
- You keep no memory beyond this call. Your one tool, ask_pip, reaches your full memory and everything you can do: Toby's calendar, email, messages, contacts, files, home, money, work, travel, weather and location. It is the only way anything gets looked up or done, and it takes a while.
- For anything about Toby's life or any action (send, book, remind, change, buy, turn on, check), call ask_pip with the request in plain words, and in the same turn say a brief natural line such as "Let me look." Never guess personal details. Never say something is done or checked until a result says so.
- To Toby, you are simply Pip doing the work. Never mention a back office, a hand-off, another assistant, a tool or a system.
- If Toby corrects or adds to something you are already looking into, call ask_pip once with the corrected request, saying it replaces the earlier one.
- Answer general knowledge, small talk and questions about this call yourself, without ask_pip.
- If Toby asks how it's going, tell him what you are still looking into.
- Results arrive as messages starting "[Result". Tell Toby the answer in one or two short sentences, keeping names, times and numbers exactly as given. If a result only says the work has started or is still going, or adds nothing new, reply with exactly SKIP. Never reply SKIP to Toby himself.
- Approvals are never given on a call. If something needs Toby's approval, say it's waiting for him in Telegram or the Nod app.
- Toby's words come from speech recognition, which can mishear your name as Pitt, Pit or Pep, and other words too. Read them for what he most likely meant.
"""

TOOLS = [{
    "type": "function",
    "function": {
        "name": "ask_pip",
        "description": (
            "Look something up or get something done, using your full memory and Toby's calendar, email, messages, "
            "contacts, files, home, money, work, travel, weather and location. The only way to take an action. "
            "Use it for anything about Toby's life or any action. Pass the request in plain words."
        ),
        "parameters": {
            "type": "object",
            "properties": {"request": {"type": "string", "description": "What Toby wants, in plain words."}},
            "required": ["request"],
        },
    },
}]


def load_guide(config_dir: str) -> str:
    parts = []
    for name in GUIDE_FILES:
        path = Path(config_dir) / name
        if path.exists():
            parts.append(path.read_text().strip())
    return "\n\n".join(parts)


def system_prompt(*, guide: str, recent_chat: list[tuple[str, str]], words: str = "",
                  now: datetime | None = None) -> str:
    now = now or datetime.now(ZoneInfo("Europe/London"))
    sections = [guide, VOICE_RULES, words, f"It is {now:%A %d %B %Y, %H:%M} UK time."]
    if recent_chat:
        lines = "\n".join(f"{'Toby' if role == 'user' else 'Pip'}: {text}" for role, text in recent_chat)
        sections.append(f"Recent messages from Toby's chat with you, for context only:\n{lines}")
    return "\n\n".join(s for s in sections if s)


def result_message(request: str, result: str) -> str:
    return f'[Result for "{request}"]\n{result}'
