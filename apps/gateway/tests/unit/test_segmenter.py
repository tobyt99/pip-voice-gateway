from pip_gateway.segmenter import SentenceSegmenter


def test_sentences_are_released_only_when_complete():
    s = SentenceSegmenter()
    assert s.push("Your next meet") == []
    assert s.push("ing is at three. It's with the design") == ["Your next meeting is at three."]
    assert s.push(" team! Anything else?") == ["It's with the design team!"]
    assert s.flush() == ["Anything else?"]
    assert s.flush() == []


def test_decimals_and_newlines():
    s = SentenceSegmenter()
    assert s.push("It costs 3.50 today\nand ") == ["It costs 3.50 today"]
    assert s.flush() == ["and"]


def test_closing_quotes_stay_with_their_sentence():
    s = SentenceSegmenter()
    assert s.push('She said "yes." Then ') == ['She said "yes."']
