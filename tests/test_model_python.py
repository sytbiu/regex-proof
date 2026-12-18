"""The exact model must agree with Python's re on every string we try."""

import re

import pytest

from regex_proof import flavor_python as fp
from regex_proof.lang import DFA, alphabet_for, machine_for, to_atoms

from .conftest import random_strings

PATTERNS = [
    r"a*b", r"(a|ab)(c|bcd)(d*)", r"^\w+@\w+\.com$", r"\bfoo\b", r"\Bo\B", r"a$", r"a$\n", r"$",
    r"^$", r"(?m)^a$", r"(?i)straße", r"(?i)[k-m]+", r"[^\W\d]+", r"x{2,4}?y", r"(?s).+", r".+",
    r"(?a)\w+\b", r"\d{3}-\d{4}", r"(?i)[^a]", r"(foo|bar)?baz\Z", r"\A\s*", r"(?x) a b # c",
    r"\B", r"\b", r"a\Bb|\b", r"(?i:A)b", r"[\s\S]{2}", r"(?u)\W", r"(?m)$\n?", r"$$", r"$$\n", r"(?:$)+\Z", r"a$\b\n",
]
ALPHABET = "abkKstßSo \nx-1٣_.@\u212a\u017fé\u0130"
EXTRA = ["a", "ab", "a\n", "\n", "foo", "x foo y", "straße", "STRASSE", "ab\nab", "aaab", "abcd",
         "abbcd", "xxy", "xxxy", "123-4567", "x@y.com", "oo", "foo\n", "Ab", "AB"]


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("mode", ["fullmatch", "match", "search"])
def test_agrees_with_re(pattern, mode):
    parsed = fp.parse(pattern, "")
    nfa = machine_for(parsed, mode)
    alpha = alphabet_for([nfa], parsed.universe)
    dfa = DFA(nfa, alpha)
    fn = {"fullmatch": re.fullmatch, "match": re.match, "search": re.search}[mode]
    bad = []
    for s in random_strings(ALPHABET, 300, seed=hash(pattern) & 0xFFFF) + EXTRA:
        want = fn(pattern, s) is not None
        got = dfa.accepts(dfa.run(to_atoms(alpha, map(ord, s))))
        if want != got:
            bad.append((s, want, got))
    assert not bad


def test_syntax_errors_are_re_errors():
    with pytest.raises(ValueError):
        fp.parse("a(", "")
    with pytest.raises(ValueError):
        fp.parse("[z-a]", "")


def test_locale_flag_is_refused():
    with pytest.raises(ValueError):
        fp.parse("(?L)a", "")
