"""Run a headless Godot command as a harness check.

``run_check`` returns the same ``{"exit", "output"}`` shape the verifier
records for Tach and pytest, so a future compiled-check integration can
consume it unchanged. The ``selftest`` convenience composes the canonical
headless run used by game projects:

    python scripts/godot_check.py selftest <project> --godot <binary>

Generic commands run through ``run`` with a timeout; the command's exit code
and output are reported as data and the adapter itself exits 0 once the
command ran:

    python scripts/godot_check.py run --timeout 60 -- godot --headless ...

The ``lint`` subcommand is the registered gdlint check row (LINT-GD-1): it
scopes GDScript files through the root ``godot.toml`` boundary policy, fails
closed when gdlint is not on PATH, and propagates gdlint's exit code:

    python scripts/godot_check.py lint <project> --policy godot.toml
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

TAIL = 3000


def run_check(command, cwd=None, timeout=120):
    """Execute one command and report its exit code, captured output and timeouts."""
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"exit": 124, "output": f"command timed out after {timeout}s"}
    except OSError as exc:
        return {"exit": 126, "output": f"command failed to start: {exc}"}
    return {"exit": result.returncode, "output": (result.stdout + result.stderr)[-TAIL:]}


def lint_scope(root, policy_path):
    """Policy-covered GDScript files: the boundary convention sets lint scope."""
    policy = tomllib.loads(Path(policy_path).read_text(encoding="utf-8"))
    bases = [str(module["path"]).rstrip("/") for module in policy["modules"]]
    root = Path(root)
    scoped = []
    for path in sorted(root.rglob("*.gd")):
        rel = path.relative_to(root).as_posix()
        if any(rel == base or rel.startswith(base + "/") for base in bases):
            scoped.append(rel)
    return scoped


def lint(project, policy="godot.toml"):
    """Run gdlint over the convention-scoped GDScript files, fail-closed."""
    policy_path = Path(policy)
    if not policy_path.is_absolute():
        policy_path = Path(project) / policy_path
    if not policy_path.is_file():
        print(f"[FAIL] policy file {policy} is missing; the root godot.toml "
              "convention governs the gdlint gate")
        return 1
    files = lint_scope(project, policy_path)
    if not files:
        print("[OK] no policy-covered GDScript files to lint")
        return 0
    binary = shutil.which("gdlint")
    if binary is None:
        print("[FAIL] gdlint is unavailable in this environment (gdtoolkit is "
              "deliberately absent from the locked harness environment); the "
              "check fails closed rather than passing silently")
        return 1
    result = run_check([binary, *files], cwd=project)
    print(result["output"])
    return result["exit"]


def compose_selftest(project, godot=None):
    """Build the headless selftest command for a Godot project."""
    binary = godot or os.environ.get("GODOT_BIN") or "godot"
    return [binary, "--headless", "--path", str(project), "-s", "res://tests/selftest.gd"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="op", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--timeout", type=int, default=120)
    run_p.add_argument("--cwd")
    run_p.add_argument("command", nargs=argparse.REMAINDER)
    self_p = sub.add_parser("selftest")
    self_p.add_argument("project")
    self_p.add_argument("--godot")
    self_p.add_argument("--timeout", type=int, default=120)
    self_p.add_argument("--cwd")
    lint_p = sub.add_parser("lint")
    lint_p.add_argument("project")
    lint_p.add_argument("--policy", default="godot.toml")
    args = parser.parse_args(argv)
    if args.op == "selftest":
        command = compose_selftest(args.project, args.godot)
    elif args.op == "lint":
        return lint(args.project, args.policy)
    else:
        command = list(args.command)
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            parser.error("run requires a command")
        print(json.dumps(run_check(command, cwd=args.cwd, timeout=args.timeout), indent=2))
        return 0
    print(json.dumps(run_check(command, cwd=args.cwd, timeout=args.timeout), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
