"""JavaScript (ECMAScript 2025) regular expressions.

Follows the grammar in ECMA-262 section 22.2, including the Annex B rules that
browsers and Node apply to patterns without the ``u`` flag. Without ``u`` the
input is a sequence of UTF-16 code units; with ``u`` it is a sequence of code
points. Case-insensitive matching uses tables taken from a real engine
(``data/js_case.json``), because it depends on the engine's Unicode version.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from .charset import MAX_CODE_POINT, MAX_CODE_UNIT, CharSet
from .ir import (Alt, Assertion, Backref, Chars, Group, Look, Node, Parsed, Repeat,
                 Seq, Unsupported)

LINE_TERMINATORS = CharSet.of("\n", "\r", 0x2028, 0x2029)
WHITESPACE = CharSet.from_codes(
    [0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0xA0, 0x1680, *range(0x2000, 0x200B),
     0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF]
)
DIGITS = CharSet.span("0", "9")
BASIC_WORD = CharSet([(ord("0"), ord("9")), (ord("A"), ord("Z")), (ord("_"), ord("_")),
                      (ord("a"), ord("z"))])
SYNTAX_CHARS = set("^$\\.*+?()[]{}|")
CONTROL_ESCAPES = {"f": 0x0C, "n": 0x0A, "r": 0x0D, "t": 0x09, "v": 0x0B}
KNOWN_FLAGS = set("dgimsuvy")


class JSSyntaxError(ValueError):
    pass


@lru_cache(maxsize=1)
def _case_tables() -> tuple[dict[int, int], dict[int, int], str]:
    raw = resources.files("regex_proof").joinpath("data/js_case.json").read_text("utf-8")
    data = json.loads(raw)
    non_u = {int(k): v for k, v in data["non_u"].items()}
    u_rep: dict[int, int] = {}
    for cls in data["u"]:
        rep = min(cls)
        for c in cls:
            u_rep[c] = rep
    return non_u, u_rep, f"{data['engine']}, Unicode {data['unicode']}"


def case_table_source() -> str:
    return _case_tables()[2]


@lru_cache(maxsize=2)
def _case_classes(unicode_mode: bool) -> tuple[tuple[int, ...], ...]:
    non_u, u_rep, _ = _case_tables()
    groups: dict[int, list[int]] = {}
    if unicode_mode:
        for c, rep in u_rep.items():
            groups.setdefault(rep, []).append(c)
    else:
        # Two code units match each other exactly when their canonical values
        # are equal; a unit missing from the table is its own canonical value.
        for c in set(non_u) | set(non_u.values()):
            groups.setdefault(non_u.get(c, c), []).append(c)
    return tuple(tuple(sorted(set(g))) for g in groups.values() if len(set(g)) > 1)


def case_closure(chars: CharSet, unicode_mode: bool) -> CharSet:
    """Every character that matches some member of ``chars`` ignoring case."""
    extra = []
    for cls in _case_classes(unicode_mode):
        if any(c in chars for c in cls):
            extra.extend(cls)
    return chars | CharSet.from_codes(extra) if extra else chars


class _Parser:
    def __init__(self, pattern: str, flags: str):
        bad = set(flags) - KNOWN_FLAGS
        if bad:
            raise ValueError(f"Unknown JavaScript flag(s): {''.join(sorted(bad))}. Use letters from 'dgimsuy'.")
        if len(set(flags)) != len(flags):
            raise ValueError("A JavaScript flag appears twice.")
        if "v" in flags:
            raise Unsupported("v flag", "The v flag (set notation) isn't supported yet; use u instead where you can.")
        self.src = pattern
        self.flags = flags
        self.u = "u" in flags
        self.i = "i" in flags
        self.m = "m" in flags
        self.s = "s" in flags
        self.maximum = MAX_CODE_POINT if self.u else MAX_CODE_UNIT
        self.universe = CharSet([(0, self.maximum)])
        self.units = self._code_units(pattern)
        self.pos = 0
        self.group_count, self.group_names = self._count_groups()
        self.named = bool(self.group_names) or self.u
        self.next_group = 1
        self.seen_names: set[str] = set()

    # input handling ---------------------------------------------------------
    def _code_units(self, text: str) -> list[int]:
        if self.u:
            return [ord(c) for c in text]
        out = []
        for c in text:
            cp = ord(c)
            if cp > 0xFFFF:
                cp -= 0x10000
                out.extend((0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)))
            else:
                out.append(cp)
        return out

    def error(self, message: str) -> JSSyntaxError:
        return JSSyntaxError(f"Invalid JavaScript regular expression: {message} (at position {self.pos})")

    def peek(self, k: int = 0) -> str | None:
        p = self.pos + k
        return chr(self.units[p]) if p < len(self.units) else None

    def eat(self, s: str) -> bool:
        if all(self.peek(k) == ch for k, ch in enumerate(s)):
            self.pos += len(s)
            return True
        return False

    def next(self) -> int:
        if self.pos >= len(self.units):
            raise self.error("unexpected end of pattern")
        c = self.units[self.pos]
        self.pos += 1
        return c

    def _count_groups(self) -> tuple[int, list[str]]:
        count, names, i, in_class = 0, [], 0, False
        text = "".join(chr(c) for c in self.units)
        while i < len(text):
            ch = text[i]
            if ch == "\\":
                i += 2
                continue
            if in_class:
                if ch == "]":
                    in_class = False
            elif ch == "[":
                in_class = True
            elif ch == "(":
                if text.startswith("(?<", i) and not text.startswith(("(?<=", "(?<!"), i):
                    end = text.find(">", i)
                    if end > 0:
                        names.append(text[i + 3:end])
                    count += 1
                elif not text.startswith("(?", i):
                    count += 1
            i += 1
        return count, names

    # grammar ----------------------------------------------------------------
    def parse(self) -> Node:
        node = self.disjunction()
        if self.pos != len(self.units):
            raise self.error("unmatched ')'" if self.peek() == ")" else f"unexpected {self.peek()!r}")
        return node

    def disjunction(self) -> Node:
        alts = [self.alternative()]
        while self.eat("|"):
            alts.append(self.alternative())
        return alts[0] if len(alts) == 1 else Alt(tuple(alts))

    def alternative(self) -> Node:
        items: list[Node] = []
        while self.peek() is not None and self.peek() not in "|)":
            items.append(self.term())
        return items[0] if len(items) == 1 else Seq(tuple(items))

    def term(self) -> Node:
        start = self.pos
        if self.eat("^"):
            return self._bol()
        if self.eat("$"):
            return self._eol()
        if self.eat("\\b"):
            return Assertion("word", word=self._word(), text="\\b")
        if self.eat("\\B"):
            return Assertion("nonword", word=self._word(), text="\\B")
        for prefix, ahead, negate in (("(?=", True, False), ("(?!", True, True),
                                      ("(?<=", False, False), ("(?<!", False, True)):
            if self.eat(prefix):
                body = self.disjunction()
                if not self.eat(")"):
                    raise self.error("missing ')'")
                look = Look(body, ahead, negate)
                if ahead and not self.u:
                    # Annex B: a lookahead may carry a quantifier without u.
                    return self.maybe_quantifier(look, start)
                return look
        atom = self.atom()
        return self.maybe_quantifier(atom, start)

    def maybe_quantifier(self, atom: Node, start: int) -> Node:
        c = self.peek()
        if c in ("*", "+", "?"):
            self.pos += 1
            lo, hi = {"*": (0, None), "+": (1, None), "?": (0, 1)}[c]
        elif c == "{":
            bounds = self._braces()
            if bounds is None:
                if self.u:
                    raise self.error("incomplete quantifier")
                return atom
            lo, hi = bounds
        else:
            return atom
        if isinstance(atom, Assertion):
            raise self.error("nothing to repeat")
        lazy = self.eat("?")
        if hi is not None and hi < lo:
            raise self.error("numbers out of order in {} quantifier")
        return Repeat(atom, lo, hi, "lazy" if lazy else "greedy")

    def _braces(self) -> tuple[int, int | None] | None:
        save = self.pos
        self.pos += 1
        lo = self._digits()
        if lo is None:
            self.pos = save
            return None
        hi: int | None = lo
        if self.eat(","):
            hi = self._digits()
        if not self.eat("}"):
            self.pos = save
            return None
        return lo, hi

    def _digits(self) -> int | None:
        start = self.pos
        while self.peek() is not None and self.peek().isdigit() and self.peek() in "0123456789":
            self.pos += 1
        if self.pos == start:
            return None
        return int("".join(chr(c) for c in self.units[start:self.pos]))

    def atom(self) -> Node:
        c = self.peek()
        if c is None:
            raise self.error("unexpected end of pattern")
        if c == ".":
            self.pos += 1
            if self.s:
                return Chars(self.universe)
            return Chars(self.universe - LINE_TERMINATORS)
        if c == "(":
            return self.group()
        if c == "[":
            return Chars(self.char_class())
        if c == "\\":
            self.pos += 1
            return self.atom_escape()
        if c in "*+?":
            raise self.error("nothing to repeat")
        if c == "{":
            if self.u or self._braces() is not None:
                raise self.error("nothing to repeat" if not self.u else "lone '{'")
            self.pos += 1
            return self.literal(ord("{"))
        if c in ")]}" and self.u:
            raise self.error(f"lone {c!r}")
        if c == ")":
            raise self.error("unmatched ')'")
        return self.literal(self.next())

    def group(self) -> Node:
        self.pos += 1
        if self.eat("?:"):
            body = self.disjunction()
            if not self.eat(")"):
                raise self.error("missing ')'")
            return Group(body)
        if self.eat("?<"):
            name = self._group_name()
            # Node 22 (the engine results are checked against) rejects every
            # repeated name, even in different alternatives (ES2025 allows those).
            if name in self.seen_names:
                raise self.error("duplicate capture group name")
            self.seen_names.add(name)
            index = self.next_group
            self.next_group += 1
            body = self.disjunction()
            if not self.eat(")"):
                raise self.error("missing ')'")
            return Group(body, index, name)
        if self.peek() == "?":
            if self._modifiers():
                raise Unsupported("inline modifiers", "Inline flag groups like (?i:...) aren't supported yet.")
            raise self.error("invalid group")
        index = self.next_group
        self.next_group += 1
        body = self.disjunction()
        if not self.eat(")"):
            raise self.error("missing ')'")
        return Group(body, index)

    def _modifiers(self) -> bool:
        k = 1
        while self.peek(k) is not None and self.peek(k) in "ims-":
            k += 1
        return k > 1 and self.peek(k) == ":"

    def _group_name(self) -> str:
        start = self.pos
        while self.peek() is not None and self.peek() != ">":
            self.pos += 1
        name = "".join(chr(c) for c in self.units[start:self.pos])
        if not self.eat(">") or not name or not (name[0].isalpha() or name[0] in "$_"):
            raise self.error("invalid capture group name")
        if not all(ch.isalnum() or ch in "$_\u200c\u200d" for ch in name):
            raise self.error("invalid capture group name")
        return name

    def atom_escape(self) -> Node:
        c = self.peek()
        if c is None:
            raise self.error("\\ at end of pattern")
        if c.isdigit() and c != "0" and c in "123456789":
            save = self.pos
            n = self._digits()
            assert n is not None
            if n <= self.group_count:
                return Backref(str(n))
            if self.u:
                raise self.error("invalid escape")
            self.pos = save  # Annex B: legacy octal or identity escape
            if c in "89":
                self.pos += 1
                return self.literal(ord(c))
            return self.literal(self._legacy_octal())
        if c == "k" and self.named:
            self.pos += 1
            if not self.eat("<"):
                raise self.error("invalid named reference")
            name = self._group_name()
            if name not in self.group_names:
                raise self.error("invalid named capture referenced")
            return Backref(name)
        cls = self.class_escape()
        if cls is not None:
            return Chars(self.fold(cls))
        return self.literal(self.character_escape(in_class=False))

    def class_escape(self) -> CharSet | None:
        c = self.peek()
        sets = {"d": DIGITS, "s": WHITESPACE, "w": self._word()}
        if c in ("d", "s", "w"):
            self.pos += 1
            return sets[c]
        if c in ("D", "S", "W"):
            self.pos += 1
            return self.universe - sets[c.lower()]
        if c in ("p", "P") and self.u:
            raise Unsupported("unicode property escape",
                              "Unicode property escapes (\\p{...}) aren't supported yet.")
        return None

    def character_escape(self, in_class: bool) -> int:
        c = chr(self.next())
        if c in CONTROL_ESCAPES:
            return CONTROL_ESCAPES[c]
        if c == "c":
            letter = self.peek()
            if letter is not None and ("a" <= letter <= "z" or "A" <= letter <= "Z"):
                self.pos += 1
                return ord(letter) % 32
            if in_class and not self.u and letter is not None and (letter.isdigit() or letter == "_") and ord(letter) < 128:
                self.pos += 1
                return ord(letter) % 32
            if self.u:
                raise self.error("invalid unicode escape")
            self.pos -= 1
            return ord("\\")
        if c == "0" and not (self.peek() is not None and self.peek() in "0123456789"):
            return 0
        if c in "01234567" and not self.u:
            self.pos -= 1
            return self._legacy_octal()
        if c == "x":
            h = self._hex(2)
            if h is not None:
                return h
            if self.u:
                raise self.error("invalid escape")
            return ord("x")
        if c == "u":
            return self._unicode_escape()
        if c == "b" and in_class:
            return 0x08
        if c == "-" and in_class and self.u:
            return ord("-")
        if self.u:
            if c in SYNTAX_CHARS or c == "/":
                return ord(c)
            raise self.error("invalid escape")
        if c == "k" and self.named:
            raise self.error("invalid named reference")
        return ord(c)

    def _legacy_octal(self) -> int:
        first = int(chr(self.next()))
        value = first
        if self.peek() is not None and self.peek() in "01234567":
            value = value * 8 + int(chr(self.next()))
            if first <= 3 and self.peek() is not None and self.peek() in "01234567":
                value = value * 8 + int(chr(self.next()))
        return value

    def _hex(self, n: int) -> int | None:
        text = "".join(chr(c) for c in self.units[self.pos:self.pos + n])
        if len(text) == n and all(ch in "0123456789abcdefABCDEF" for ch in text):
            self.pos += n
            return int(text, 16)
        return None

    def _unicode_escape(self) -> int:
        if self.u and self.peek() == "{":
            end = self.pos + 1
            while end < len(self.units) and chr(self.units[end]) in "0123456789abcdefABCDEF":
                end += 1
            if end == self.pos + 1 or end >= len(self.units) or chr(self.units[end]) != "}":
                raise self.error("invalid unicode escape")
            value = int("".join(chr(c) for c in self.units[self.pos + 1:end]), 16)
            if value > MAX_CODE_POINT:
                raise self.error("unicode escape out of range")
            self.pos = end + 1
            return value
        lead = self._hex(4)
        if lead is None:
            if self.u:
                raise self.error("invalid unicode escape")
            return ord("u")
        if self.u and 0xD800 <= lead <= 0xDBFF and self.peek() == "\\" and self.peek(1) == "u":
            save = self.pos
            self.pos += 2
            trail = self._hex(4)
            if trail is not None and 0xDC00 <= trail <= 0xDFFF:
                return 0x10000 + ((lead - 0xD800) << 10) + (trail - 0xDC00)
            self.pos = save
        return lead

    def char_class(self) -> CharSet:
        self.pos += 1
        negate = self.eat("^")
        result = CharSet()
        while True:
            if self.peek() is None:
                raise self.error("missing ']'")
            if self.eat("]"):
                break
            left = self._class_atom()
            if self.peek() == "-" and self.peek(1) not in (None, "]"):
                self.pos += 1
                right = self._class_atom()
                if isinstance(left, int) and isinstance(right, int):
                    if left > right:
                        raise self.error("range out of order in character class")
                    result |= CharSet([(left, right)])
                    continue
                if self.u:
                    raise self.error("invalid character class range")
                for part in (left, ord("-"), right):  # Annex B
                    result |= part if isinstance(part, CharSet) else CharSet.of(part)
                continue
            result |= left if isinstance(left, CharSet) else CharSet.of(left)
        result = self.fold(result)
        return self.universe - result if negate else result

    def _class_atom(self) -> int | CharSet:
        if self.peek() == "\\":
            self.pos += 1
            cls = self.class_escape()
            if cls is not None:
                return cls
            c = self.peek()
            if c is not None and c in "123456789" and not self.u:
                return self._legacy_octal() if c in "1234567" else self.next()
            return self.character_escape(in_class=True)
        return self._code_point()

    def literal(self, code: int) -> Node:
        if code == -1:
            code = self._code_point()
        return Chars(self.fold(CharSet.of(code)))

    def _code_point(self) -> int:
        c = self.next()
        if self.u and 0xD800 <= c <= 0xDBFF and self.pos < len(self.units) and 0xDC00 <= self.units[self.pos] <= 0xDFFF:
            # cannot happen: in u mode units are already code points
            pass  # pragma: no cover
        return c

    def fold(self, chars: CharSet) -> CharSet:
        return case_closure(chars, self.u) if self.i else chars

    def _word(self) -> CharSet:
        if self.i and self.u:
            return BASIC_WORD | CharSet.of(0x017F, 0x212A)
        return BASIC_WORD

    def _bol(self) -> Assertion:
        if self.m:
            return Assertion("bol", newlines=LINE_TERMINATORS, text="^")
        return Assertion("bos", text="^")

    def _eol(self) -> Assertion:
        if self.m:
            return Assertion("eol", newlines=LINE_TERMINATORS, text="$")
        return Assertion("eos", text="$")


def parse(pattern: str, flags: str = "") -> Parsed:
    if not isinstance(pattern, str):
        raise ValueError("pattern must be a string")
    parser = _Parser(pattern, flags)
    tree = parser.parse()
    return Parsed("javascript", pattern, "".join(sorted(set(flags))), tree,
                  parser.universe, groups=parser.group_count)
