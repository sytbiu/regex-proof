"""Thompson-style automata built from the pattern tree.

The automaton keeps the pattern's structure: every way a backtracking engine
could split the input among the pattern's parts is a separate path. That is
what the ReDoS analysis needs; the language analysis ignores the multiplicity.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .charset import CharSet
from .ir import (Alt, Assertion, Atomic, Backref, Chars, Conditional, Group, Look,
                 Node, Repeat, Seq, Unsupported)

EPS, ASSERT, CHAR = 0, 1, 2

MAX_STATES = 40_000


class TooComplex(ValueError):
    pass


@dataclass
class NFA:
    edges: list[list[tuple]] = field(default_factory=list)
    start: int = 0
    accept: int = 0
    approximate: set[str] = field(default_factory=set)

    def new(self) -> int:
        if len(self.edges) >= MAX_STATES:
            raise TooComplex(
                f"The pattern expands to more than {MAX_STATES:,} automaton states "
                "(usually a large {n,m} count inside another repeat), which is more "
                "than this tool will analyse."
            )
        self.edges.append([])
        return len(self.edges) - 1

    def eps(self, a: int, b: int, tag: tuple | None = None) -> None:
        self.edges[a].append((EPS, tag, b))

    def char(self, a: int, chars: CharSet, b: int) -> None:
        if chars:
            self.edges[a].append((CHAR, chars, b))

    def charsets(self) -> set[CharSet]:
        return {lab for out in self.edges for kind, lab, _ in out if kind == CHAR}

    def assertions(self) -> set[Assertion]:
        return {lab for out in self.edges for kind, lab, _ in out if kind == ASSERT}


def build(tree: Node, *, lenient: bool = False) -> NFA:
    """Build an automaton for ``tree``.

    With ``lenient`` set, parts that are not regular (lookarounds,
    backreferences, atomic groups, conditionals) are replaced by a stand-in
    and the replacement is recorded in ``nfa.approximate``; otherwise they
    raise :class:`Unsupported`.
    """
    nfa = NFA()
    nfa.start = nfa.new()
    nfa.accept = nfa.new()
    _emit(nfa, tree, nfa.start, nfa.accept, lenient)
    return nfa


def _emit(nfa: NFA, node: Node, a: int, b: int, lenient: bool) -> None:
    if isinstance(node, Chars):
        nfa.char(a, node.chars, b)
    elif isinstance(node, Seq):
        if not node.items:
            nfa.eps(a, b)
            return
        cur = a
        for i, item in enumerate(node.items):
            nxt = b if i == len(node.items) - 1 else nfa.new()
            _emit(nfa, item, cur, nxt, lenient)
            cur = nxt
    elif isinstance(node, Alt):
        for item in node.items:
            s, e = nfa.new(), nfa.new()
            nfa.eps(a, s)
            _emit(nfa, item, s, e, lenient)
            nfa.eps(e, b)
    elif isinstance(node, Group):
        _emit(nfa, node.node, a, b, lenient)
    elif isinstance(node, Assertion):
        nfa.edges[a].append((ASSERT, node, b))
    elif isinstance(node, Repeat):
        _repeat(nfa, node, a, b, lenient)
    elif isinstance(node, Atomic):
        if not lenient:
            raise Unsupported("atomic group")
        nfa.approximate.add("atomic group")
        _emit(nfa, node.node, a, b, lenient)
    elif isinstance(node, Look):
        if not lenient:
            raise Unsupported("lookahead" if node.ahead else "lookbehind")
        nfa.approximate.add("lookaround")
        nfa.eps(a, b)
    elif isinstance(node, Backref):
        if not lenient:
            raise Unsupported("backreference")
        nfa.approximate.add("backreference")
        nfa.eps(a, b)
    elif isinstance(node, Conditional):
        if not lenient:
            raise Unsupported("conditional group")
        nfa.approximate.add("conditional group")
        _emit(nfa, Alt((node.yes, node.no)), a, b, lenient)
    else:  # pragma: no cover
        raise TypeError(node)


def _repeat(nfa: NFA, node: Repeat, a: int, b: int, lenient: bool) -> None:
    if node.kind == "possessive":
        if not lenient:
            raise Unsupported("possessive quantifier")
        nfa.approximate.add("possessive quantifier")
    body = node.node
    cur = a
    for _ in range(node.min):
        nxt = nfa.new()
        _emit(nfa, body, cur, nxt, lenient)
        cur = nxt
    if node.max is None:
        # cur -> body -> cur, then exit. A separate loop head keeps one
        # iteration of the body from merging with the next.
        head = nfa.new()
        nfa.eps(cur, head)
        s, e = nfa.new(), nfa.new()
        nfa.eps(head, s, ("enter", head))
        _emit(nfa, body, s, e, lenient)
        nfa.eps(e, head, ("back", head))
        nfa.eps(head, b)
        return
    optional = node.max - node.min
    for _ in range(optional):
        nfa.eps(cur, b)
        nxt = nfa.new()
        _emit(nfa, body, cur, nxt, lenient)
        cur = nxt
    nfa.eps(cur, b)
