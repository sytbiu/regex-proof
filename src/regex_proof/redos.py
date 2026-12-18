"""Catastrophic backtracking (ReDoS): find it, build an attack, measure it.

The model follows how backtracking engines (Python's ``re``, JavaScript's
RegExp, PCRE, Java) search: when an attempt fails, the engine retries every
other way of splitting the input among the pattern's parts. If some part of
the pattern can read the same text along two different paths and come back to
where it started, the number of retries doubles with every repetition of that
text (exponential). If two loops can share the same text, the retries grow as
a power of the input length (polynomial).

1. The pattern becomes an automaton without empty steps, where every distinct
   way the engine can reach a character test is kept as a separate edge (an
   iteration of a loop that consumes nothing is not counted, as engines
   refuse those).
2. Exponential: a state that two different paths leave and re-enter on the
   same text (found on the product of the automaton with itself).
3. Polynomial: states p != q where p loops on some text w, p reaches q on w,
   and q loops on w (found on the triple product); chains of these give the
   degree.
4. The attack string is a prefix that reaches the loop, the loop text
   repeated, and a suffix chosen with the exact language automaton so the
   whole match fails, forcing the engine to try everything.
5. The attack is run on the real engine with growing sizes, in a separate
   process with a time limit, and the growth is measured.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from . import engines
from .analysis import normalize_flavor, parse, render, check_mode
from .charset import CharSet
from .ir import NON_REGULAR, Parsed
from .lang import DFA, Budget, alphabet_for, machine_for
from .nfa import ASSERT, CHAR, NFA, TooComplex, build

PATH_WORK_LIMIT = 400_000
PAIR_LIMIT = 400_000
TRIPLE_LIMIT = 300_000


@dataclass
class Edge:
    src: int
    chars: CharSet
    dst: int
    mult: int  # 1, or 2 meaning "two or more distinct routes"
    eid: int


@dataclass
class Graph:
    start: int
    edges: dict[int, list[Edge]] = field(default_factory=dict)
    approximate: set[str] = field(default_factory=set)


def _eps_free(nfa: NFA) -> Graph:
    """Collapse empty steps, keeping how many distinct routes lead to each test."""
    g = Graph(nfa.start, approximate=set(nfa.approximate))
    todo = deque([nfa.start])
    done: set[int] = set()
    eid = 0
    work = 0
    while todo:
        p = todo.popleft()
        if p in done:
            continue
        done.add(p)
        counts: dict[tuple[int, int], int] = {}
        at_start = p == g.start
        stack: list[tuple[int, frozenset, bool]] = [(p, frozenset(), False)]
        while stack:
            u, entered, ended = stack.pop()
            work += 1
            if work > PATH_WORK_LIMIT:
                g.approximate.add("path counting cut short")
                stack.clear()
                break
            for idx, (kind, lab, t) in enumerate(nfa.edges[u]):
                if kind == CHAR:
                    if ended:
                        continue  # nothing can follow the end of the input
                    key = (u, idx)
                    counts[key] = min(2, counts.get(key, 0) + 1)
                elif kind == ASSERT:
                    if lab.kind == "bos" and not at_start:
                        continue  # only true before the first character
                    stack.append((t, entered, ended or lab.kind == "eos"))
                else:
                    if lab is None:
                        stack.append((t, entered, ended))
                    elif lab[0] == "enter":
                        stack.append((t, entered | {lab[1]}, ended))
                    elif lab[0] == "back":
                        if lab[1] in entered:
                            continue  # an empty iteration; engines refuse it
                        stack.append((t, entered, ended))
        out = []
        for (u, idx), m in counts.items():
            _, chars, t = nfa.edges[u][idx]
            out.append(Edge(p, chars, t, m, eid))
            eid += 1
            if t not in done:
                todo.append(t)
        g.edges[p] = out
    return g


def _tarjan(nodes, succ) -> dict:
    """Strongly connected components; returns node -> component id."""
    index: dict = {}
    low: dict = {}
    comp: dict = {}
    on: set = set()
    st: list = []
    counter = 0
    cid = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(succ(root)))]
        index[root] = low[root] = counter
        counter += 1
        st.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    st.append(w)
                    on.add(w)
                    work.append((w, iter(succ(w))))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                while True:
                    w = st.pop()
                    on.discard(w)
                    comp[w] = cid
                    if w == v:
                        break
                cid += 1
    return comp


def _pair_edges(g: Graph, a: int, b: int):
    for e1 in g.edges.get(a, ()):
        for e2 in g.edges.get(b, ()):
            common = e1.chars & e2.chars
            if not common:
                continue
            if e1.eid != e2.eid:
                yield (e1.dst, e2.dst), common, True
            else:
                yield (e1.dst, e2.dst), common, False
                if e1.mult > 1:
                    yield (e1.dst, e2.dst), common, True


def _find_exponential(g: Graph):
    """Return (state, pump_chars) for an exponential loop, or None."""
    nodes = list(g.edges)
    base_comp = _tarjan(nodes, lambda v: [e.dst for e in g.edges.get(v, ())])
    cyclic = {v for v in nodes if any(base_comp.get(e.dst) == base_comp[v] for e in g.edges.get(v, ()))}
    seeds = [(q, q) for q in nodes if q in cyclic]
    seen: set = set(seeds)
    queue = deque(seeds)
    succ: dict = {}
    while queue:
        node = queue.popleft()
        if node[0] not in cyclic or node[1] not in cyclic:
            succ[node] = []
            continue
        if base_comp[node[0]] != base_comp[node[1]]:
            succ[node] = []
            continue
        lst = list(_pair_edges(g, *node))
        succ[node] = lst
        for nxt, _, _ in lst:
            if nxt not in seen:
                if len(seen) > PAIR_LIMIT:
                    g.approximate.add("pair search cut short")
                    queue.clear()
                    break
                seen.add(nxt)
                queue.append(nxt)
    comp = _tarjan(list(succ), lambda v: [n for n, _, _ in succ.get(v, ())])
    for q in sorted(cyclic):
        d = (q, q)
        if d not in comp:
            continue
        c = comp[d]
        for u in succ:
            if comp.get(u) != c:
                continue
            for v, chars, diverge in succ[u]:
                if diverge and comp.get(v) == c:
                    w1 = _pair_path(succ, comp, c, d, u)
                    w2 = _pair_path(succ, comp, c, v, d)
                    if w1 is not None and w2 is not None:
                        return q, w1 + [chars] + w2
    return None


def _pair_path(succ, comp, c, a, b):
    if a == b:
        return []
    parent = {a: None}
    queue = deque([a])
    while queue:
        u = queue.popleft()
        for v, chars, _ in succ.get(u, ()):
            if comp.get(v) != c or v in parent:
                continue
            parent[v] = (u, chars)
            if v == b:
                out = []
                while parent[v] is not None:
                    v, ch = parent[v]
                    out.append(ch)
                return out[::-1]
            queue.append(v)
    return None


def _find_polynomial(g: Graph) -> list[list[tuple[int, int, list[CharSet]]]]:
    """Chains of loops that can share the same text, longest first.

    A link p -> q needs a word w with p ->w p, p ->w q and q ->w q, where p and
    q are in different strongly connected parts (inside one part that would
    be the exponential case). A chain of k links gives degree k + 1.
    """
    nodes = list(g.edges)
    base_comp = _tarjan(nodes, lambda v: [e.dst for e in g.edges.get(v, ())])
    loops = [v for v in nodes if any(base_comp.get(e.dst) == base_comp[v] for e in g.edges.get(v, ()))]
    reach = {v: _reachable(g, v) for v in loops}
    links: dict[int, list[tuple[int, list[CharSet]]]] = {}
    budget = [TRIPLE_LIMIT]
    for p in loops:
        for q in loops:
            if base_comp[p] == base_comp[q] or q not in reach[p] or budget[0] <= 0:
                continue
            w = _triple(g, (p, p, q), (p, q, q), budget)
            if w is not None:
                links.setdefault(p, []).append((q, w))
    if budget[0] <= 0:
        g.approximate.add("polynomial search cut short")
    memo: dict[int, list] = {}

    def longest(p):
        # links go strictly forward between strongly connected parts, so this terminates
        if p not in memo:
            best: list = []
            for q, w in links.get(p, ()):
                cand = [(p, q, w)] + longest(q)
                if len(cand) > len(best):
                    best = cand
            memo[p] = best
        return memo[p]

    chains = []
    for p in links:
        for q, w in links[p]:
            chains.append([(p, q, w)] + longest(q))
    chains.sort(key=len, reverse=True)
    return chains[:8]


def _reachable(g: Graph, v: int) -> set[int]:
    seen = {v}
    stack = [v]
    while stack:
        u = stack.pop()
        for e in g.edges.get(u, ()):
            if e.dst not in seen:
                seen.add(e.dst)
                stack.append(e.dst)
    return seen


def _triple(g: Graph, src, dst, budget) -> Optional[list[CharSet]]:
    parent = {src: None}
    queue = deque([src])
    while queue:
        budget[0] -= 1
        if budget[0] <= 0:
            return None
        node = queue.popleft()
        a, b, c = node
        for e1 in g.edges.get(a, ()):
            for e2 in g.edges.get(b, ()):
                c12 = e1.chars & e2.chars
                if not c12:
                    continue
                for e3 in g.edges.get(c, ()):
                    common = c12 & e3.chars
                    if not common:
                        continue
                    nxt = (e1.dst, e2.dst, e3.dst)
                    if nxt in parent:
                        continue
                    parent[nxt] = (node, common)
                    if nxt == dst:
                        out = []
                        while parent[nxt] is not None:
                            nxt, ch = parent[nxt]
                            out.append(ch)
                        return out[::-1]
                    queue.append(nxt)
    return None


def _prefix(g: Graph, target: int) -> Optional[list[CharSet]]:
    parent = {g.start: None}
    queue = deque([g.start])
    while queue:
        u = queue.popleft()
        if u == target:
            out = []
            while parent[u] is not None:
                u, ch = parent[u]
                out.append(ch)
            return out[::-1]
        for e in g.edges.get(u, ()):
            if e.dst not in parent:
                parent[e.dst] = (u, e.chars)
                queue.append(e.dst)
    return None


# attack construction --------------------------------------------------------

def _pick(chars: CharSet) -> int:
    return chars.pick()


class _Language:
    """Membership for the whole pattern, used to choose a failing suffix."""

    def __init__(self, parsed: Parsed, mode: str):
        nfa = machine_for(parsed, mode)
        self.alpha = alphabet_for([nfa], parsed.universe)
        self.dfa = DFA(nfa, self.alpha)

    def atoms(self, codes: list[int]) -> list[int]:
        return [self.alpha.atom_of(c) for c in codes]

    def state(self, codes: list[int]) -> int:
        return self.dfa.run(self.atoms(codes))

    def rejects(self, codes: list[int]) -> bool:
        return not self.dfa.accepts(self.state(codes))


def _suffixes(lang: Optional[_Language], head: list[int], pumps: list[list[int]],
              universe: CharSet) -> list[list[int]]:
    """Candidate suffixes, best first, that make the whole attempt fail."""
    def attack(n, z):
        out = list(head)
        for p in pumps:
            out.extend(p * n)
        return out + z

    if lang is not None:
        found: list[list[int]] = []
        start = lang.state(attack(6, []))
        parent = {start: None}
        queue = deque([start])
        while queue and len(found) < 3:
            s = queue.popleft()
            path = []
            u = s
            while parent[u] is not None:
                u, a = parent[u]
                path.append(lang.alpha.reps[a])
            z = path[::-1]
            if all(lang.rejects(attack(n, z)) for n in (1, 2, 3, 5, 6, 9, 12)):
                found.append(z)
                if len(found) >= 3:
                    break
            if len(parent) > 5000:
                break
            for a in range(len(lang.alpha.atoms)):
                t = lang.dfa.step(s, a)
                if t not in parent:
                    parent[t] = (s, a)
                    queue.append(t)
        return found
    return []


def _engine_suffixes(flavor, pattern, flags, mode, head, pumps, nfa: NFA, universe: CharSet):
    """Without an exact automaton, try one-character suffixes on the real engine."""
    alpha = alphabet_for([nfa], universe)
    cands: list[list[int]] = [[]] + [[r] for r in alpha.reps[:40]] + [[ord("!")], [0]]
    cands = [z for i, z in enumerate(cands) if z not in cands[:i] and all(c in universe for c in z)]

    def attack(n, z):
        out = list(head)
        for p in pumps:
            out.extend(p * n)
        return out + z

    strings, owners = [], []
    for z in cands:
        for n in (2, 4):
            # For JavaScript without u these are code units; a lone surrogate
            # passes through js_codes unchanged.
            strings.append("".join(map(chr, attack(n, z))))
            owners.append(tuple(z))
    try:
        res = engines.run(flavor, pattern, flags, mode, strings)
    except Exception:
        return []
    if res is None:
        return []
    matched = {o for o, r in zip(owners, res) if r["match"]}
    return [z for z in cands if tuple(z) not in matched][:3]


@dataclass
class Measurement:
    n: int
    length: int
    seconds: Optional[float]  # None means it hit the time limit


def _measure(flavor, pattern, flags, mode, build_attack, exponential: bool,
             time_limit: float, deadline: float) -> list[Measurement]:
    out: list[Measurement] = []
    ns = ([6, 10, 14, 18, 20, 22, 24, 26, 28, 30, 32, 36, 40] if exponential else
          [1000, 2000, 4000, 8000, 16000, 32000, 64000, 128000, 256000])
    for n in ns:
        if time.monotonic() > deadline:
            break
        codes = build_attack(n)
        if len(codes) > 600_000:
            break
        secs = engines.time_once(flavor, pattern, flags, mode, codes, timeout=time_limit)
        out.append(Measurement(n, len(codes), secs))
        if secs is None or secs > time_limit / 4:
            break
    return out


def _growth(points: list[Measurement], exponential: bool) -> dict:
    usable = [p for p in points if p.seconds is not None and p.seconds >= 0.005]
    timed_out = any(p.seconds is None for p in points)
    slowest = max((p.seconds for p in points if p.seconds is not None), default=0.0)
    info: dict = {"timed_out": timed_out, "slowest_seconds": round(slowest, 4)}
    if len(usable) >= 2:
        # least-squares slope over all usable points, steadier than the last two
        if exponential:
            xs = [p.n for p in usable]
        else:
            xs = [math.log(p.length) for p in usable]
        ys = [math.log(p.seconds) for p in usable]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        den = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0
        if exponential:
            info["time_multiplier_per_repeat"] = round(math.exp(slope), 3)
        else:
            info["exponent"] = round(slope, 2)
    return info


def check(pattern: str, flavor: str = "python", flags: str = "", mode: str = "search",
          measure: bool = True, time_limit: float = 2.0, total_time: float = 20.0) -> dict:
    flavor = normalize_flavor(flavor)
    check_mode(mode)
    parsed = parse(pattern, flavor, flags)
    try:
        nfa = build(parsed.tree, lenient=True)
    except TooComplex as exc:
        return {"verdict": "unknown", "summary": str(exc)}
    if mode == "search":
        # The engine tries position 0, then 1, 2, ...: model the later tries
        # with a loop that has already read something, so ^ / \A fail there.
        first, later = nfa.new(), nfa.new()
        nfa.eps(first, nfa.start)
        nfa.char(first, parsed.universe, later)
        nfa.char(later, parsed.universe, later)
        nfa.eps(later, nfa.start)
        nfa.start = first
    g = _eps_free(nfa)
    approx = sorted(g.approximate)
    regular = not (parsed.features() & set(NON_REGULAR))
    lang = None
    if regular:
        try:
            lang = _Language(parsed, mode)
        except (Budget, TooComplex):
            lang = None

    result: dict = {"flavor": flavor, "mode": mode, "engine": engines.engine_name(flavor)}

    def heads(prefix_sets, pumps):
        """A plain prefix, and one built from the repeated text's own characters
        (an arbitrary first character can let another branch match at once)."""
        out = [[_pick(c) for c in prefix_sets]]
        pool = [c for p in pumps for c in p]
        alt = [next((x for x in pool if x in c), _pick(c)) for c in prefix_sets]
        if alt != out[0]:
            out.append(alt)
        return out

    def candidates():
        exp = _find_exponential(g)
        if exp is not None:
            q, pump_sets = exp
            pumps = [[_pick(c) for c in pump_sets]]
            for head in heads(_prefix(g, q) or [], pumps):
                yield "exponential", None, head, pumps
        for chain in _find_polynomial(g):
            pumps = [[_pick(c) for c in w] for _, _, w in chain]
            for head in heads(_prefix(g, chain[0][0]) or [], pumps):
                yield "polynomial", len(chain) + 1, head, pumps

    found = None
    unexploitable = None
    for kind, degree, head, pumps in candidates():
        if lang is not None:
            suffixes = _suffixes(lang, head, pumps, parsed.universe)
        else:
            suffixes = _engine_suffixes(flavor, pattern, flags, mode, head, pumps, nfa, parsed.universe)
        if suffixes:
            found = (kind, degree, head, pumps, suffixes)
            break
        unexploitable = unexploitable or kind
    if found is None:
        if unexploitable is None:
            result.update(
                verdict="safe",
                static="linear",
                summary=("No ambiguity found: a backtracking engine never has two ways to "
                         "read the same text here, so matching time grows linearly with the input."
                         + (" Some parts were approximated: " + ", ".join(approx) + "." if approx else "")),
                approximated=approx,
            )
        elif lang is not None:
            result.update(
                verdict="not_exploitable", static=unexploitable, approximated=approx,
                summary=("The pattern has ambiguous loops, but every input that reaches them "
                         "can still finish with a match, so the engine never has to try every "
                         "split. It is safe as written, though small edits could expose it."))
        else:
            result.update(
                verdict="unknown", static=unexploitable, approximated=approx,
                summary=("The pattern has ambiguous loops, but no input tried made the match fail "
                         "after them, so the attack couldn't be confirmed. Parts of the pattern "
                         "were approximated: " + ", ".join(approx) + "."))
        return result
    kind, degree, head, pumps, suffixes = found

    def attack(n: int, z: list[int]) -> list[int]:
        out = list(head)
        for p in pumps:
            out.extend(p * n)
        return out + z

    attack_info = {
        "prefix": render(head, flavor, flags),
        "repeat": [render(p, flavor, flags) for p in pumps],
        "suffix": render(suffixes[0], flavor, flags),
    }
    result.update(static=kind, degree=degree, attack=attack_info, approximated=approx)
    if kind == "exponential":
        result["explanation"] = ("Part of the pattern can read the repeated text in two different "
                                 "ways and loop back, so each extra repetition doubles the work when the match fails.")
    else:
        result["explanation"] = (f"{degree} loops (counting the search over start positions in search mode) "
                                 "can each take a share of the same repeated text, so a failing match "
                                 f"tries about n^{degree} splits.")

    if not measure:
        result.update(verdict="vulnerable_unconfirmed",
                      summary=f"Static analysis finds {kind} backtracking; not measured.")
        return result
    if flavor == "javascript" and not engines.node_path():
        result.update(verdict="vulnerable_unconfirmed",
                      summary=f"Static analysis finds {kind} backtracking; Node isn't installed to measure it.")
        return result

    deadline = time.monotonic() + total_time
    best = None
    for z in suffixes[:3]:
        pts = _measure(flavor, pattern, flags, mode, lambda n, z=z: attack(n, z), kind == "exponential",
                       time_limit, deadline)
        g_info = _growth(pts, kind == "exponential")
        score = (g_info["timed_out"], g_info["slowest_seconds"])
        if best is None or score > best[0]:
            best = (score, z, pts, g_info)
        if g_info["timed_out"] or g_info["slowest_seconds"] > 0.25:
            break
    assert best is not None
    _, z, pts, g_info = best
    attack_info["suffix"] = render(z, flavor, flags)
    result["measurements"] = [{"repeats": p.n, "input_length": p.length,
                               "seconds": None if p.seconds is None else round(p.seconds, 5)}
                              for p in pts]
    result["growth"] = g_info
    slow = g_info["timed_out"] or g_info["slowest_seconds"] >= 0.1
    worst = pts[-1] if pts else None
    if slow and worst is not None:
        when = (f"more than {time_limit:g} s" if worst.seconds is None else f"{worst.seconds:.2f} s")
        result["verdict"] = "vulnerable"
        if kind == "exponential":
            result["summary"] = (f"Vulnerable (exponential): {worst.length} characters already take {when} "
                                 f"on {engines.engine_name(flavor)}, and each extra repetition multiplies the time.")
        else:
            exp_txt = f" (measured growth about n^{g_info['exponent']})" if "exponent" in g_info else ""
            result["summary"] = (f"Vulnerable (polynomial, degree {degree}){exp_txt}: an input of "
                                 f"{worst.length:,} characters takes {when} on {engines.engine_name(flavor)}.")
    else:
        result["verdict"] = "flagged_not_reproduced"
        result["summary"] = (f"The structure allows {kind} backtracking, but "
                             f"{engines.engine_name(flavor)} handled the attack quickly "
                             f"(slowest run {g_info['slowest_seconds']:.3f} s), probably thanks to an "
                             "engine optimization. Other engines may not be so lucky.")
    return result
