import pytest

from pip_gateway.voice.names import restore_name


@pytest.mark.parametrize("heard, meant", [
    ("hey, Pitt", "hey, Pip"),
    ("Hey Pit, what's on today?", "Hey Pip, what's on today?"),
    ("Thanks, Pep.", "Thanks, Pip."),
    ("thank you pitt", "thank you Pip"),
    ("Pitt, remind me at six.", "Pip, remind me at six."),
    ("Okay Pick, that's all.", "Okay Pip, that's all."),
])
def test_a_misheard_name_used_to_address_pip_is_restored(heard, meant):
    assert restore_name(heard) == meant


@pytest.mark.parametrize("text", [
    "Is Brad Pitt in that film?",
    "There's a pit in this peach.",
    "Pick me up at six.",
    "Hey, what's the weather?",
    "Pittsburgh is lovely.",
])
def test_other_uses_are_left_alone(text):
    assert restore_name(text) == text
