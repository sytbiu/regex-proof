# regex-proof

English | [简体中文](README.zh-CN.md)

An MCP server (and command-line tool) that gives **exact, checked answers about regular
expressions** in Python (`re`) and JavaScript (`RegExp`):

- **Are these two regexes the same?** Decided exactly, not by sampling. If they differ you get
  the *shortest* strings that show it.
- **Can this regex hang my server (ReDoS)?** Structural analysis finds exponential or
  polynomial backtracking, builds an attack string, and times it on the real engine.
- **Does this regex mean the same in Python and JavaScript?** The shortest strings where the
  two engines disagree, or the reason it won't compile.
- **Give me test cases.** Strings that match and near misses that don't.

Every concrete string the tools report has been run on the real engine (Python's `re` in a
separate process, Node for JavaScript) before it is returned. If the model and the engine ever
disagreed, the tool would report an internal error instead of a wrong answer.

Language models are often confidently wrong about regexes: "these are equivalent", "`\d` is
just `[0-9]`", "this pattern is safe". This server lets an assistant check instead of guess.

## Examples

**`\d+` is not `[0-9]+` in Python**

```
$ regex-proof compare '\d+' '[0-9]+'
relation: b_subset_of_a
accepted_by_a_only: "٠" (ARABIC-INDIC DIGIT ZERO), "0٠"
examples_confirmed_by: Python 3.13.18 re
```

**A classic ReDoS, measured**

```
$ regex-proof redos '^(\w+\s?)*$'
verdict: vulnerable (exponential)
attack: "a" + "aa" × n + "-"
measurements: n=6 → 0.0005 s, n=10 → 0.13 s, n=14 → still running after 2 s
```

It also finds the real-world cases it was calibrated on: Python's urllib basic-auth regex
(CVE-2020-8492, exponential; it contains a backreference, which the analysis approximates and
the measurement then confirms), the `ms` package's duration parser (CVE-2017-20162, quadratic),
`/^\s+|\s+$/` trimming (quadratic), and a widely copied JavaScript email regex (exponential).
Common safe patterns (UUID, semver, ISO dates, slugs, hex colours) come back `safe`.

**Python → JavaScript**

```
$ regex-proof port '^\d+$' --mode search
same_meaning: false
accepted_only_in_source: "٠", "0\n"    # Unicode digits; Python's $ before a final newline
examples_confirmed_by: Python 3.13.18 re, Node v22.23.5 RegExp
```

(Outputs above are shortened from the JSON the tools return.)

## Tools

| Tool | What it does |
|---|---|
| `compare_regexes` | Equivalent / subset / overlap / disjoint, with the shortest witnesses. |
| `check_redos` | Exponential or polynomial backtracking, an attack string, and measured timings. |
| `check_portability` | Whether a regex compiles and means the same in the other flavor. |
| `regex_examples` | Matching strings (shortest, then varied) and near misses. |
| `test_regex` | Runs should-match / should-not-match lists on the real engine, with a time limit. |

All tools are read-only. `mode` says how the regex is applied: `fullmatch` (the whole string),
`match` (anchored at the start) or `search` (anywhere, like `re.search` or `RegExp.test`).

## Install

Requires Python 3.10+. JavaScript features need Node on the PATH (tested with Node 22), or
`REGEX_PROOF_NODE` set to its path; without Node the Python features still work.

```bash
uvx --from git+https://github.com/sytbiu/regex-proof regex-proof          # MCP server on stdio
uvx --from git+https://github.com/sytbiu/regex-proof regex-proof compare 'a+' 'a{1,3}'
```

Claude Desktop / Claude Code (`mcpServers` entry):

```json
{
  "regex-proof": {
    "command": "uvx",
    "args": ["--from", "git+https://github.com/sytbiu/regex-proof", "regex-proof"]
  }
}
```

A companion skill in [`skill/regex-proof`](skill/regex-proof/SKILL.md) tells an assistant when
to reach for these tools.

## How it works

1. **Parsing with the engine's own rules.** Python patterns are parsed by `re`'s own parser,
   and every character class is computed by asking the compiled engine which of the 1,114,112
   code points it matches, so Unicode and case-folding details come from `re` itself. JavaScript
   has its own parser written to the ECMAScript spec, including the Annex B legacy syntax that
   browsers and Node accept without the `u` flag, code units versus code points, and case
   folding tables taken from Node.
2. **Automata.** The pattern becomes an NFA, then a lazily built DFA over a partition of the
   alphabet into character classes. Anchors and word boundaries are handled by remembering what
   kind of character came last and looking at the next one; Python's `$` (which also matches
   before a final newline) carries a small obligation along each path.
3. **Equivalence** is a breadth-first search of the product of two DFAs, which yields the
   shortest strings in each difference.
4. **ReDoS.** The NFA is collapsed into one without empty steps, keeping the number of distinct
   routes the engine can take (an empty loop iteration is not counted, as the engines refuse
   those). Exponential backtracking is a cycle that two different routes leave and re-enter on
   the same text (found on the product of the automaton with itself); polynomial backtracking is
   a chain of loops that can share the same text (found on a triple product). The attack string
   is a prefix, the shared text repeated, and a suffix chosen with the exact automaton so the
   match is forced to fail. It is then timed on the engine at growing sizes in a subprocess
   with a time limit.

## How it's tested

- Differential tests against the real engines: fixed suites plus random patterns built from
  awkward pieces (Annex B escapes, `\c`, surrogate pairs, the Kelvin sign and long s under case
  folding, `$` and `\B` edge cases). During development more than 20,000 random patterns were
  checked; the suite runs a seeded subset every time (`REGEX_PROOF_FUZZ=5000` runs more).
- JavaScript syntax: the parser accepts and rejects exactly what Node does on those patterns.
- ReDoS: known vulnerable patterns must be confirmed by measurement, known safe ones must not be
  flagged.
- CI runs on Python 3.10–3.13 with Node 22.

## Limits

- **Exact questions need a regular language.** Backreferences, lookarounds, atomic groups,
  possessive quantifiers and conditionals are refused by `compare_regexes`,
  `check_portability` and `regex_examples`, with an explanation. `check_redos` approximates
  them and says so in `approximated`; its measurement on the real engine is what decides the
  verdict.
- **JavaScript:** the `v` flag, `\p{...}` and inline modifiers `(?i:...)` aren't supported yet.
  Duplicate group names are rejected as Node 22 does (newer engines allow them in different
  alternatives). V8 tries a pattern that is only `\B` between the two halves of an emoji in `u`
  mode, against the spec; the model follows the spec there.
- **Python:** the `LOCALE` flag is refused. Results describe the Python version the server runs
  on (for example, `\B` stopped matching the empty string in 3.13; the model asks `re` directly).
- **ReDoS** verdicts come from one machine and one engine version. `flagged_not_reproduced`
  means the structure is dangerous but this engine optimised the attack away; another engine
  may not. Very large patterns can hit analysis budgets, which the result reports.
- Other flavors (PCRE, Java, Go, Rust) are not modelled. Go and Rust's engines don't backtrack,
  so ReDoS doesn't apply to them.

## License

MIT. Written with the help of an AI coding assistant; every claim in the test suite is checked
against the real engines.
