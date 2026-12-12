from pip_gateway.speakable import to_speakable


def test_plain_text_is_unchanged():
    assert to_speakable("Your meeting is at half past three.") == "Your meeting is at half past three."


def test_emphasis_and_headings_are_removed():
    assert to_speakable("## Today\n**Tuesday** is _busy_.") == "Today\nTuesday is busy."


def test_list_markers_are_removed():
    assert to_speakable("- milk\n- eggs\n1. bread") == "milk\neggs\nbread"


def test_links_keep_their_label_and_bare_urls_are_named():
    text = "See [the agenda](https://example.com/a) or https://example.com/b now"
    assert to_speakable(text) == "See the agenda or the link now"


def test_code_blocks_and_emoji_are_dropped():
    assert to_speakable("Done ✅\n```\nrm -rf x\n```\nAll good 🎉") == "Done\nAll good"


def test_emphasis_split_across_streamed_chunks_leaves_no_symbols():
    assert to_speakable("**Tues") == "Tues"
    assert to_speakable("day** works") == "day works"
