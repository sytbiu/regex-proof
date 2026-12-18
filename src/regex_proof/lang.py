"""Exact language analysis: which strings a pattern matches.

The automaton is determinised lazily. Anchors and word boundaries depend on
the characters around a position, so a deterministic state remembers what
kind of character came last, and the closure over zero-width steps is taken
only once the next character (or the end of input) is known. Python's ``$``,
which also matches just before a final newline, is handled with a small
obligation carried along the path: "the next character must be that newline,
and then the input must end".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from .charset import CharSet, partition
from .ir import Assertion, Parsed, require_regular
from .nfa import ASSERT, CHAR, EPS, NFA, build

END = -1
START = ("START",)

# obligations carried with an automaton state
FREE, NEED_NEWLINE_THEN_END, NEED_END = 0, 1, 2

MODES = ("fullmatch", "match", "search")
MAX_DFA_STATES = 60_000


class Budget(RuntimeError):
    pass


class Alphabet:
    """Disjoint atoms covering a universe of characters."""

    def __init__(self, universe: CharSet, sets: Iterable[CharSet]):
        sets = [s & universe for s in sets]
        self.universe = universe
        self.atoms: list[CharSet] = partition([universe, *sets])
        self.reps = [a.pick() for a in self.atoms]
        self._cache: dict[CharSet, frozenset[int]] = {}

    def ids(self, chars: CharSet) -> frozenset[int]:
        hit = self._cache.get(chars)
        if hit is None:
            hit = frozenset(i for i, r in enumerate(self.reps) if r in chars)
            self._cache[chars] = hit
        return hit

    def atom_of(self, c: int) -> Optional[int]:
        for i, a in enumerate(self.atoms):
            if c in a:
                return i
        return None


@dataclass
class Machine:
    """One pattern's automaton plus what is needed to determinise it."""

    nfa: NFA
    mode: str
    final: int
    newline_atom: Optional[int] = None


def machine_for(parsed: Parsed, mode: str, *, require: bool = True) -> NFA:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if require:
        require_regular(parsed, "Deciding which strings match")
    nfa = build(parsed.tree)
    universe = parsed.universe
    if mode == "search":
        loop = nfa.new()
        nfa.char(loop, universe, loop)
        nfa.eps(loop, nfa.start)
        nfa.start = loop
    if mode in ("search", "match"):
        tail = nfa.new()
        nfa.eps(nfa.accept, tail)
        nfa.char(tail, universe, tail)
        nfa.accept = tail
    return nfa


def alphabet_for(nfas: Iterable[NFA], universe: CharSet) -> Alphabet:
    sets: list[CharSet] = []
    for nfa in nfas:
        sets.extend(nfa.charsets())
        for a in nfa.assertions():
            if a.word:
                sets.append(a.word)
            if a.newlines:
                sets.append(a.newlines)
            if a.kind == "eos_nl":
                sets.append(CharSet.of("\n"))
    return Alphabet(universe, sets)


class DFA:
    """Lazy subset construction for one automaton over a shared alphabet."""

    def __init__(self, nfa: NFA, alphabet: Alphabet):
        self.nfa = nfa
        self.alpha = alphabet
        self.edges = nfa.edges
        # atom id -> frozenset of indices of the "kind" sets it belongs to
        kinds: list[CharSet] = []
        for a in nfa.assertions():
            for s in (a.word, a.newlines):
                if s and s not in kinds:
                    kinds.append(s)
        self.kinds = kinds
        self.sig = [tuple(r in k for k in kinds) for r in alphabet.reps]
        nl = CharSet.of("\n")
        self.newline_atom = next((i for i, a in enumerate(alphabet.atoms) if a == nl), None)
        self.char_ids: dict[CharSet, frozenset[int]] = {}
        self.states: dict[tuple, int] = {}
        self.keys: list[tuple] = []
        self.trans: dict[tuple[int, int], int] = {}
        self.accepting: dict[int, bool] = {}
        self.start = self._intern((frozenset({(nfa.start, FREE)}), START))

    def _intern(self, key: tuple) -> int:
        sid = self.states.get(key)
        if sid is None:
            if len(self.keys) >= MAX_DFA_STATES:
                raise Budget("automaton too large")
            sid = len(self.keys)
            self.states[key] = sid
            self.keys.append(key)
        return sid

    def _kind(self, ctx, idx: int, atom: int) -> bool:
        return ctx[idx] if ctx is not START else False

    def _passes(self, a: Assertion, prev, nxt: int) -> bool:
        k = a.kind
        if k == "bos":
            return prev is START
        if k == "eos":
            return nxt == END
        if k == "bol":
            return prev is START or prev[self.kinds.index(a.newlines)]
        if k == "eol":
            return nxt == END or self.sig[nxt][self.kinds.index(a.newlines)]
        if k in ("word", "nonword", "nonword_nonempty"):
            w = self.kinds.index(a.word)
            before = False if prev is START else prev[w]
            after = False if nxt == END else self.sig[nxt][w]
            if k == "word":
                return before != after
            if k == "nonword_nonempty" and prev is START and nxt == END:
                return False
            return before == after
        raise AssertionError(k)  # eos_nl is handled by the caller

    def closure(self, core: frozenset, prev, nxt: int) -> set[tuple[int, int]]:
        seen = set(core)
        stack = list(core)
        while stack:
            q, obl = stack.pop()
            for kind, lab, t in self.edges[q]:
                if kind == EPS:
                    item = (t, obl)
                elif kind == ASSERT:
                    if lab.kind == "eos_nl":
                        if nxt == END:
                            item = (t, obl)
                        elif nxt == self.newline_atom and obl != NEED_END:
                            # true here if this newline is the last character;
                            # a second $ at the same position adds nothing new
                            item = (t, NEED_NEWLINE_THEN_END)
                        else:
                            continue
                    elif self._passes(lab, prev, nxt):
                        item = (t, obl)
                    else:
                        continue
                else:
                    continue
                if item not in seen:
                    seen.add(item)
                    stack.append(item)
        return seen

    def step(self, sid: int, atom: int) -> int:
        key = (sid, atom)
        hit = self.trans.get(key)
        if hit is not None:
            return hit
        core, prev = self.keys[sid]
        nxt_core = set()
        for q, obl in self.closure(core, prev, atom):
            if obl == NEED_END:
                continue
            if obl == NEED_NEWLINE_THEN_END:
                if atom != self.newline_atom:
                    continue
                new_obl = NEED_END
            else:
                new_obl = FREE
            for kind, lab, t in self.edges[q]:
                if kind == CHAR and atom in self._ids(lab):
                    nxt_core.add((t, new_obl))
        res = self._intern((frozenset(nxt_core), self.sig[atom]))
        self.trans[key] = res
        return res

    def _ids(self, chars: CharSet) -> frozenset[int]:
        hit = self.char_ids.get(chars)
        if hit is None:
            hit = self.alpha.ids(chars)
            self.char_ids[chars] = hit
        return hit

    def accepts(self, sid: int) -> bool:
        hit = self.accepting.get(sid)
        if hit is None:
            core, prev = self.keys[sid]
            hit = any(q == self.nfa.accept and obl != NEED_NEWLINE_THEN_END
                      for q, obl in self.closure(core, prev, END))
            self.accepting[sid] = hit
        return hit

    def dead(self, sid: int) -> bool:
        return not self.keys[sid][0]

    def run(self, atoms: Iterable[int]) -> int:
        sid = self.start
        for a in atoms:
            sid = self.step(sid, a)
        return sid


def to_atoms(alpha: Alphabet, codes: Iterable[int]) -> Optional[list[int]]:
    out = []
    for c in codes:
        a = alpha.atom_of(c)
        if a is None:
            return None
        out.append(a)
    return out
