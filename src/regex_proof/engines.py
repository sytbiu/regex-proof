"""Running patterns on the real engines: Python's ``re`` and Node's RegExp.

Everything the analysis claims about a concrete string is checked here
against the engine itself before it is reported. Strings travel to Node as
arrays of code units (or code points with ``u``) so nothing is lost on the way.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from functools import lru_cache
from typing import Optional, Sequence

from . import flavor_python

MODES = ("fullmatch", "match", "search")

_NODE_SCRIPT = r"""
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = [];
for (const job of input.jobs) {
  let re;
  const flags = job.flags.replace(/[gy]/g, '');
  try {
    if (job.mode === 'fullmatch') re = new RegExp('(?:' + job.pattern + ')(?![\\s\\S])', flags + 'y');
    else if (job.mode === 'match') re = new RegExp(job.pattern, flags + 'y');
    else re = new RegExp(job.pattern, flags);
  } catch (e) { out.push({error: String(e.message)}); continue; }
  const res = [];
  for (const codes of job.strings) {
    const s = flags.includes('u') ? String.fromCodePoint(...codes) : String.fromCharCode(...codes);
    re.lastIndex = 0;
    const t0 = process.hrtime.bigint();
    const m = re.exec(s);
    const t1 = process.hrtime.bigint();
    res.push({match: m !== null, span: m ? [m.index, m.index + m[0].length] : null,
              seconds: Number(t1 - t0) / 1e9});
  }
  out.push({results: res});
}
process.stdout.write(JSON.stringify(out));
"""


@lru_cache(maxsize=1)
def node_path() -> Optional[str]:
    return os.environ.get("REGEX_PROOF_NODE") or shutil.which("node")


@lru_cache(maxsize=1)
def node_version() -> Optional[str]:
    node = node_path()
    if not node:
        return None
    try:
        return subprocess.run([node, "--version"], capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def python_version() -> str:
    return "Python " + ".".join(map(str, sys.version_info[:3]))


def engine_name(flavor: str) -> str:
    if flavor == "python":
        return python_version() + " re"
    v = node_version()
    return f"Node {v} RegExp" if v else "Node (not installed)"


_PY_SCRIPT = r"""
import json, re, sys, time
job = json.loads(sys.stdin.read())
try:
    rx = re.compile(job["pattern"], job["flags"])
except re.error as e:
    print(json.dumps({"error": str(e)})); sys.exit(0)
fn = {"fullmatch": rx.fullmatch, "match": rx.match, "search": rx.search}[job["mode"]]
out = []
for s in job["strings"]:
    t0 = time.perf_counter(); m = fn(s); t1 = time.perf_counter()
    out.append({"match": m is not None, "span": list(m.span()) if m else None, "seconds": t1 - t0})
print(json.dumps({"results": out}))
"""

ENGINE_TIMEOUT = 15.0


class EngineTimeout(RuntimeError):
    pass


def run_python(pattern: str, flags: str, mode: str, strings: Sequence[str],
               timeout: float = ENGINE_TIMEOUT) -> list[dict]:
    """Run the pattern in a separate Python process, so a runaway match can be stopped."""
    job = {"pattern": pattern, "flags": flavor_python.flags_from_letters(flags), "mode": mode,
           "strings": list(strings)}
    try:
        proc = subprocess.run([sys.executable, "-I", "-c", _PY_SCRIPT], input=json.dumps(job),
                              capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="surrogatepass")
    except subprocess.TimeoutExpired:
        raise EngineTimeout(
            f"Python's re was still matching after {timeout:g} s; the pattern backtracks "
            "catastrophically on at least one of these strings (check_redos explains why).")
    if proc.returncode != 0:
        raise RuntimeError(f"Python failed: {proc.stderr.strip()[-500:]}")
    res = json.loads(proc.stdout)
    if "error" in res:
        raise ValueError(f"Python's re rejected the pattern: {res['error']}")
    return res["results"]


def js_codes(s: str, flags: str) -> list[int]:
    if "u" in flags:
        return [ord(c) for c in s]
    return list(_utf16(s))


def _utf16(s: str):
    for c in s:
        cp = ord(c)
        if cp > 0xFFFF:
            cp -= 0x10000
            yield 0xD800 + (cp >> 10)
            yield 0xDC00 + (cp & 0x3FF)
        else:
            yield cp


def run_node(jobs: list[dict], timeout: float = ENGINE_TIMEOUT) -> Optional[list[dict]]:
    """Run jobs of {pattern, flags, mode, strings(code lists)}; None if no Node."""
    node = node_path()
    if not node:
        return None
    payload = json.dumps({"jobs": jobs})
    try:
        proc = subprocess.run([node, "--stack-size=4000", "-e", _NODE_SCRIPT], input=payload,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise EngineTimeout(
            f"Node's RegExp was still matching after {timeout:g} s; the pattern backtracks "
            "catastrophically on at least one of these strings (check_redos explains why).")
    if proc.returncode != 0:
        raise RuntimeError(f"Node failed: {proc.stderr.strip()[:500]}")
    return json.loads(proc.stdout)


def run(flavor: str, pattern: str, flags: str, mode: str, strings: Sequence[str]) -> Optional[list[dict]]:
    """Results from the real engine, or None when that engine isn't available."""
    if flavor == "python":
        return run_python(pattern, flags, mode, strings)
    res = run_node([{"pattern": pattern, "flags": flags, "mode": mode,
                     "strings": [js_codes(s, flags) for s in strings]}])
    if res is None:
        return None
    if "error" in res[0]:
        raise ValueError(f"Node rejected the pattern: {res[0]['error']}")
    return res[0]["results"]


# timing in a separate process, so a catastrophic case can be killed --------

_PY_TIMER = r"""
import json, re, sys, time
job = json.loads(sys.stdin.read())
rx = re.compile(job["pattern"], job["flags"])
fn = {"fullmatch": rx.fullmatch, "match": rx.match, "search": rx.search}[job["mode"]]
s = "".join(map(chr, job["codes"]))
t0 = time.perf_counter(); fn(s); print(time.perf_counter() - t0)
"""

_NODE_TIMER = r"""
const job = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const flags = job.flags.replace(/[gy]/g, '');
let re;
if (job.mode === 'fullmatch') re = new RegExp('(?:' + job.pattern + ')(?![\\s\\S])', flags + 'y');
else if (job.mode === 'match') re = new RegExp(job.pattern, flags + 'y');
else re = new RegExp(job.pattern, flags);
const s = flags.includes('u') ? String.fromCodePoint(...job.codes) : String.fromCharCode(...job.codes);
const t0 = process.hrtime.bigint(); re.exec(s); const t1 = process.hrtime.bigint();
process.stdout.write(String(Number(t1 - t0) / 1e9));
"""


def time_once(flavor: str, pattern: str, flags: str, mode: str, codes: list[int],
              timeout: float) -> Optional[float]:
    """Seconds for one match attempt, or None if it was still running at ``timeout``."""
    if flavor == "python":
        job = {"pattern": pattern, "flags": flavor_python.flags_from_letters(flags),
               "mode": mode, "codes": codes}
        cmd = [sys.executable, "-I", "-c", _PY_TIMER]
    else:
        node = node_path()
        if not node:
            raise RuntimeError("Node is not installed")
        job = {"pattern": pattern, "flags": flags, "mode": mode, "codes": codes}
        cmd = [node, "--stack-size=4000", "-e", _NODE_TIMER]
    try:
        proc = subprocess.run(cmd, input=json.dumps(job), capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[-500:])
    return float(proc.stdout.strip())
