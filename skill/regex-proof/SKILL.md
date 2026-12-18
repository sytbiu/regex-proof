---
name: regex-proof
description: Use when writing, reviewing, refactoring, porting or securing a regular expression in Python or JavaScript. Check equivalence, ReDoS and Python/JavaScript differences with the regex-proof MCP tools instead of reasoning about them by eye.
---

# Working with regexes: check, don't guess

Regexes are easy to get subtly wrong, and confident claims about them ("equivalent",
"safe", "same in JS") are often false. When the regex-proof tools are available, use them for
these claims and report what they found.

## When to call which tool

- **Refactoring or simplifying a regex**: call `compare_regexes` on the old and new pattern
  with the mode the code really uses. Only say "equivalent" if it returns `equivalent`.
  Otherwise show the witness strings and ask whether the difference matters.
- **A regex that sees user input** (web handlers, parsers, validators, log processing): call
  `check_redos` with the mode the code uses (`re.search` / `RegExp.test` is `search`).
  - `vulnerable`: say so, show the attack shape and the measured time, and propose a fix
    (remove the overlap between adjacent or nested quantifiers, anchor it, bound the
    repetition, or limit input length). Re-run `check_redos` on the fix and `compare_regexes`
    to show what the fix changes.
  - `flagged_not_reproduced`: dangerous structure, but this engine optimised it away. Mention
    it; other engines or versions may not be so lucky.
  - `safe` / `not_exploitable`: fine as written.
- **Moving a regex between Python and JavaScript**: call `check_portability`. Common traps:
  `\d` and `\w` are Unicode-aware in Python 3 but ASCII in JS; Python's `$` also matches before
  a final newline; `(?P<name>...)` is Python-only; JS without `u` sees emoji as two units.
- **Writing tests for a regex**: call `regex_examples` for positives and near misses, then
  `test_regex` with the cases the user cares about.

## Choosing the mode

| Code | mode |
|---|---|
| `re.fullmatch`, `/^(?:...)$/` checks, form validation of a whole field | `fullmatch` |
| `re.match` | `match` |
| `re.search`, `re.findall`, `RegExp.test`, `String.match` | `search` |

## Reporting

- Quote witness strings exactly (use the `shown` form for invisible characters).
- Say which engine confirmed the result (`examples_confirmed_by` / `engine`).
- If a tool refuses a pattern (backreferences, lookarounds), say so and fall back to
  `test_regex` with concrete cases rather than claiming equivalence.
