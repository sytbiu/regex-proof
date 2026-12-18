import pytest

from regex_proof import redos

from .conftest import needs_node

FAST = dict(time_limit=1.5, total_time=10)


@pytest.mark.parametrize("pattern,mode", [
    (r"(a+)+$", "search"),
    (r"^(a|a)*b$", "fullmatch"),
    (r"(a*)*b", "fullmatch"),
    (r"^(\w+\s?)*$", "search"),
    (r"(x+x+)+y", "search"),
])
def test_exponential_patterns_are_confirmed(pattern, mode):
    r = redos.check(pattern, "python", "", mode, **FAST)
    assert r["static"] == "exponential"
    assert r["verdict"] == "vulnerable", r


@pytest.mark.parametrize("pattern", [r"\s+$", r"a+b"])
def test_quadratic_patterns_are_confirmed(pattern):
    r = redos.check(pattern, "python", "", "search", **FAST)
    assert r["static"] == "polynomial" and r["degree"] == 2
    assert r["verdict"] == "vulnerable"
    assert 1.5 < r["growth"]["exponent"] < 2.7  # timing noise on shared machines


@pytest.mark.parametrize("pattern", [
    r"^\d+$", r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", r"^(?:a|b)*c$", r"[a-z]+", r"foo|bar",
    r"^(\d{1,3}\.){3}\d{1,3}$",
])
def test_safe_patterns(pattern):
    r = redos.check(pattern, "python", "", "search", **FAST)
    assert r["verdict"] in ("safe", "not_exploitable"), r


def test_ambiguity_that_can_always_match_is_not_exploitable():
    r = redos.check(r"^(a+)+", "python", "", "search", **FAST)
    assert r["verdict"] == "not_exploitable"


def test_static_only():
    r = redos.check(r"(a+)+$", measure=False)
    assert r["verdict"] == "vulnerable_unconfirmed"
    assert r["attack"]["repeat"][0]["text"]


@needs_node
def test_javascript_email_regex_from_the_wild():
    p = (r"^([a-zA-Z0-9])(([\-.]|[_]+)?([a-zA-Z0-9]+))*(@){1}[a-z0-9]+[.]{1}"
         r"(([a-z]{2,3})|([a-z]{2,3}[.]{1}[a-z]{2,3}))$")
    r = redos.check(p, "javascript", "", "search", **FAST)
    assert r["verdict"] == "vulnerable" and r["static"] == "exponential"


@needs_node
def test_javascript_trailing_whitespace_is_quadratic():
    r = redos.check(r"\s*#\s*$", "javascript", "", "search", **FAST)
    assert r["verdict"] == "vulnerable" and r["degree"] == 2


def test_python_cve_2020_8492_urllib_with_backreference():
    # The pattern Python's urllib used before the fix; the backreference is
    # approximated in the analysis and the attack is confirmed on re itself.
    p = r"""(?:.*,)*[ \t]*([^ \t]+)[ \t]+realm=(["']?)([^"']*)\2"""
    r = redos.check(p, "python", "", "search", **FAST)
    assert r["verdict"] == "vulnerable" and r["static"] == "exponential"
    assert "backreference" in r["approximated"]


@needs_node
def test_lookaround_pattern_gets_engine_checked_suffix():
    p = r"^\b_((?:__|[\s\S])+?)_\b|^\*((?:\*\*|[\s\S])+?)\*(?!\*)"
    r = redos.check(p, "javascript", "", "search", **FAST)
    assert r["verdict"] == "vulnerable"


@needs_node
def test_ms_package_cve_2017_20162_is_quadratic():
    p = (r"^((?:\d+)?\.?\d+) *(milliseconds?|msecs?|ms|seconds?|secs?|s|minutes?|mins?|m|"
         r"hours?|hrs?|h|days?|d|years?|yrs?|y)?$")
    r = redos.check(p, "javascript", "i", "search", **FAST)
    assert r["verdict"] == "vulnerable" and r["degree"] == 2


def test_quadratic_found_behind_unexploitable_exponential_loop():
    # (a+)+ alone can always match, but the trailing \s+$ is quadratic in search mode
    r = redos.check(r"^(a+)+|\s+$", "python", "", "search", **FAST)
    assert r["static"] == "polynomial" and r["verdict"] == "vulnerable"
