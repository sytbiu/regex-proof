"""The exact model must agree with Node's RegExp, including Annex B quirks."""

import pytest

from regex_proof import engines
from regex_proof import flavor_js as fj
from regex_proof.ir import Unsupported
from regex_proof.lang import DFA, alphabet_for, machine_for, to_atoms

from .conftest import needs_node, random_strings

CASES = [
    (r"a*b", ""), (r"(a|ab)(c|bcd)(d*)", ""), (r"^\w+@\w+\.com$", ""), (r"\bfoo\b", ""),
    (r"\Bo\B", ""), (r"a$", ""), (r"$", ""), (r"^$", ""), (r"^a$", "m"), (r"straße", "i"),
    (r"[k-m]+", "i"), (r"[k-m]+", "iu"), (r"[^\W\d]+", ""), (r"\w\b", "iu"), (r"x{2,4}?y", ""),
    (r".+", "s"), (r".+", ""), (r".+", "u"), (r"\d{3}-\d{4}", ""), (r"[^a]", "i"),
    (r"(foo|bar)?baz$", ""), (r"^\s*", ""), (r"\B", ""), (r"\b", ""), (r"a\Bb|\b", ""),
    (r"[\b]\cJ\x41\u0042\101\8", ""), (r"a{,2}", ""), (r"]}", ""), (r"[\d-z]", ""),
    (r"\u{1F600}+", "u"), (r"\uD83D\uDE00", "u"), (r".", "u"), (r"ſ", "i"), (r"ſ", "iu"),
    (r"[^ſ]", "iu"), (r"\W", "iu"), (r"^\w+$", "im"), (r"\c", ""), (r"[\c]", ""), (r"(?=a)?b", ""),
]
ALPHABET = "abkKstßSo \nx-1٣_.@\u212a\u017fé\u0130\r\u2028\x08\x0aABz]}{\U0001F600\ufeff\\"
EXTRA = ["a", "ab", "a\n", "\n", "foo", "x foo y", "straße", "ab\nab", "aaab", "abcd", "abbcd",
         "xxy", "123-4567", "x@y.com", "oo", "\x08\nAB\x418", "a,2", "\U0001F600",
         "\U0001F600\U0001F600", "ſ", "s", "S", "\\c", "c"]


@needs_node
def test_agrees_with_node():
    jobs, meta = [], []
    for i, (pattern, flags) in enumerate(CASES):
        strings = random_strings(ALPHABET, 250, seed=1000 + i) + EXTRA
        for mode in ("fullmatch", "match", "search"):
            jobs.append({"pattern": pattern, "flags": flags, "mode": mode,
                         "strings": [engines.js_codes(s, flags) for s in strings]})
            meta.append((pattern, flags, mode, strings))
    results = engines.run_node(jobs, timeout=120)
    bad = []
    for (pattern, flags, mode, strings), res in zip(meta, results):
        assert "error" not in res, (pattern, res)
        try:
            parsed = fj.parse(pattern, flags)
            nfa = machine_for(parsed, mode)
        except Unsupported:
            continue  # lookarounds are compared elsewhere; nothing to model exactly
        alpha = alphabet_for([nfa], parsed.universe)
        dfa = DFA(nfa, alpha)
        for s, r in zip(strings, res["results"]):
            got = dfa.accepts(dfa.run(to_atoms(alpha, engines.js_codes(s, flags))))
            if got != r["match"]:
                bad.append((pattern, flags, mode, s, r["match"], got))
    assert not bad[:10]


SYNTAX = [
    ("a(", ""), ("a)", ""), ("[z-a]", ""), ("a**", ""), ("(?<n>a)(?<n>b)", ""), ("\\k<x>", "u"),
    ("\\k<x>", ""), ("\\k<x>(?<x>a)", ""), ("{", ""), ("{", "u"), ("a{2,1}", ""), ("\\u{110000}", "u"),
    ("\\c", "u"), ("[\\d-z]", "u"), ("\\1", "u"), ("\\1", ""), ("(?=a)*", "u"), ("(?=a)*", ""),
    ("(?<=a)*", ""), ("\\-", ""), ("\\-", "u"), ("]", "u"), ("\\p{L}", ""), ("x{1}{2}", ""),
    ("(?:)", ""), ("\\08", ""), ("[\\08]", "u"), ("\\a", ""), ("\\a", "u"), ("(?<a>x)\\k<a>", "u"),
]


@needs_node
@pytest.mark.parametrize("pattern,flags", SYNTAX)
def test_accepts_and_rejects_like_node(pattern, flags):
    res = engines.run_node([{"pattern": pattern, "flags": flags, "mode": "search", "strings": []}])
    node_ok = "error" not in res[0]
    try:
        fj.parse(pattern, flags)
        ours = True
    except Unsupported:
        pytest.skip("feature outside the model")
    except ValueError:
        ours = False
    assert ours == node_ok, res[0].get("error")


def test_unicode_sets_flag_is_refused_honestly():
    with pytest.raises(Unsupported):
        fj.parse("[a&&b]", "v")
