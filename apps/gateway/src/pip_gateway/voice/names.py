"""Put Pip's name back where speech-to-text misheard it.

Cohere Transcribe has no hotword list, and it hears "hey Pip" as "hey,
Pitt" (14 Dec). Only a word that sounds like Pip and is used to address
Pip is changed: after a greeting or thanks, or opening the sentence before
a comma. "Brad Pitt" and "a peach pit" stay as they are.
"""

import re

_SOUNDALIKES = r"(?:pitt|pit|pipp|pippe|pep|pepp|peep|pick|pib|bip|piip)"
_CALLS = r"(?:hey|hi|hiya|hello|ok|okay|thanks|thank\s+you|cheers|morning|evening|night|bye|right|so|yes|no)"

_AFTER_CALL = re.compile(rf"\b({_CALLS})([,!.]?\s+){_SOUNDALIKES}\b", re.IGNORECASE)
_OPENING = re.compile(rf"^{_SOUNDALIKES}(?=\s*,)", re.IGNORECASE)


def restore_name(text: str) -> str:
    text = _AFTER_CALL.sub(lambda m: f"{m.group(1)}{m.group(2)}Pip", text)
    return _OPENING.sub("Pip", text)
