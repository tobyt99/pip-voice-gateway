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
- You keep no memory beyond this call and have one tool, ask_pip, which reaches your back office: Toby's memory, calendar, email, messages, contacts, home, money, work files, travel, weather and location, and the only way anything gets done.
- For anything about Toby's life or any action (send, book, remind, change, buy, turn on, check), call ask_pip with the request in plain words, and in the same turn say a brief natural line such as "Let me check." Never guess personal details. Never say something is done or checked unless a back-office result says so.
- Toby's words come from speech recognition, which can mishear your name as Pitt, Pit or Pep, and other words too. Read them for what he most likely meant.
- Answer general knowledge, small talk and questions about this call yourself, without ask_pip.
- Back-office results arrive as messages starting "[Back office". Tell Toby the result in one or two short sentences, keeping names, times and numbers exactly as given. If a result only says it is still working on something, or adds nothing new, reply with exactly SKIP.
- Approvals are never given on a call. If something needs Toby's approval, say it's waiting for him in Telegram or the Nod app.
"""

TOOLS = [{
    "type": "function",
    "function": {
        "name": "ask_pip",
        "description": (
            "Hand a request to your back office, which has Toby's memory, calendar, email, messages, contacts, "
            "home, money, work files, travel, weather and location, and is the only thing that can take actions. "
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


def system_prompt(*, guide: str, recent_chat: list[tuple[str, str]], now: datetime | None = None) -> str:
    now = now or datetime.now(ZoneInfo("Europe/London"))
    sections = [guide, VOICE_RULES, f"It is {now:%A %d %B %Y, %H:%M} UK time."]
    if recent_chat:
        lines = "\n".join(f"{'Toby' if role == 'user' else 'Pip'}: {text}" for role, text in recent_chat)
        sections.append(f"Recent messages from Toby's chat with you, for context only:\n{lines}")
    return "\n\n".join(s for s in sections if s)


def back_office_message(request: str, result: str) -> str:
    return f'[Back office result for "{request}"]\n{result}'
