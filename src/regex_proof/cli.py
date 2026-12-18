"""Command line: run the MCP server, or ask a question directly."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="regex-proof",
        description="Exact answers about Python and JavaScript regexes. With no command, "
                    "runs the MCP server on stdio.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")

    def common(p, flags_name="--flags"):
        p.add_argument("--flavor", default="python", help="python or javascript")
        p.add_argument("--mode", choices=["fullmatch", "match", "search"])
        p.add_argument(flags_name, default="", help="flag letters, e.g. i or ims")

    c = sub.add_parser("compare", help="are two regexes equivalent?")
    c.add_argument("a")
    c.add_argument("b")
    common(c)
    r = sub.add_parser("redos", help="check for catastrophic backtracking")
    r.add_argument("pattern")
    common(r)
    r.add_argument("--no-measure", action="store_true")
    p = sub.add_parser("port", help="does a regex mean the same in Python and JavaScript?")
    p.add_argument("pattern")
    p.add_argument("--from", dest="src", default="python")
    p.add_argument("--to", dest="dst", default="javascript")
    p.add_argument("--flags", default="")
    p.add_argument("--mode", choices=["fullmatch", "match", "search"])
    e = sub.add_parser("examples", help="strings the regex accepts, and near misses")
    e.add_argument("pattern")
    common(e)
    e.add_argument("--count", type=int, default=8)
    sub.add_parser("serve", help="run the MCP server on stdio (the default)")
    args = ap.parse_args(argv)

    if args.cmd in (None, "serve"):
        from .server import main as serve
        serve()
        return 0

    from . import analysis, redos
    from .ir import Unsupported
    try:
        if args.cmd == "compare":
            out = analysis.compare(args.a, args.b, args.flavor, args.flags, None, args.mode or "fullmatch")
        elif args.cmd == "redos":
            out = redos.check(args.pattern, args.flavor, args.flags, args.mode or "search",
                              measure=not args.no_measure)
        elif args.cmd == "port":
            out = analysis.portability(args.pattern, args.src, args.dst, args.flags, None,
                                       args.mode or "fullmatch")
        else:
            out = analysis.examples(args.pattern, args.flavor, args.flags, args.mode or "fullmatch",
                                    args.count)
    except (Unsupported, ValueError, RuntimeError) as exc:
        print(f"regex-proof: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0
