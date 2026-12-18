"""The MCP server: read-only tools that answer questions about regexes exactly."""

from __future__ import annotations

from typing import Any, Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, analysis, redos
from .engines import EngineTimeout
from .ir import Unsupported
from .lang import Budget
from .nfa import TooComplex

INSTRUCTIONS = """\
Exact answers about regular expressions in Python (re) and JavaScript (RegExp), instead of
guesses. Use compare_regexes before claiming that a rewritten or "simplified" regex behaves
the same; check_redos before shipping a regex that sees user input; check_portability when a
regex moves between Python and JavaScript; regex_examples and test_regex to build and run test
cases. Every concrete string these tools report has been run on the real engine. 'mode' is how
the regex is applied: fullmatch (whole string, like re.fullmatch or /^(?:...)$/), match
(anchored at the start), or search (anywhere, like re.search or RegExp.test).
"""

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
Mode = Literal["fullmatch", "match", "search"]
Flavor = Literal["python", "javascript"]

MAX_PATTERN = 2_000
MAX_STRINGS = 200
MAX_STRING = 10_000


def _check_pattern(*patterns: str) -> None:
    for p in patterns:
        if len(p) > MAX_PATTERN:
            raise ToolError(f"patterns longer than {MAX_PATTERN} characters aren't accepted")


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Unsupported as e:
        raise ToolError(str(e)) from e
    except (TooComplex, Budget, EngineTimeout) as e:
        raise ToolError(str(e)) from e
    except ValueError as e:
        raise ToolError(str(e)) from e


server = MCPServer(name="regex-proof", version=__version__, instructions=INSTRUCTIONS)


@server.tool(
    name="compare_regexes",
    title="Compare two regexes",
    annotations=READ_ONLY,
    description=(
        "Decide exactly whether two regexes accept the same strings. Answers equivalent, "
        "a_subset_of_b, b_subset_of_a, overlap or disjoint, with the shortest strings that "
        "show each difference (up to 'examples' of them, one per distinct kind of difference), "
        "confirmed on the real engine. Use it before saying a refactored "
        "regex is equivalent. Patterns with backreferences or lookarounds are refused."
    ),
)
def compare_regexes(pattern_a: str, pattern_b: str, flavor: Flavor = "python",
                    flags_a: str = "", flags_b: Optional[str] = None,
                    mode: Mode = "fullmatch", examples: int = 3) -> dict[str, Any]:
    _check_pattern(pattern_a, pattern_b)
    return _run(analysis.compare, pattern_a, pattern_b, flavor, flags_a, flags_b, mode, examples)


@server.tool(
    name="check_redos",
    title="Check for catastrophic backtracking",
    annotations=READ_ONLY,
    description=(
        "Find catastrophic backtracking (ReDoS). Analyses the regex's structure for exponential "
        "or polynomial backtracking, builds an attack string, and times it on the real engine "
        "at growing sizes (in a separate process with a time limit). Verdicts: safe, vulnerable, "
        "flagged_not_reproduced, not_exploitable, vulnerable_unconfirmed, unknown. Takes up to "
        "about 20 seconds when it has something to measure."
    ),
)
def check_redos(pattern: str, flavor: Flavor = "python", flags: str = "",
                mode: Mode = "search", measure: bool = True) -> dict[str, Any]:
    _check_pattern(pattern)
    return _run(redos.check, pattern, flavor, flags, mode, measure)


@server.tool(
    name="check_portability",
    title="Check a regex across Python and JavaScript",
    annotations=READ_ONLY,
    description=(
        "Check whether a regex means the same in Python and JavaScript: whether it compiles in "
        "the target, and if so the shortest strings that one accepts and the other rejects "
        "(for example \\d matching Arabic-Indic digits in Python but not JavaScript), confirmed "
        "on both engines. Flags carry over (i, m, s) unless to_flags is given."
    ),
)
def check_portability(pattern: str, from_flavor: Flavor = "python", to_flavor: Flavor = "javascript",
                      from_flags: str = "", to_flags: Optional[str] = None,
                      mode: Mode = "fullmatch") -> dict[str, Any]:
    _check_pattern(pattern)
    return _run(analysis.portability, pattern, from_flavor, to_flavor, from_flags, to_flags, mode)


@server.tool(
    name="regex_examples",
    title="Generate test strings",
    annotations=READ_ONLY,
    description=(
        "Generate strings the regex accepts (shortest first, then varied ones) and near misses "
        "(one edit away, rejected), all confirmed on the real engine. Good for unit tests and "
        "for seeing what a regex really allows."
    ),
)
def regex_examples(pattern: str, flavor: Flavor = "python", flags: str = "",
                   mode: Mode = "fullmatch", count: int = 8) -> dict[str, Any]:
    _check_pattern(pattern)
    return _run(analysis.examples, pattern, flavor, flags, mode, count)


@server.tool(
    name="test_regex",
    title="Run a regex on test strings",
    annotations=READ_ONLY,
    description=(
        "Run a regex on the real engine against strings that should and should not match, and "
        "report each result with the matched span. Runs in a separate process with a time limit."
    ),
)
def test_regex(pattern: str, flavor: Flavor = "python", flags: str = "", mode: Mode = "fullmatch",
               should_match: Optional[list[str]] = None,
               should_not_match: Optional[list[str]] = None) -> dict[str, Any]:
    _check_pattern(pattern)
    strings = (should_match or []) + (should_not_match or [])
    if len(strings) > MAX_STRINGS or any(len(s) > MAX_STRING for s in strings):
        raise ToolError(f"send at most {MAX_STRINGS} strings of up to {MAX_STRING} characters")
    return _run(analysis.test_strings, pattern, flavor, flags, mode, should_match, should_not_match)


def main() -> None:
    server.run()
