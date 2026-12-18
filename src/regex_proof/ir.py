"""A flavor-neutral tree for parsed patterns.

Each flavor's parser turns pattern text into this tree, with every character
class already resolved to an exact :class:`CharSet` under that flavor's rules
and flags. Everything downstream (automata, equivalence, ReDoS analysis) works
on this tree only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Union

from .charset import CharSet


class Unsupported(ValueError):
    """The pattern uses a feature that an analysis cannot model exactly."""

    def __init__(self, feature: str, detail: str = ""):
        self.feature = feature
        super().__init__(detail or feature)


@dataclass(frozen=True)
class Chars:
    chars: CharSet


@dataclass(frozen=True)
class Seq:
    items: tuple["Node", ...]


@dataclass(frozen=True)
class Alt:
    items: tuple["Node", ...]


@dataclass(frozen=True)
class Repeat:
    node: "Node"
    min: int
    max: Optional[int]  # None means unbounded
    kind: str = "greedy"  # greedy | lazy | possessive


@dataclass(frozen=True)
class Group:
    node: "Node"
    index: Optional[int] = None  # capture number, None for non-capturing
    name: Optional[str] = None


@dataclass(frozen=True)
class Assertion:
    """A zero-width test of the characters on each side of a position.

    kind is one of:
      bos      the position is the start of the input
      eos      the position is the end of the input
      eos_nl   end of input, or just before a newline that ends the input
               (Python's ``$`` without MULTILINE)
      bol      start of input, or the previous character is in ``newlines``
      eol      end of input, or the next character is in ``newlines``
      word     word boundary under ``word``
      nonword  not a word boundary under ``word``
    """

    kind: str
    word: CharSet = field(default_factory=CharSet)
    newlines: CharSet = field(default_factory=CharSet)
    text: str = ""


@dataclass(frozen=True)
class Look:
    node: "Node"
    ahead: bool
    negate: bool


@dataclass(frozen=True)
class Backref:
    ref: str


@dataclass(frozen=True)
class Atomic:
    node: "Node"


@dataclass(frozen=True)
class Conditional:
    ref: str
    yes: "Node"
    no: "Node"


Node = Union[Chars, Seq, Alt, Repeat, Group, Assertion, Look, Backref, Atomic, Conditional]

EMPTY = Seq(())


@dataclass
class Parsed:
    """A pattern parsed under one flavor."""

    flavor: str
    pattern: str
    flags: str
    tree: Node
    universe: CharSet  # every character the flavor's input can contain
    groups: int = 0

    def features(self) -> set[str]:
        found: set[str] = set()
        _walk_features(self.tree, found)
        return found


def _walk_features(node: Node, found: set[str]) -> None:
    if isinstance(node, (Seq, Alt)):
        for item in node.items:
            _walk_features(item, found)
    elif isinstance(node, Repeat):
        if node.kind == "possessive":
            found.add("possessive quantifier")
        _walk_features(node.node, found)
    elif isinstance(node, Group):
        _walk_features(node.node, found)
    elif isinstance(node, Look):
        found.add("lookbehind" if not node.ahead else "lookahead")
        _walk_features(node.node, found)
    elif isinstance(node, Backref):
        found.add("backreference")
    elif isinstance(node, Atomic):
        found.add("atomic group")
        _walk_features(node.node, found)
    elif isinstance(node, Conditional):
        found.add("conditional group")
        _walk_features(node.yes, found)
        _walk_features(node.no, found)
    elif isinstance(node, Assertion):
        found.add("anchor")


NON_REGULAR = ("backreference", "lookahead", "lookbehind", "atomic group",
               "possessive quantifier", "conditional group")


def require_regular(parsed: Parsed, what: str) -> None:
    bad = sorted(parsed.features() & set(NON_REGULAR))
    if bad:
        raise Unsupported(
            bad[0],
            f"{what} needs a pattern made of plain regular-expression parts, "
            f"but this one uses {', '.join(bad)}. This tool doesn't model those "
            "exactly (a backreference can match sets of strings no finite "
            "automaton can, and the others need machinery it doesn't have), so "
            "it won't guess. You can still test the pattern against example strings.",
        )
