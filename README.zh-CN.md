# regex-proof

[English](README.md) | 简体中文

一个 MCP 服务器（也是命令行工具），对 Python（`re`）和 JavaScript（`RegExp`）的正则表达式给出**精确、
经过实测验证的回答**：

- **这两个正则是不是一样的？** 精确判定，不靠抽样。如果不一样，会给出能说明差别的*最短*字符串。
- **这个正则会不会把服务器卡死（ReDoS）？** 通过结构分析找出指数级或多项式级的回溯，构造攻击字符串，
  并在真实引擎上计时。
- **这个正则在 Python 和 JavaScript 里意思一样吗？** 给出两个引擎结果不同的最短字符串，或者说明它为什么
  编译不过。
- **给我一些测试用例。** 能匹配的字符串，以及差一点就能匹配、但实际不匹配的字符串。

工具报告的每个具体字符串，在返回之前都已经在真实引擎上跑过（Python 的 `re` 在单独进程里运行，JavaScript
用 Node）。如果模型的推算和真实引擎不一致，工具会报内部错误，而不是给出错误答案。

语言模型谈到正则时经常错得很自信：“这两个是等价的”“`\d` 就是 `[0-9]`”“这个写法是安全的”。这个服务器让
AI 助手可以去核实，而不是去猜。

## 例子

**在 Python 里，`\d+` 和 `[0-9]+` 并不一样**

```
$ regex-proof compare '\d+' '[0-9]+'
relation: b_subset_of_a
accepted_by_a_only: "٠" (ARABIC-INDIC DIGIT ZERO), "0٠"
examples_confirmed_by: Python 3.13.18 re
```

**一个经典的 ReDoS，实测为证**

```
$ regex-proof redos '^(\w+\s?)*$'
verdict: vulnerable (exponential)
attack: "a" + "aa" × n + "-"
measurements: n=6 → 0.0005 s, n=10 → 0.13 s, n=14 → still running after 2 s
```

它也能找出用来校准它的那些真实案例：Python urllib 的 basic-auth 正则（CVE-2020-8492，指数级；其中有反向引用，
分析部分做了近似，再由实测确认）、`ms` 包的时长解析正则（CVE-2017-20162，二次方级）、`/^\s+|\s+$/` 去首尾空白
（二次方级），以及一个被广泛复制的 JavaScript 邮箱正则（指数级）。常见的安全写法（UUID、semver、ISO 日期、
slug、十六进制颜色）都会判为 `safe`。

**从 Python 移植到 JavaScript**

```
$ regex-proof port '^\d+$' --mode search
same_meaning: false
accepted_only_in_source: "٠", "0\n"    # Unicode 数字；Python 的 $ 也能匹配结尾换行符之前的位置
examples_confirmed_by: Python 3.13.18 re, Node v22.23.5 RegExp
```

（以上输出是从工具返回的 JSON 中节选的。工具本身的输出是英文。）

## 工具

| 工具 | 作用 |
|---|---|
| `compare_regexes` | 判断等价 / 子集 / 有交集 / 不相交，并给出最短的例证。 |
| `check_redos` | 指数级或多项式级回溯、攻击字符串和实测耗时。 |
| `check_portability` | 正则在另一种语言里能否编译、意思是否相同。 |
| `regex_examples` | 能匹配的字符串（先最短，再多样）和差一点匹配上的字符串。 |
| `test_regex` | 在真实引擎上运行“应匹配 / 不应匹配”的列表，带时间限制。 |

所有工具都只读。`mode` 表示正则的使用方式：`fullmatch`（匹配整个字符串）、`match`（从开头锚定）或 `search`
（任意位置，类似 `re.search` 或 `RegExp.test`）。

## 安装

需要 Python 3.10 以上。JavaScript 相关功能需要 PATH 里有 Node（在 Node 22 上测试过），或者把
`REGEX_PROOF_NODE` 设为 Node 的路径；没有 Node 时，Python 相关功能照常可用。

```bash
uvx --from git+https://github.com/sytbiu/regex-proof regex-proof          # 在 stdio 上运行 MCP 服务器
uvx --from git+https://github.com/sytbiu/regex-proof regex-proof compare 'a+' 'a{1,3}'
```

Claude Desktop / Claude Code（`mcpServers` 配置项）：

```json
{
  "regex-proof": {
    "command": "uvx",
    "args": ["--from", "git+https://github.com/sytbiu/regex-proof", "regex-proof"]
  }
}
```

[`skill/regex-proof`](skill/regex-proof/SKILL.md) 里的配套 skill 会告诉 AI 助手什么时候该用这些工具。

## 原理

1. **按引擎自己的规则解析。** Python 正则用 `re` 自带的解析器解析，每个字符类都通过询问编译后的引擎“这
   1,114,112 个码位里你匹配哪些”来计算，所以 Unicode 和大小写折叠的细节都直接来自 `re`。JavaScript 有一个按
   ECMAScript 规范写的解析器，包括浏览器和 Node 在不带 `u` 标志时接受的 Annex B 旧语法、码元与码位的区别，以及
   从 Node 取得的大小写折叠表。
2. **自动机。** 正则先变成 NFA，再变成一个按需构造的 DFA，字母表按字符类划分。锚点和单词边界的处理方式是记住
   上一个字符是哪一类，再看下一个字符；Python 的 `$`（也能匹配结尾换行符之前的位置）会沿每条路径带上一个小的
   待满足条件。
3. **等价判断**是在两个 DFA 的乘积上做广度优先搜索，因此能得到每个差集里最短的字符串。
4. **ReDoS。** 把 NFA 化简成没有空转移的形式，同时保留引擎可以走的不同路线数（空的循环迭代不计入，因为引擎
   会拒绝这种迭代）。指数级回溯是指存在一个环，两条不同的路线在同一段文本上离开又回到它（在自动机与自身的乘积
   上寻找）；多项式级回溯是一串可以共享同一段文本的循环（在三重乘积上寻找）。攻击字符串由前缀、重复的共享文本
   和后缀组成，后缀用精确的自动机选出，保证匹配一定失败。然后在子进程里以逐渐增大的长度、带时间限制地在真实引擎
   上计时。

## 测试情况

- 与真实引擎做差分测试：固定的测试集，加上用刁钻片段（Annex B 转义、`\c`、代理对、大小写折叠下的开尔文符号和
  长 s、`$` 和 `\B` 的边界情况）随机拼出的正则。开发期间检查过两万多个随机正则；测试套件每次运行一个带固定种子的
  子集（设 `REGEX_PROOF_FUZZ=5000` 可以跑更多）。
- JavaScript 语法：在这些正则上，解析器接受和拒绝的范围与 Node 完全一致。
- ReDoS：已知有漏洞的正则必须被实测确认，已知安全的正则不能被误报。
- CI 在 Python 3.10–3.13 和 Node 22 上运行。

## 局限

- **精确问题要求正则是正则语言。** 反向引用、前后查找、原子组、占有量词和条件分支会被 `compare_regexes`、
  `check_portability` 和 `regex_examples` 拒绝，并说明原因。`check_redos` 会对它们做近似，并在 `approximated`
  里注明；结论以在真实引擎上的实测为准。
- **JavaScript：** 暂不支持 `v` 标志、`\p{...}` 和行内修饰符 `(?i:...)`。重复的组名按 Node 22 的方式拒绝（更新的
  引擎允许它们出现在不同的分支里）。在 `u` 模式下，V8 会在 emoji 的两个半边之间尝试只有 `\B` 的匹配，这不符合
  规范；模型在这里按规范处理。
- **Python：** 拒绝 `LOCALE` 标志。结果描述的是服务器所用的 Python 版本（例如 3.13 起 `\B` 不再匹配空字符串；
  模型直接询问 `re`）。
- **ReDoS** 的结论来自一台机器和一个引擎版本。`flagged_not_reproduced` 表示结构上有风险，但这个引擎把攻击优化掉
  了；别的引擎未必如此。非常大的正则可能触及分析预算，结果里会说明。
- 不模拟其他风格（PCRE、Java、Go、Rust）。Go 和 Rust 的引擎不回溯，所以 ReDoS 对它们不适用。

## 许可证

MIT。本项目在 AI 编程助手的帮助下编写；测试套件中的每个结论都在真实引擎上核对过。
