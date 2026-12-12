# Phase 2, step 1: interruption, speech mid-thought, smart turn, got-it tone

Measured 12 Dec 2026, 15:12 to 15:20 UTC, on the target host. Gateway commit `41b1553` plus the probe fix in the next commit. Mock assistant (streams after 0.3 s). Scripted WebRTC calls from the laptop over the home network with `apps/gateway/scripts/call_probe.py`. Browser playback is not included.

## End of turn: smart turn v3

Silero now reports a pause after 0.2 s of silence (was 0.8 s). `SmartTurnGate` runs Pipecat's bundled smart-turn v3 model (CPU, one thread) on the turn's audio and passes the stop to Whisper only when the model says the turn is complete. Otherwise it waits, and ends the turn after 1.5 s of silence whatever the model says.

| | Phase 1 (VAD 0.8 s) | Now (smart turn) |
|---|---|---|
| Silence before the turn is confirmed | 0.80 s | 0.28 to 0.33 s (15 turns) |
| Smart-turn inference | n/a | 79 to 132 ms (16 decisions) |
| Speech end to first reply audio, mock, server | 1.89 to 1.96 s | 1.30 to 1.46 s (5 turns) |
| Clip end to first reply audio, mock, laptop | 1.99 to 2.07 s | about 1.6 s (5 turns) |

The got-it tone reached the laptop 0.26 to 0.35 s after each clip ended.

The JFK fixture has a long dramatic pause ("And so, my fellow Americans, ... ask not"). The model judged the first two pauses complete, so the clip became three turns; the first two replies were interrupted by the rest of the speech. Phase 1's 0.8 s VAD split the same clip in two. Long deliberate pauses will still split a turn.

## Interruption

Five scripted barge-ins: the probe talked over each mock reply 1 s after it started (fixture `q13.wav`).

| | Range |
|---|---|
| Server: estimated start of speech to interruption sent to the output | 0.200 to 0.201 s |
| Laptop: speech onset in the clip to reply audio going quiet | 0.58 to 0.62 s |

The server figure is almost all the VAD start window (0.2 s). The output transport holds only about 40 ms of audio (Pipecat `audio_out_10ms_chunks` = 4). The remaining 0.4 s on the laptop is a guess at this point: Silero needing more than 0.2 s of clear speech before it is confident, plus network and receive buffering (Phase 1 saw 0.1 to 0.2 s between server and laptop figures). The spec's 250 ms target (section 15) is not met. Lowering the VAD start window is the main lever, at the risk of coughs or echo cutting Pip off; that needs a real browser and microphone to judge.

Every interrupted turn closed as `interrupted`, and the new utterance went to the assistant as its own message.

## Speech while Pip is thinking

Covered by unit tests only so far: the new words go to the assistant as another message, the new turn takes over the voice, and the earlier one closes as `superseded`. How Nod folds a second message into a running turn needs a live check with the real Nod.
