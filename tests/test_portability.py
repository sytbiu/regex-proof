from regex_proof import analysis

from .conftest import needs_node


@needs_node
def test_python_digits_and_dollar_differ_from_javascript():
    r = analysis.portability(r"^\d+$", "python", "javascript", mode="search")
    assert r["compiles_in_target"] and not r["same_meaning"]
    texts = {e["text"] for e in r["accepted_only_in_source"]}
    assert "0\n" in texts or any(not t.isascii() for t in texts)
    assert len(r["examples_confirmed_by"]) == 2


@needs_node
def test_named_group_syntax_does_not_compile_in_javascript():
    r = analysis.portability(r"(?P<y>\d{4})", "python", "javascript")
    assert r["compiles_in_target"] is False


@needs_node
def test_word_class_from_javascript_to_python():
    r = analysis.portability(r"\w+", "javascript", "python")
    assert not r["same_meaning"]
    assert r["accepted_only_in_target"]


@needs_node
def test_plain_ascii_pattern_ports_cleanly():
    r = analysis.portability(r"[a-z]+-[0-9]{2}", "python", "javascript")
    assert r["same_meaning"]
