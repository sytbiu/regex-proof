"""Random patterns from tricky pieces, checked against the real engines.

Run more with REGEX_PROOF_FUZZ=5000 pytest tests/test_fuzz.py.
"""

import os
import random
import re
import warnings

from regex_proof import engines
from regex_proof import flavor_js as fj
from regex_proof import flavor_python as fp
from regex_proof.ir import Unsupported
from regex_proof.lang import DFA, Budget, alphabet_for, machine_for, to_atoms
from regex_proof.nfa import TooComplex

from .conftest import needs_node

COUNT = int(os.environ.get("REGEX_PROOF_FUZZ", "400"))

PY_TOKENS = ["a", "b", "\\d", "\\w", "\\s", "\\b", "\\B", ".", "^", "$", "\\A", "\\Z", "(", ")",
             "(?:", "|", "*", "+", "?", "{2}", "{1,3}", "{,2}", "*?", "+?", "??", "[", "]", "[^",
             "-", "\\D", "\\W", "ſ", "K", "\u212a", "ß", "\\n", "\n", "(?i:", "(?-i:", "(?s:",
             "(?m:", "(?a:", " ", "\\.", "İ", "ı", "é"]
JS_TOKENS = ["a", "b", "\\d", "\\w", "\\s", "\\b", "\\B", ".", "^", "$", "(", ")", "(?:", "|", "*",
             "+", "?", "{2}", "{1,3}", "{,2}", "{", "}", "[", "]", "[^", "-", "\\", "\\c", "\\c\u212a",
             "\\x4", "\\u00", "1", "\\1", "\\0", "\\k<n>", "(?<n>", "ſ", "K", "\u212a", "\\n", "\\.",
             "\\-", "\\]", "*?", "\\u{41}", "\\uD83D", "\\uDE00", "😀", "é"]


def _pattern(rng, tokens):
    return "".join(rng.choice(tokens) for _ in range(rng.randint(1, 7)))


def _dfa(parsed, mode):
    nfa = machine_for(parsed, mode)
    alpha = alphabet_for([nfa], parsed.universe)
    return DFA(nfa, alpha), alpha


def test_python_random_patterns():
    rng = random.Random(20261218)
    chars = "ab1 _K\u212aſsSß\nİıiI.é#"
    bad, tried = [], 0
    for _ in range(COUNT * 3):
        pattern = _pattern(rng, PY_TOKENS)
        flags = rng.choice(["", "i", "m", "s", "a", "ia", "ims"])
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                re.compile(pattern, fp.flags_from_letters(flags))
        except re.error:
            continue
        parsed = fp.parse(pattern, flags)
        tried += 1
        strings = [""] + ["".join(rng.choice(chars) for _ in range(rng.randint(1, 5))) for _ in range(40)]
        for mode, fn in (("fullmatch", re.fullmatch), ("search", re.search)):
            try:
                dfa, alpha = _dfa(parsed, mode)
            except (Unsupported, Budget, TooComplex):
                continue  # e.g. possessive a*+ on 3.11+, which the model refuses
            for s in strings:
                want = fn(pattern, s, fp.flags_from_letters(flags)) is not None
                if dfa.accepts(dfa.run(to_atoms(alpha, map(ord, s)))) != want:
                    bad.append((pattern, flags, mode, s, want))
                    break
    assert tried > COUNT // 2
    assert not bad[:10]


@needs_node
def test_javascript_random_patterns_syntax_and_meaning():
    rng = random.Random(1218)
    pats = [(_pattern(rng, JS_TOKENS), rng.choice(["", "i", "u", "iu", "m", "s"])) for _ in range(COUNT)]
    res = engines.run_node([{"pattern": p, "flags": f, "mode": "search", "strings": []} for p, f in pats])
    syntax_bad, accepted = [], []
    for (p, f), r in zip(pats, res):
        try:
            fj.parse(p, f)
            ours = True
        except Unsupported:
            continue
        except ValueError:
            ours = False
        if ours != ("error" not in r):
            syntax_bad.append((p, f, r.get("error")))
        elif ours:
            accepted.append((p, f))
    assert not syntax_bad[:10]

    chars = "ab1 _K\u212aſsS\n😀é.-]\\\x07AB"
    jobs, meta = [], []
    for p, f in accepted:
        strings = [""] + ["".join(rng.choice(chars) for _ in range(rng.randint(1, 5))) for _ in range(40)]
        for mode in ("fullmatch", "search"):
            jobs.append({"pattern": p, "flags": f, "mode": mode,
                         "strings": [engines.js_codes(s, f) for s in strings]})
            meta.append((p, f, mode, strings))
    res = engines.run_node(jobs, timeout=120)
    bad = []
    for (p, f, mode, strings), r in zip(meta, res):
        # V8 tries a pattern that is only \B between the halves of an astral
        # character in u mode, against the spec; the model follows the spec.
        if p.strip("^$") == "\\B" and "u" in f:
            continue
        try:
            dfa, alpha = _dfa(fj.parse(p, f), mode)
        except (Unsupported, Budget, TooComplex):
            continue
        for s, rr in zip(strings, r["results"]):
            if dfa.accepts(dfa.run(to_atoms(alpha, engines.js_codes(s, f)))) != rr["match"]:
                bad.append((p, f, mode, s, rr["match"]))
                break
    assert not bad[:10]
