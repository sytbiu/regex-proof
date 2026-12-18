"""Python ``re`` patterns, parsed and resolved with the interpreter's own engine.

The parse uses ``re``'s own parser, so the tree is exactly what the engine
runs. The set of characters each single-character piece matches (a literal, a
class, ``.``, ``\\d`` and so on, under the flags in force at that spot) is not
recomputed from Unicode tables: it is read off the engine itself, by letting a
compiled one-character pattern scan a string that holds every code point.
"""

from __future__ import annotations

import re
import sys
from functools import lru_cache

from .charset import MAX_CODE_POINT, CharSet
from .ir import (Alt, Assertion, Atomic, Backref, Chars, Conditional, Group, Look,
                 Node, Parsed, Repeat, Seq)

if sys.version_info >= (3, 11):
    from re import _compiler as _sre_compile  # type: ignore[attr-defined]
    from re import _constants as _c  # type: ignore[attr-defined]
    from re import _parser as _sre_parse  # type: ignore[attr-defined]
else:  # pragma: no cover - exercised on 3.10 only
    import sre_compile as _sre_compile
    import sre_constants as _c
    import sre_parse as _sre_parse

UNIVERSE = CharSet([(0, MAX_CODE_POINT)])
NEWLINE = CharSet.of("\n")

FLAG_LETTERS = {"a": re.ASCII, "i": re.IGNORECASE, "m": re.MULTILINE,
                "s": re.DOTALL, "x": re.VERBOSE}
_TYPE_FLAGS = re.ASCII | re.UNICODE | getattr(re, "LOCALE", 0)

_ALL_CHARS: str | None = None


def _all_chars() -> str:
    global _ALL_CHARS
    if _ALL_CHARS is None:
        _ALL_CHARS = "".join(map(chr, range(MAX_CODE_POINT + 1)))
    return _ALL_CHARS


def flags_from_letters(letters: str) -> int:
    value = 0
    for ch in letters:
        if ch not in FLAG_LETTERS:
            raise ValueError(
                f"Unknown Python flag {ch!r}. Use letters from 'aimsx' "
                "(ASCII, IGNORECASE, MULTILINE, DOTALL, VERBOSE)."
            )
        value |= FLAG_LETTERS[ch]
    return value


def letters_from_flags(value: int) -> str:
    return "".join(k for k, v in FLAG_LETTERS.items() if value & v)


def _combine(flags: int, add: int, remove: int) -> int:
    if add & _TYPE_FLAGS:
        flags &= ~_TYPE_FLAGS
    return (flags | add) & ~remove


_cache: dict[tuple[str, int], CharSet] = {}


def _set_of(item, flags: int) -> CharSet:
    """Characters that the one-character pattern ``item`` matches."""
    key = (repr(item), flags & (re.IGNORECASE | re.ASCII | re.UNICODE | re.DOTALL))
    hit = _cache.get(key)
    if hit is not None:
        return hit
    state = _sre_parse.State()
    state.flags = flags
    sub = _sre_parse.SubPattern(state, [item])
    compiled = _sre_compile.compile(sub, key[1])
    codes = [m.start() for m in compiled.finditer(_all_chars())]
    result = CharSet.from_codes(codes)
    _cache[key] = result
    return result


def word_chars(flags: int) -> CharSet:
    """What ``\\b`` counts as a word character under ``flags``."""
    item = (_c.IN, [(_c.CATEGORY, _c.CATEGORY_WORD)])
    return _set_of(item, flags & ~re.IGNORECASE)


@lru_cache(maxsize=1)
def nonboundary_fails_on_empty() -> bool:
    return re.search(r"\B", "") is None


def parse(pattern: str, flags: str = "") -> Parsed:
    if not isinstance(pattern, str):
        raise ValueError("pattern must be a string")
    value = flags_from_letters(flags)
    try:
        sub = _sre_parse.parse(pattern, value)
    except re.error as exc:
        raise ValueError(f"Python can't compile this pattern: {exc}") from None
    top = sub.state.flags
    if top & getattr(re, "LOCALE", 0):
        raise ValueError("The LOCALE flag only works with bytes patterns.")
    tree = _convert(list(sub.data), top)
    return Parsed("python", pattern, letters_from_flags(top & ~re.UNICODE), tree,
                  UNIVERSE, groups=sub.state.groups - 1)


def _convert(items, flags: int) -> Node:
    out = [_node(op, av, flags) for op, av in items]
    return out[0] if len(out) == 1 else Seq(tuple(out))


def _node(op, av, flags: int) -> Node:
    if op in (_c.LITERAL, _c.NOT_LITERAL, _c.IN, _c.ANY):
        return Chars(_set_of((op, av), flags))
    if op in (_c.MAX_REPEAT, _c.MIN_REPEAT) or op is getattr(_c, "POSSESSIVE_REPEAT", None):
        lo, hi, body = av
        kind = {_c.MAX_REPEAT: "greedy", _c.MIN_REPEAT: "lazy"}.get(op, "possessive")
        return Repeat(_convert(list(body), flags), lo, None if hi == _c.MAXREPEAT else hi, kind)
    if op is _c.SUBPATTERN:
        gid, add, remove, body = av
        return Group(_convert(list(body), _combine(flags, add, remove)), gid)
    if op is _c.BRANCH:
        return Alt(tuple(_convert(list(b), flags) for b in av[1]))
    if op is _c.AT:
        return _anchor(av, flags)
    if op is _c.GROUPREF:
        return Backref(str(av))
    if op in (_c.ASSERT, _c.ASSERT_NOT):
        direction, body = av
        return Look(_convert(list(body), flags), ahead=direction == 1, negate=op is _c.ASSERT_NOT)
    if op is getattr(_c, "ATOMIC_GROUP", None):
        return Atomic(_convert(list(av), flags))
    if op is _c.GROUPREF_EXISTS:
        gid, yes, no = av
        return Conditional(str(gid), _convert(list(yes), flags),
                           _convert(list(no), flags) if no else Seq(()))
    raise ValueError(f"unexpected pattern element {op}")  # pragma: no cover


def _anchor(av, flags: int) -> Assertion:
    multiline = bool(flags & re.MULTILINE)
    if av is _c.AT_BEGINNING:
        return Assertion("bol", newlines=NEWLINE, text="^") if multiline else Assertion("bos", text="^")
    if av is _c.AT_BEGINNING_STRING:
        return Assertion("bos", text="\\A")
    if av is _c.AT_END:
        return Assertion("eol", newlines=NEWLINE, text="$") if multiline else Assertion("eos_nl", newlines=NEWLINE, text="$")
    if av is _c.AT_END_STRING:
        return Assertion("eos", text="\\Z")
    if av is _c.AT_BOUNDARY:
        return Assertion("word", word=word_chars(flags), text="\\b")
    if av is _c.AT_NON_BOUNDARY:
        kind = "nonword_nonempty" if nonboundary_fails_on_empty() else "nonword"
        return Assertion(kind, word=word_chars(flags), text="\\B")
    raise ValueError(f"unexpected anchor {av}")  # pragma: no cover
