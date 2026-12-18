import pytest

from regex_proof import analysis
from regex_proof.ir import Unsupported

from .conftest import needs_node


def test_digit_classes_differ_on_unicode_digits():
    r = analysis.compare(r"\d+", r"[0-9]+")
    assert r["relation"] == "b_subset_of_a"
    texts = [e["text"] for e in r["accepted_by_a_only"]]
    assert texts[0] == "\u0660"  # ARABIC-INDIC DIGIT ZERO, the shortest difference
    assert all(t.isdigit() and not t.isascii() for t in texts)
    assert r["examples_confirmed_by"].startswith("Python")


def test_star_identities_are_proven():
    assert analysis.compare(r"(a|b)*", r"(a*b*)*")["relation"] == "equivalent"
    assert analysis.compare(r"(?:ab)*a", r"a(?:ba)*")["relation"] == "equivalent"
    assert analysis.compare(r"x{2,4}", r"xx(?:xx?)?")["relation"] == "equivalent"


def test_search_mode_shows_missing_anchor():
    r = analysis.compare(r"^\d{3}$", r"\d{3}", mode="search")
    assert r["relation"] == "a_subset_of_b"
    assert r["accepted_by_b_only"][0]["length"] == 4


def test_python_dollar_accepts_trailing_newline():
    r = analysis.compare(r"abc$", r"abc\Z", mode="match")
    assert r["relation"] == "b_subset_of_a"
    assert r["accepted_by_a_only"][0]["text"] == "abc\n"


def test_examples_are_shortest_and_show_distinct_differences():
    r = analysis.compare(r"a+", r"a{1,3}", examples=3)
    # every longer run of a's differs in the same way, so one example covers it
    assert [e["text"] for e in r["accepted_by_a_only"]] == ["aaaa"]
    r = analysis.compare(r"[ab]+", r"a+", examples=3)
    assert [e["text"] for e in r["accepted_by_a_only"]][0] == "b"


def test_disjoint_and_overlap():
    assert analysis.compare(r"[a-c]+", r"[x-z]+")["relation"] == "disjoint"
    assert analysis.compare(r"[a-m]+", r"[h-z]+")["relation"] == "overlap"


def test_case_insensitive_kelvin_sign():
    r = analysis.compare(r"k", r"[kK]", flags_a="i", flags_b="")
    assert r["relation"] == "b_subset_of_a"
    assert "\u212a" in [e["text"] for e in r["accepted_by_a_only"]]


@needs_node
def test_javascript_case_flag():
    r = analysis.compare("colou?r", "colou?r", flavor="javascript", flags_a="i", flags_b="")
    assert r["relation"] == "b_subset_of_a"
    assert r["examples_confirmed_by"].startswith("Node")


def test_backreferences_are_refused():
    with pytest.raises(Unsupported):
        analysis.compare(r"(a)\1", "aa")


def test_flavor_aliases_and_bad_input():
    assert analysis.compare("a", "a", flavor="py")["equivalent"]
    with pytest.raises(ValueError):
        analysis.compare("a", "a", flavor="perl")
    with pytest.raises(ValueError):
        analysis.compare("a", "a", mode="contains")
