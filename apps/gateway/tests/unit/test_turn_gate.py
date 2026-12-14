from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer, EndOfTurnState
from pipecat.frames.frames import InputAudioRawFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
from pipecat.tests.utils import SleepFrame, run_test

from pip_gateway.voice.turn_gate import SmartTurnGate, TurnDecisionFrame


class ScriptedAnalyzer(BaseTurnAnalyzer):
    """Answers each end-of-turn question from a script; can end a turn on silence."""

    def __init__(self, verdicts, silence_after_frames=None):
        super().__init__(sample_rate=16000)
        self.verdicts = list(verdicts)
        self.silence_after_frames = silence_after_frames
        self.quiet_frames = 0

    @property
    def speech_triggered(self):
        return True

    @property
    def params(self):
        return None

    def append_audio(self, buffer, is_speech):
        self.quiet_frames = 0 if is_speech else self.quiet_frames + 1
        if self.silence_after_frames and self.quiet_frames >= self.silence_after_frames:
            return EndOfTurnState.COMPLETE
        return EndOfTurnState.INCOMPLETE

    async def analyze_end_of_turn(self):
        return self.verdicts.pop(0), None

    def update_vad_start_secs(self, vad_start_secs):
        pass

    def clear(self):
        self.quiet_frames = 0


def audio(n):
    return [InputAudioRawFrame(audio=b"\0\0" * 320, sample_rate=16000, num_channels=1) for _ in range(n)]


def kinds(frames):
    return [type(f).__name__ for f in frames if not isinstance(f, InputAudioRawFrame)]


async def test_a_pause_the_model_calls_unfinished_does_not_end_the_turn():
    gate = SmartTurnGate(ScriptedAnalyzer([EndOfTurnState.INCOMPLETE, EndOfTurnState.COMPLETE]))
    frames = [VADUserStartedSpeakingFrame(), *audio(3), VADUserStoppedSpeakingFrame(stop_secs=0.2), *audio(3),
              VADUserStartedSpeakingFrame(), *audio(3), VADUserStoppedSpeakingFrame(stop_secs=0.2), SleepFrame(0.05)]
    down, _ = await run_test(gate, frames_to_send=frames)
    assert kinds(down) == ["VADUserStartedSpeakingFrame", "TurnDecisionFrame", "VADUserStoppedSpeakingFrame"]
    decision = next(f for f in down if isinstance(f, TurnDecisionFrame))
    assert decision.method == "model" and decision.incomplete_verdicts == 1
    stop = next(f for f in down if isinstance(f, VADUserStoppedSpeakingFrame))
    assert stop.stop_secs >= 0.2  # the silence really waited, for the speech-end estimate


async def test_silence_ends_the_turn_when_the_model_keeps_waiting():
    gate = SmartTurnGate(ScriptedAnalyzer([EndOfTurnState.INCOMPLETE], silence_after_frames=5))
    frames = [VADUserStartedSpeakingFrame(), *audio(3), VADUserStoppedSpeakingFrame(stop_secs=0.2), *audio(6),
              SleepFrame(0.05)]
    down, _ = await run_test(gate, frames_to_send=frames)
    assert kinds(down) == ["VADUserStartedSpeakingFrame", "TurnDecisionFrame", "VADUserStoppedSpeakingFrame"]
    assert next(f for f in down if isinstance(f, TurnDecisionFrame)).method == "silence"


def decision(frames):
    return next(f for f in frames if isinstance(f, TurnDecisionFrame))


async def test_an_unfinished_verdict_ends_the_turn_if_the_user_does_not_carry_on():
    gate = SmartTurnGate(ScriptedAnalyzer([EndOfTurnState.INCOMPLETE]), pause_limit_s=0.2)
    frames = [VADUserStartedSpeakingFrame(), *audio(3), VADUserStoppedSpeakingFrame(stop_secs=0.2), SleepFrame(0.4)]
    down, _ = await run_test(gate, frames_to_send=frames)
    assert kinds(down) == ["VADUserStartedSpeakingFrame", "TurnDecisionFrame", "VADUserStoppedSpeakingFrame"]
    assert decision(down).method == "pause_limit"


async def test_brief_blips_do_not_keep_the_turn_open():
    # The AirPods case: after an unfinished verdict, short false detections keep arriving.
    verdicts = [EndOfTurnState.INCOMPLETE] * 2
    gate = SmartTurnGate(ScriptedAnalyzer(verdicts), pause_limit_s=0.3, resume_confirm_s=0.2, max_unfinished=5)
    frames = [VADUserStartedSpeakingFrame(), *audio(3), VADUserStoppedSpeakingFrame(stop_secs=0.2),
              SleepFrame(0.05), VADUserStartedSpeakingFrame(), SleepFrame(0.05),
              VADUserStoppedSpeakingFrame(stop_secs=0.2), SleepFrame(0.5)]
    down, _ = await run_test(gate, frames_to_send=frames)
    d = decision(down)
    assert d.method == "pause_limit" and d.blips == 1


async def test_real_speech_after_a_pause_keeps_the_turn_open():
    gate = SmartTurnGate(ScriptedAnalyzer([EndOfTurnState.INCOMPLETE, EndOfTurnState.COMPLETE]),
                         pause_limit_s=0.3, resume_confirm_s=0.1)
    frames = [VADUserStartedSpeakingFrame(), *audio(3), VADUserStoppedSpeakingFrame(stop_secs=0.2),
              SleepFrame(0.05), VADUserStartedSpeakingFrame(), SleepFrame(0.5),
              VADUserStoppedSpeakingFrame(stop_secs=0.2), SleepFrame(0.05)]
    down, _ = await run_test(gate, frames_to_send=frames)
    d = decision(down)
    assert d.method == "model" and d.incomplete_verdicts == 1 and d.blips == 0


async def test_too_many_unfinished_verdicts_end_the_turn():
    gate = SmartTurnGate(ScriptedAnalyzer([EndOfTurnState.INCOMPLETE] * 2), pause_limit_s=5, resume_confirm_s=0.05,
                         max_unfinished=2)
    frames = [VADUserStartedSpeakingFrame(), VADUserStoppedSpeakingFrame(stop_secs=0.2),
              VADUserStartedSpeakingFrame(), SleepFrame(0.1), VADUserStoppedSpeakingFrame(stop_secs=0.2),
              SleepFrame(0.05)]
    down, _ = await run_test(gate, frames_to_send=frames)
    assert decision(down).method == "verdict_limit"


async def test_the_analyser_gets_the_input_sample_rate():
    # Pipecat's smart-turn analyser divides by its rate on every quiet frame; 0 broke every call (14 Dec).
    analyzer = ScriptedAnalyzer([EndOfTurnState.COMPLETE])
    analyzer._init_sample_rate = None
    await run_test(SmartTurnGate(analyzer), frames_to_send=[*audio(2)])
    assert analyzer.sample_rate > 0
