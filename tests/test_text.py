from core.text import CODE_NOTE, SpeechChunker, clean_for_speech, match_wake, parse_confirmation, strip_think
from llm.base import ThinkFilter

PHRASES = ["hey max", "hi max", "okay max", "ok max"]


def chunks(text, step=3):
    c = SpeechChunker()
    out = []
    for i in range(0, len(text), step):
        out += c.feed(text[i:i + step])
    return out + c.flush()


def test_sentences_stream_in_order():
    assert chunks("Hello there. How are you today? I'm fine!") == ["Hello there.", "How are you today?", "I'm fine!"]


def test_abbreviations_and_decimals_dont_split():
    assert chunks("Dr. Rao paid 3.5 dollars. Done.") == ["Dr. Rao paid 3.5 dollars.", "Done."]


def test_code_blocks_are_not_spoken():
    out = chunks("Here you go:\n```python\nprint('hi')\nx = 1.\n```\nThat prints hi.", step=2)
    assert out == ["Here you go:", CODE_NOTE, "That prints hi."]


def test_markdown_is_cleaned():
    assert clean_for_speech("**Bold** and `code` and [a link](http://x.y) 🚀") == "Bold and code and a link"
    assert clean_for_speech("## Heading") == "Heading"
    assert clean_for_speech("- item one") == "item one"


def test_long_clause_breaks_at_comma():
    long = "word " * 15 + ", and then " + "more " * 30
    c = SpeechChunker()
    assert c.feed(long)  # emits something before the sentence ends


def test_wake_variants():
    assert match_wake("Hey Max, open VS Code.", PHRASES) == (True, "open VS Code.")
    assert match_wake("hey macs what time is it", PHRASES) == (True, "what time is it")
    assert match_wake("Max, go offline", PHRASES) == (True, "go offline")
    assert match_wake("Okay Max.", PHRASES) == (True, "")
    assert match_wake("I told Max about it", PHRASES)[0] is False
    assert match_wake("maximum effort", PHRASES)[0] is False


def test_confirmation_parsing():
    assert parse_confirmation("yes, confirm", strict=True) is True
    assert parse_confirmation("yes", strict=True) is None
    assert parse_confirmation("no, cancel that", strict=True) is False
    assert parse_confirmation("yeah go ahead", strict=False) is True
    assert parse_confirmation("don't", strict=False) is False


def test_think_filter_streaming():
    f = ThinkFilter()
    out = "".join(f.feed(p) for p in ["Hi <th", "ink>secret plan</thi", "nk> there"]) + f.flush()
    assert out == "Hi there"
    assert strip_think("<think>x</think>Answer") == "Answer"
