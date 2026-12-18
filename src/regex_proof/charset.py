"""Sets of characters, stored as sorted, disjoint, non-adjacent closed intervals.

A character is an integer: a Unicode code point for Python patterns and for
JavaScript patterns with the ``u`` flag, or a UTF-16 code unit for JavaScript
patterns without it.
"""

from __future__ import annotations

from bisect import bisect_right
from typing import Iterable, Iterator

MAX_CODE_POINT = 0x10FFFF
MAX_CODE_UNIT = 0xFFFF


class CharSet:
    __slots__ = ("ranges", "_hash")

    def __init__(self, ranges: Iterable[tuple[int, int]] = ()):
        self.ranges: tuple[tuple[int, int], ...] = _normalize(ranges)
        self._hash = hash(self.ranges)

    # construction -----------------------------------------------------------
    @classmethod
    def of(cls, *chars: int | str) -> "CharSet":
        return cls((_ord(c), _ord(c)) for c in chars)

    @classmethod
    def span(cls, lo: int | str, hi: int | str) -> "CharSet":
        return cls([(_ord(lo), _ord(hi))])

    @classmethod
    def from_codes(cls, codes: Iterable[int]) -> "CharSet":
        out: list[tuple[int, int]] = []
        start = prev = None
        for c in sorted(codes):
            if start is None:
                start = prev = c
            elif c == prev + 1 or c == prev:
                prev = c
            else:
                out.append((start, prev))
                start = prev = c
        if start is not None:
            out.append((start, prev))
        return cls(out)

    # set algebra ------------------------------------------------------------
    def __or__(self, other: "CharSet") -> "CharSet":
        return CharSet(self.ranges + other.ranges)

    def __and__(self, other: "CharSet") -> "CharSet":
        out = []
        a, b = self.ranges, other.ranges
        i = j = 0
        while i < len(a) and j < len(b):
            lo = max(a[i][0], b[j][0])
            hi = min(a[i][1], b[j][1])
            if lo <= hi:
                out.append((lo, hi))
            if a[i][1] < b[j][1]:
                i += 1
            else:
                j += 1
        return CharSet(out)

    def complement(self, maximum: int) -> "CharSet":
        out = []
        nxt = 0
        for lo, hi in self.ranges:
            if lo > maximum:
                break
            if lo > nxt:
                out.append((nxt, lo - 1))
            nxt = max(nxt, hi + 1)
        if nxt <= maximum:
            out.append((nxt, maximum))
        return CharSet(out)

    def __sub__(self, other: "CharSet") -> "CharSet":
        top = max(self.max(), other.max(), 0)
        return self & other.complement(top)

    # queries ----------------------------------------------------------------
    def __contains__(self, c: int | str) -> bool:
        c = _ord(c)
        i = bisect_right(self.ranges, (c, MAX_CODE_POINT + 1)) - 1
        return i >= 0 and self.ranges[i][0] <= c <= self.ranges[i][1]

    def __bool__(self) -> bool:
        return bool(self.ranges)

    def __len__(self) -> int:
        return sum(hi - lo + 1 for lo, hi in self.ranges)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, CharSet) and self.ranges == other.ranges

    def __hash__(self) -> int:
        return self._hash

    def __iter__(self) -> Iterator[int]:
        for lo, hi in self.ranges:
            yield from range(lo, hi + 1)

    def max(self) -> int:
        return self.ranges[-1][1] if self.ranges else -1

    def isdisjoint(self, other: "CharSet") -> bool:
        return not (self & other)

    def issubset(self, other: "CharSet") -> bool:
        return (self & other) == self

    def pick(self) -> int:
        """A representative character, chosen to be easy to read."""
        if not self.ranges:
            raise ValueError("empty set has no characters")
        for group in _PREFERRED:
            for c in group:
                if c in self:
                    return c
        for lo, hi in self.ranges:
            for c in range(lo, min(hi, lo + 4096) + 1):
                if _printable(c):
                    return c
        return self.ranges[0][0]

    def __repr__(self) -> str:
        parts = []
        for lo, hi in self.ranges[:8]:
            parts.append(f"{lo:#x}" if lo == hi else f"{lo:#x}-{hi:#x}")
        more = "" if len(self.ranges) <= 8 else f", ... {len(self.ranges)} ranges"
        return "CharSet(" + ", ".join(parts) + more + ")"


def partition(sets: Iterable[CharSet]) -> list[CharSet]:
    """Split the union of ``sets`` into disjoint atoms.

    Every input set is a union of atoms, and two characters fall in the same
    atom exactly when every input set treats them the same way.
    """
    unique = list(dict.fromkeys(s for s in sets if s))
    boundaries: set[int] = set()
    for s in unique:
        for lo, hi in s.ranges:
            boundaries.add(lo)
            boundaries.add(hi + 1)
    if not boundaries:
        return []
    points = sorted(boundaries)
    # For each elementary interval [points[k], points[k+1]-1], compute which
    # sets contain it; intervals with the same membership form one atom.
    membership: dict[tuple[int, ...], list[tuple[int, int]]] = {}
    pointers = [0] * len(unique)
    for k in range(len(points) - 1):
        lo, hi = points[k], points[k + 1] - 1
        key = []
        for idx, s in enumerate(unique):
            rs = s.ranges
            p = pointers[idx]
            while p < len(rs) and rs[p][1] < lo:
                p += 1
            pointers[idx] = p
            if p < len(rs) and rs[p][0] <= lo:
                key.append(idx)
        if key:
            membership.setdefault(tuple(key), []).append((lo, hi))
    return [CharSet(r) for r in membership.values()]


# helpers --------------------------------------------------------------------

def _ord(c: int | str) -> int:
    return ord(c) if isinstance(c, str) else c


def _normalize(ranges: Iterable[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    rs = sorted((lo, hi) for lo, hi in ranges if lo <= hi)
    out: list[list[int]] = []
    for lo, hi in rs:
        if out and lo <= out[-1][1] + 1:
            if hi > out[-1][1]:
                out[-1][1] = hi
        else:
            out.append([lo, hi])
    return tuple((lo, hi) for lo, hi in out)


def _printable(c: int) -> bool:
    if 0xD800 <= c <= 0xDFFF:
        return False
    return chr(c).isprintable() and not chr(c).isspace()


_PREFERRED = (
    range(ord("a"), ord("z") + 1),
    range(ord("0"), ord("9") + 1),
    range(ord("A"), ord("Z") + 1),
    [ord(c) for c in "_-.@/:,!#%&*+=?~"],
    [ord(" ")],
    range(0x21, 0x7F),
    [ord("\n"), ord("\t")],
    range(0xA1, 0x250),
)


def show_char(c: int) -> str:
    """Render one character for a human, escaping what would be invisible."""
    named = {0x0A: "\\n", 0x0D: "\\r", 0x09: "\\t", 0x0B: "\\v", 0x0C: "\\f", 0x00: "\\0"}
    if c in named:
        return named[c]
    if c == ord("\\"):
        return "\\\\"
    if c == ord(" "):
        return " "
    if _printable(c) and c < 0x2000 or (_printable(c) and 0x3000 <= c <= 0xFFEF):
        return chr(c)
    if c <= 0xFF:
        return f"\\x{c:02x}"
    if c <= 0xFFFF:
        return f"\\u{c:04x}"
    return f"\\U{c:08x}"


def show_string(codes: Iterable[int]) -> str:
    return "".join(show_char(c) for c in codes)
