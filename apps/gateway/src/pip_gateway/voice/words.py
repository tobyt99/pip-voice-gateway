"""Toby's word list: correct known mishearings, and brief the front model.

Cohere Transcribe has no custom vocabulary, and heard "Ibiza", said the
Spanish way, as "Editha" (14 Dec). The list in `words.toml` says how
each word is said and how it comes through. Mishearings that are never
right on their own are replaced in the transcript; the rest go to the
front model as hints, to judge from context.
"""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "words.toml"


@dataclass(frozen=True)
class Word:
    word: str
    said: str = ""
    fix: tuple[str, ...] = ()
    hint: tuple[str, ...] = ()


@dataclass
class WordList:
    words: list[Word] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._fixes = [(re.compile(rf"\b{re.escape(m)}\b", re.IGNORECASE), w.word)
                       for w in self.words for m in w.fix]

    @classmethod
    def load(cls, path: str | Path | None = None) -> "WordList":
        path = Path(path) if path else DEFAULT_PATH
        if not path.exists():
            return cls()
        data = tomllib.loads(path.read_text())
        return cls([Word(word=w["word"], said=w.get("said", ""), fix=tuple(w.get("fix", ())),
                         hint=tuple(w.get("hint", ()))) for w in data.get("word", [])])

    def correct(self, text: str) -> str:
        for pattern, word in self._fixes:
            text = pattern.sub(word, text)
        return text

    def briefing(self) -> str:
        """For the front model's instructions; empty when there are no words."""
        lines = []
        for w in self.words:
            heard = [*w.fix, *w.hint]
            line = f"- {w.word}"
            if w.said:
                line += f", said {w.said}"
            if heard:
                line += f"; can come through as {', '.join(heard)}"
            lines.append(line)
        if not lines:
            return ""
        return ("Words Toby uses that speech recognition gets wrong. When his words look like one of these "
                "mishearings, he almost certainly meant the word itself, and that is what you pass on:\n"
                + "\n".join(lines))
