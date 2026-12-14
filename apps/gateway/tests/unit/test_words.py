from pip_gateway.voice.words import Word, WordList

IBIZA = WordList([Word("Ibiza", said="the Spanish way", fix=("Editha", "Ibitha"), hint=("editor",))])


def test_known_mishearings_are_corrected():
    assert IBIZA.correct("Tell me what you know about Editha.") == "Tell me what you know about Ibiza."
    assert IBIZA.correct("flights to ibitha") == "flights to Ibiza"


def test_hints_and_other_words_are_left_alone():
    assert IBIZA.correct("Ask the editor about Edithas plan") == "Ask the editor about Edithas plan"


def test_the_front_model_is_told_about_every_mishearing():
    briefing = IBIZA.briefing()
    assert "Ibiza, said the Spanish way" in briefing and "Editha, Ibitha, editor" in briefing


def test_the_shipped_list_loads_and_knows_ibiza():
    words = WordList.load()
    assert words.correct("Editha") == "Ibiza"
    assert WordList.load("/no/such/file").briefing() == ""
