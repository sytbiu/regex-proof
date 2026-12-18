import re

from regex_proof import analysis


def test_examples_match_and_near_misses_do_not():
    pattern = r"[A-Z][a-z]+ \d{1,3}"
    r = analysis.examples(pattern, count=10)
    assert len(r["matching"]) == 10 and r["near_misses"]
    for e in r["matching"]:
        assert re.fullmatch(pattern, e["text"])
    for e in r["near_misses"]:
        assert not re.fullmatch(pattern, e["text"])
    assert r["matching"][0]["length"] == 4


def test_empty_language():
    r = analysis.examples(r"a\bb")
    assert r["matches_nothing"] is True and r["matching"] == []


def test_test_strings_reports_failures():
    r = analysis.test_strings(r"\d{3}-\d{4}", should_match=["555-1234", "5551234"],
                              should_not_match=["55-1234"])
    assert r["passed"] == 2 and r["failed"] == 1
    assert r["results"][1]["ok"] is False


def test_test_strings_search_reports_matched_text():
    r = analysis.test_strings(r"\d+", mode="search", should_match=["abc 123 x"])
    assert r["results"][0]["matched_text"] == "123"
