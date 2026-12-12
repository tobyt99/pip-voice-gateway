"""The "got it" tone played when the gateway has heard the end of a turn.

A fixed sound, not speech, so it adds no words to the conversation.
"""

import numpy as np

SAMPLE_RATE = 16_000


def got_it_tone(*, volume: float = 0.12) -> bytes:
    """Two soft rising notes, about 0.2 s, as 16 kHz mono int16 PCM."""
    notes = []
    for freq, secs in ((660.0, 0.08), (880.0, 0.12)):
        t = np.arange(int(SAMPLE_RATE * secs)) / SAMPLE_RATE
        envelope = np.sin(np.pi * t / secs) ** 2  # fade in and out, no clicks
        notes.append(np.sin(2 * np.pi * freq * t) * envelope)
    pcm = np.concatenate(notes) * volume * 32767
    return pcm.astype(np.int16).tobytes()
