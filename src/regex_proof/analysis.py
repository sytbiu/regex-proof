"""Questions about which strings patterns match, answered exactly."""

from __future__ import annotations

import random
from collections import deque
from typing import Optional

from . import engines, flavor_js, flavor_python
from .charset import MAX_CODE_UNIT, CharSet, show_string
from .ir import Parsed, Unsupported
from .lang import DFA, MODES, Alphabet, Budget, alphabet_for, machine_for, to_atoms

FLAVORS = ("python", "javascript")
MAX_PRODUCT_STATES = 200_000

MODE_MEANING = {
    "fullmatch": "the whole string matches",
    "match": "a match starts at the beginning of the string",
    "search": "a match is found anywhere in the string",
}


def parse(pattern: str, flavor: str, flags: str = "") -> Parsed:
    flavor = normalize_flavor(flavor)
    if flavor == "python":
        return flavor_python.parse(pattern, flags)
    return flavor_js.parse(pattern, flags)


def normalize_flavor(flavor: str) -> str:
    f = (flavor or "").strip().lower()
    aliases = {"py": "python", "python3": "python", "re": "python", "js": "javascript",
               "ecmascript": "javascript", "node": "javascript", "typescript": "javascript",
               "ts": "javascript"}
    f = aliases.get(f, f)
    if f not in FLAVORS:
        raise ValueError(f"Unknown flavor {flavor!r}. Use 'python' or 'javascript'.")
    return f


def check_mode(mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"mode must be one of: {', '.join(MODES)}")
    return mode


# rendering ------------------------------------------------------------------

def render(codes: list[int], flavor: str, flags: str) -> dict:
    """A concrete string in the form callers can use and humans can read."""
    if flavor == "javascript" and "u" not in flags:
        text = _from_utf16(codes)
    else:
        text = "".join(map(chr, codes))
    has_surrogate = any(0xD800 <= ord(c) <= 0xDFFF for c in text)
    return {"text": None if has_surrogate else text, "shown": show_string(codes),
            "length": len(codes)}


def _from_utf16(units: list[int]) -> str:
    out, i = [], 0
    while i < len(units):
        u = units[i]
        if 0xD800 <= u <= 0xDBFF and i + 1 < len(units) and 0xDC00 <= units[i + 1] <= 0xDFFF:
            out.append(chr(0x10000 + ((u - 0xD800) << 10) + (units[i + 1] - 0xDC00)))
            i += 2
        else:
            out.append(chr(u))
            i += 1
    return "".join(out)


# exploring automata ---------------------------------------------------------

def _bfs_pair(d1: DFA, d2: DFA, alpha: Alphabet, want: int):
    """Shortest strings in each part of the two languages.

    Returns (only_first, only_second, both, complete) where each list holds up
    to ``want`` atom sequences and ``complete`` says the search covered every
    reachable pair of states.
    """
    start = (d1.start, d2.start)
    parent: dict[tuple[int, int], Optional[tuple[tuple[int, int], int]]] = {start: None}
    queue = deque([start])
    only1: list[list[int]] = []
    only2: list[list[int]] = []
    both: list[list[int]] = []
    natoms = len(alpha.atoms)
    while queue:
        node = queue.popleft()
        a1, a2 = d1.accepts(node[0]), d2.accepts(node[1])
        if a1 != a2 or (a1 and len(both) < 1):
            path = _path(parent, node)
            if a1 and not a2 and len(only1) < want:
                only1.append(path)
            elif a2 and not a1 and len(only2) < want:
                only2.append(path)
            elif a1 and a2:
                both.append(path)
        if len(only1) >= want and len(only2) >= want and both:
            return only1, only2, both, False
        if d1.dead(node[0]) and d2.dead(node[1]):
            continue
        for atom in range(natoms):
            nxt = (d1.step(node[0], atom), d2.step(node[1], atom))
            if nxt not in parent:
                if len(parent) >= MAX_PRODUCT_STATES:
                    raise Budget("product too large")
                parent[nxt] = (node, atom)
                queue.append(nxt)
    return only1, only2, both, True


def _path(parent, node) -> list[int]:
    out = []
    while parent[node] is not None:
        node, atom = parent[node]
        out.append(atom)
    return out[::-1]


def _codes(alpha: Alphabet, atoms: list[int]) -> list[int]:
    return [alpha.reps[a] for a in atoms]


def _verify(flavor: str, pattern: str, flags: str, mode: str, strings: list[str],
            expected: list[bool]) -> Optional[str]:
    """Check the real engine agrees; return the engine name, None if unavailable."""
    if not strings:
        return engines.engine_name(flavor)
    results = engines.run(flavor, pattern, flags, mode, strings)
    if results is None:
        return None
    for s, r, want in zip(strings, results, expected):
        if r["match"] != want:
            raise AssertionError(
                f"internal check failed: the model says {pattern!r} "
                f"{'matches' if want else 'does not match'} {s!r} in {mode} mode, "
                f"but {engines.engine_name(flavor)} disagrees. Please report this."
            )
    return engines.engine_name(flavor)


def _strings(flavor: str, flags: str, alpha: Alphabet, paths: list[list[int]]) -> list[dict]:
    return [render(_codes(alpha, p), flavor, flags) for p in paths]


def _engine_strings(items: list[dict]) -> list[str]:
    return [i["text"] for i in items if i["text"] is not None]


# public operations ----------------------------------------------------------

def compare(pattern_a: str, pattern_b: str, flavor: str = "python", flags_a: str = "",
            flags_b: Optional[str] = None, mode: str = "fullmatch", examples: int = 3) -> dict:
    flavor = normalize_flavor(flavor)
    check_mode(mode)
    flags_b = flags_a if flags_b is None else flags_b
    pa, pb = parse(pattern_a, flavor, flags_a), parse(pattern_b, flavor, flags_b)
    if pa.universe != pb.universe:
        raise ValueError("Both patterns need the same input model; with JavaScript, use the "
                         "u flag on both or on neither.")
    na, nb = machine_for(pa, mode), machine_for(pb, mode)
    alpha = alphabet_for([na, nb], pa.universe)
    da, db = DFA(na, alpha), DFA(nb, alpha)
    try:
        only_a, only_b, both, complete = _bfs_pair(da, db, alpha, max(1, min(examples, 10)))
    except Budget:
        return {"decided": False, "reason": "The patterns are too large to compare within this tool's limits."}
    ex_a = _strings(flavor, flags_a, alpha, only_a)
    ex_b = _strings(flavor, flags_b, alpha, only_b)
    ex_both = _strings(flavor, flags_a, alpha, both[:1])
    confirmed = _confirm_pair(flavor, pattern_a, flags_a, pattern_b, flags_b, mode, ex_a, ex_b, ex_both)
    # The search only stops early once every kind of example has been found,
    # so an empty list always comes from an exhaustive search.
    if not only_a and not only_b:
        relation = "equivalent"
    elif not only_a:
        relation = "a_subset_of_b"
    elif not only_b:
        relation = "b_subset_of_a"
    else:
        relation = "overlap" if both else "disjoint"
    summary = {
        "equivalent": f"Equivalent: the two patterns accept exactly the same strings ({MODE_MEANING[mode]}).",
        "a_subset_of_b": "Not equivalent: every string A accepts, B accepts too, but B also accepts more.",
        "b_subset_of_a": "Not equivalent: every string B accepts, A accepts too, but A also accepts more.",
        "overlap": "Not equivalent: each pattern accepts strings the other rejects.",
        "disjoint": "Not equivalent: no string is accepted by both patterns.",
    }.get(relation, "Not equivalent.")
    return {
        "decided": True,
        "relation": relation,
        "equivalent": relation == "equivalent",
        "summary": summary,
        "mode": mode,
        "mode_meaning": MODE_MEANING[mode],
        "flavor": flavor,
        "accepted_by_a_only": ex_a,
        "accepted_by_b_only": ex_b,
        "accepted_by_both": ex_both,
        "examples_confirmed_by": confirmed,
        "note": ("Examples are the shortest strings that show each difference. 'search' "
                 "equivalence means the same strings contain a match; the matched spans "
                 "can still differ.") if mode == "search" else
                "Examples are the shortest strings that show each difference.",
    }


def _confirm_pair(flavor, pa, fa, pb, fb, mode, ex_a, ex_b, ex_both) -> Optional[str]:
    strings_a = _engine_strings(ex_a) + _engine_strings(ex_b) + _engine_strings(ex_both)
    exp_a = [True] * len(_engine_strings(ex_a)) + [False] * len(_engine_strings(ex_b)) + [True] * len(_engine_strings(ex_both))
    exp_b = [False] * len(_engine_strings(ex_a)) + [True] * len(_engine_strings(ex_b)) + [True] * len(_engine_strings(ex_both))
    e1 = _verify(flavor, pa, fa, mode, strings_a, exp_a)
    _verify(flavor, pb, fb, mode, strings_a, exp_b)
    return e1


def portability(pattern: str, from_flavor: str, to_flavor: str, from_flags: str = "",
                to_flags: Optional[str] = None, mode: str = "fullmatch", examples: int = 3) -> dict:
    src, dst = normalize_flavor(from_flavor), normalize_flavor(to_flavor)
    check_mode(mode)
    to_flags = _translate_flags(from_flags, src, dst) if to_flags is None else to_flags
    result: dict = {"pattern": pattern, "from": {"flavor": src, "flags": from_flags},
                    "to": {"flavor": dst, "flags": to_flags}, "mode": mode}
    ps = parse(pattern, src, from_flags)
    try:
        pd = parse(pattern, dst, to_flags)
    except (ValueError, Unsupported) as exc:
        result.update(same_meaning=False, compiles_in_target=False,
                      summary=f"The pattern doesn't work as-is in {dst}: {exc}")
        return result
    universe = ps.universe & pd.universe
    note = None
    if universe != ps.universe or universe != pd.universe:
        universe = CharSet([(0, 0xD7FF), (0xE000, MAX_CODE_UNIT)])
        note = ("Compared on strings of Basic Multilingual Plane characters only, because "
                "JavaScript without the u flag sees emoji and other astral characters as "
                "two separate code units.")
    ps.universe = pd.universe = universe
    ns, nd = machine_for(ps, mode), machine_for(pd, mode)
    alpha = alphabet_for([ns, nd], universe)
    ds, dd = DFA(ns, alpha), DFA(nd, alpha)
    try:
        only_s, only_d, both, complete = _bfs_pair(ds, dd, alpha, max(1, min(examples, 10)))
    except Budget:
        result.update(decided=False, summary="Too large to compare within this tool's limits.")
        return result
    ex_s = _strings(src, from_flags, alpha, only_s)
    ex_d = _strings(dst, to_flags, alpha, only_d)
    same = not only_s and not only_d and complete
    checked = []
    for flavor, pat, flags, items, want in ((src, pattern, from_flags, ex_s, True),
                                           (src, pattern, from_flags, ex_d, False),
                                           (dst, pattern, to_flags, ex_s, False),
                                           (dst, pattern, to_flags, ex_d, True)):
        strs = _engine_strings(items)
        name = _verify(flavor, pat, flags, mode, strs, [want] * len(strs))
        if name and name not in checked:
            checked.append(name)
    result.update(
        decided=True, compiles_in_target=True, same_meaning=same,
        summary=(f"Same meaning in {src} and {dst} ({MODE_MEANING[mode]})." if same else
                 f"The pattern compiles in both, but {src} and {dst} accept different strings."),
        accepted_only_in_source=ex_s, accepted_only_in_target=ex_d,
        examples_confirmed_by=checked,
    )
    if note:
        result["note"] = note
    return result


def _translate_flags(flags: str, src: str, dst: str) -> str:
    if src == dst:
        return flags
    common = "".join(f for f in flags if f in "ims")
    if dst == "javascript":
        return common
    return common


def examples(pattern: str, flavor: str = "python", flags: str = "", mode: str = "fullmatch",
             count: int = 8, seed: int = 0) -> dict:
    flavor = normalize_flavor(flavor)
    check_mode(mode)
    count = max(1, min(count, 50))
    p = parse(pattern, flavor, flags)
    nfa = machine_for(p, mode)
    alpha = alphabet_for([nfa], p.universe)
    d = DFA(nfa, alpha)
    matching = _shortest_accepted(d, alpha, count)
    rng = random.Random(seed)
    seen = {tuple(m) for m in matching}
    walks = 0
    while len(matching) < count and walks < count * 40:
        walks += 1
        w = _random_walk(d, alpha, rng)
        if w is not None and tuple(w) not in seen:
            seen.add(tuple(w))
            matching.append(w)
    matching_codes = [_codes(alpha, m) if i < 3 else _varied(alpha, m, rng)
                      for i, m in enumerate(matching)]
    near = _near_misses(d, alpha, matching[: max(3, count // 2)], count)
    match_items = [render(c, flavor, flags) for c in matching_codes]
    near_items = [render(_codes(alpha, n), flavor, flags) for n in near]
    confirmed = _verify(flavor, pattern, flags, mode,
                        _engine_strings(match_items) + _engine_strings(near_items),
                        [True] * len(_engine_strings(match_items)) + [False] * len(_engine_strings(near_items)))
    empty = not matching
    return {
        "flavor": flavor, "mode": mode, "mode_meaning": MODE_MEANING[mode],
        "matches_nothing": empty,
        "matching": match_items,
        "near_misses": near_items,
        "confirmed_by": confirmed,
        "note": "Near misses are strings one edit away from a match that the pattern rejects; "
                "they make good negative test cases.",
    }


def _varied(alpha: Alphabet, atoms: list[int], rng: random.Random) -> list[int]:
    out = []
    for a in atoms:
        atom = alpha.atoms[a]
        choices = [c for c in _sample_members(atom, rng)]
        out.append(rng.choice(choices) if choices else alpha.reps[a])
    return out


def _sample_members(atom: CharSet, rng: random.Random) -> list[int]:
    ascii_part = atom & CharSet([(0x21, 0x7E)])
    if ascii_part:
        members = list(ascii_part)
        return rng.sample(members, min(len(members), 8))
    return [atom.pick()]


def _shortest_accepted(d: DFA, alpha: Alphabet, count: int) -> list[list[int]]:
    parent = {d.start: None}
    queue = deque([d.start])
    found: list[list[int]] = []
    while queue and len(found) < count:
        s = queue.popleft()
        if d.accepts(s):
            found.append(_path(parent, s))
        if d.dead(s):
            continue
        for atom in range(len(alpha.atoms)):
            t = d.step(s, atom)
            if t not in parent:
                if len(parent) > 20_000:
                    return found
                parent[t] = (s, atom)
                queue.append(t)
    return found


def _random_walk(d: DFA, alpha: Alphabet, rng: random.Random, max_len: int = 24) -> Optional[list[int]]:
    s, path = d.start, []
    for _ in range(max_len):
        if d.accepts(s) and path and rng.random() < 0.3:
            return path
        options = [a for a in range(len(alpha.atoms)) if not d.dead(d.step(s, a))]
        if not options:
            break
        a = rng.choice(options)
        path.append(a)
        s = d.step(s, a)
    return path if d.accepts(s) else None


def _near_misses(d: DFA, alpha: Alphabet, bases: list[list[int]], count: int) -> list[list[int]]:
    out: list[list[int]] = []
    seen: set[tuple[int, ...]] = set()
    natoms = len(alpha.atoms)

    def consider(candidate: list[int]) -> None:
        key = tuple(candidate)
        if key in seen:
            return
        seen.add(key)
        if not d.accepts(d.run(candidate)):
            out.append(candidate)

    for base in bases:
        for i in range(len(base)):
            consider(base[:i] + base[i + 1:])
            for a in range(natoms):
                if a != base[i]:
                    consider(base[:i] + [a] + base[i + 1:])
            if len(out) >= count * 4:
                break
        for i in range(len(base) + 1):
            for a in range(natoms):
                consider(base[:i] + [a] + base[i:])
            if len(out) >= count * 4:
                break
    # prefer variety: distinct lengths and positions first
    out.sort(key=lambda s: (len(s), s))
    picked, lengths = [], set()
    for s in out:
        if len(picked) >= count:
            break
        if len(s) not in lengths or len(picked) < count // 2:
            picked.append(s)
            lengths.add(len(s))
    for s in out:
        if len(picked) >= count:
            break
        if s not in picked:
            picked.append(s)
    return picked


def accepts(parsed: Parsed, mode: str, text: str) -> bool:
    nfa = machine_for(parsed, mode)
    alpha = alphabet_for([nfa], parsed.universe)
    d = DFA(nfa, alpha)
    codes = engines.js_codes(text, parsed.flags) if parsed.flavor == "javascript" else [ord(c) for c in text]
    atoms = to_atoms(alpha, codes)
    return atoms is not None and d.accepts(d.run(atoms))


def test_strings(pattern: str, flavor: str = "python", flags: str = "", mode: str = "fullmatch",
                 should_match: Optional[list[str]] = None,
                 should_not_match: Optional[list[str]] = None) -> dict:
    """Run the pattern on the real engine and grade it against expectations."""
    flavor = normalize_flavor(flavor)
    check_mode(mode)
    yes, no = list(should_match or []), list(should_not_match or [])
    if not yes and not no:
        raise ValueError("Give at least one string in should_match or should_not_match.")
    if flavor == "javascript" and not engines.node_path():
        raise ValueError("Node isn't installed, so JavaScript patterns can't be run.")
    parse(pattern, flavor, flags)  # same syntax errors as the other tools
    results = engines.run(flavor, pattern, flags, mode, yes + no)
    assert results is not None
    rows, failures = [], 0
    for i, (s, r) in enumerate(zip(yes + no, results)):
        expected = i < len(yes)
        ok = r["match"] == expected
        failures += not ok
        row = {"string": s, "expected_match": expected, "matched": r["match"], "ok": ok}
        if r["span"] is not None:
            row["span"] = r["span"]
            if mode != "fullmatch":
                a, b = r["span"]
                if flavor == "python" or "u" in flags:
                    row["matched_text"] = s[a:b]
                else:
                    row["matched_text"] = _from_utf16(list(engines.js_codes(s, flags))[a:b])
        rows.append(row)
    total = len(rows)
    return {
        "engine": engines.engine_name(flavor),
        "mode": mode, "mode_meaning": MODE_MEANING[mode],
        "passed": total - failures, "failed": failures,
        "all_passed": failures == 0,
        "results": rows,
        "summary": (f"All {total} expectations hold on {engines.engine_name(flavor)}." if failures == 0
                    else f"{failures} of {total} expectations fail on {engines.engine_name(flavor)}."),
    }
