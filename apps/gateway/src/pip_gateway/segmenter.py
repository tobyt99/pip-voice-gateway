"""Buffer streamed reply text into sentences for speech (spec 6.3).

Speaking token by token sounds broken, so text is held until a sentence
ends. A sentence ends at . ! ? or … followed by whitespace, or at a newline.
"""

import re

_BOUNDARY = re.compile(r"[.!?…]+[\"')\]’”]*\s+|\n+")


class SentenceSegmenter:
    def __init__(self) -> None:
        self._buffer = ""

    def push(self, text: str) -> list[str]:
        self._buffer += text
        sentences = []
        while match := _BOUNDARY.search(self._buffer):
            sentence = self._buffer[: match.end()].strip()
            self._buffer = self._buffer[match.end():]
            if sentence:
                sentences.append(sentence)
        return sentences

    def flush(self) -> list[str]:
        rest, self._buffer = self._buffer.strip(), ""
        return [rest] if rest else []
