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

---

## 中文说明

正则很容易错在细节上，而“等价”“安全”“在 JS 里也一样”这类自信的说法常常是错的。有 regex-proof 工具时，
这些判断都交给工具，并如实报告结果。

- **重构或简化正则：** 用代码实际使用的 mode 对新旧两个正则调用 `compare_regexes`，只有返回 `equivalent`
  才说“等价”；否则给出例证字符串，并问用户这个差别是否要紧。
- **会处理用户输入的正则**（Web 接口、解析器、校验、日志处理）：调用 `check_redos`。`vulnerable` 时说明攻击
  形态和实测耗时，并给出修法（去掉相邻或嵌套量词之间的重叠、加锚点、限制重复次数或限制输入长度），再对修法
  跑一遍 `check_redos` 和 `compare_regexes`。`flagged_not_reproduced` 表示结构有风险但这个引擎优化掉了，要提一句。
- **在 Python 和 JavaScript 之间移植：** 调用 `check_portability`。常见坑：Python 3 的 `\d`、`\w` 支持 Unicode，
  JS 里只是 ASCII；Python 的 `$` 也能匹配结尾换行符之前；`(?P<name>...)` 只有 Python 有；JS 不带 `u` 时把 emoji
  当成两个码元。
- **给正则写测试：** 用 `regex_examples` 拿到能匹配的例子和差一点匹配上的例子，再用 `test_regex` 跑用户关心的用例。

汇报时原样引用例证字符串，说明是哪个引擎确认的；工具拒绝某个正则（反向引用、前后查找）时要说明，并改用
`test_regex` 跑具体用例，而不是声称等价。
