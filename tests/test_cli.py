import json
import subprocess
import sys


def run(*args):
    return subprocess.run([sys.executable, "-m", "regex_proof", *args], capture_output=True,
                          text=True, timeout=120)


def test_compare_cli():
    p = run("compare", r"(a|b)*", r"(a*b*)*")
    assert p.returncode == 0
    assert json.loads(p.stdout)["relation"] == "equivalent"


def test_cli_error_exit_code():
    p = run("compare", "a(", "a")
    assert p.returncode == 2 and "regex-proof:" in p.stderr


def test_redos_cli_static():
    p = run("redos", r"(a+)+$", "--no-measure")
    assert json.loads(p.stdout)["static"] == "exponential"
