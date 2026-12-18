import anyio
from mcp import Client

from regex_proof.server import server

TOOLS = {"compare_regexes", "check_redos", "check_portability", "regex_examples", "test_regex"}


async def _call(name, args):
    async with Client(server) as c:
        return await c.call_tool(name, args)


def call(name, args):
    return anyio.run(_call, name, args)


def test_tools_listed_read_only():
    async def go():
        async with Client(server) as c:
            return (await c.list_tools()).tools

    tools = anyio.run(go)
    assert {t.name for t in tools} == TOOLS
    assert all(t.annotations.read_only_hint for t in tools)


def test_compare_through_mcp():
    r = call("compare_regexes", {"pattern_a": r"\d", "pattern_b": "[0-9]"})
    assert not r.is_error
    assert r.structured_content["relation"] == "b_subset_of_a"


def test_errors_come_back_readable():
    r = call("compare_regexes", {"pattern_a": "a(", "pattern_b": "a"})
    assert r.is_error
    r = call("compare_regexes", {"pattern_a": r"(a)\1", "pattern_b": "aa"})
    assert r.is_error and "backreference" in r.content[0].text
    r = call("compare_regexes", {"pattern_a": "a" * 5000, "pattern_b": "a"})
    assert r.is_error


def test_catastrophic_pattern_in_test_regex_times_out_instead_of_hanging(monkeypatch):
    from regex_proof import engines
    monkeypatch.setattr(engines, "ENGINE_TIMEOUT", 1.0)
    monkeypatch.setattr(engines.run_python, "__defaults__", (1.0,))
    r = call("test_regex", {"pattern": r"(a+)+$", "mode": "search",
                            "should_not_match": ["a" * 40 + "!"]})
    assert r.is_error and "catastrophically" in r.content[0].text
