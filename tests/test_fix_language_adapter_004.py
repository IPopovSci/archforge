"""Acceptance tests for FIX-LANGUAGE-ADAPTER-004: the three defects of the
fourth audit pass — single-quoted preload/load/extends script imports were
invisible to the GDScript boundary check (REQ-FIX4-QUOTES), convention-composed
rows failed on empty evidence states instead of recording them (pytest's empty
suite, an absent or malformed [cases] table — REQ-FIX4-EMPTY), and a class
header without a name crashed the surface fingerprint instead of refusing
cleanly (REQ-FIX4-NAMELESS)."""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

import harness as h

REPO = Path(__file__).resolve().parents[1]

COUNTER = ("class_name GCounter\n"
           "extends Node\n"
           "\n"
           "var total := 0\n"
           "\n"
           "func add(n: int) -> int:\n"
           "\ttotal += n\n"
           "\treturn n\n")

COUNTER_FIXED = COUNTER.replace("return n", "return total")

CASE_SOURCE = ("extends SceneTree\n"
               "\n"
               "# case_one: counter.add returns the running total\n"
               "func _case_one() -> void:\n"
               "\tvar counter := GCounter.new()\n"
               "\tassert(counter.add(2) == 2)\n"
               "\tassert(counter.add(3) == 5)\n")


def _commit(message):
    h.git("add", "-A")
    h.git("-c", "user.name=Test", "-c", "user.email=test@localhost",
          "commit", "-qm", message)


def _game(root, cases=True):
    """A native-only project: one owned native component under the root
    godot.toml convention — no Tach policy, no Python module, no pytest.
    `cases` selects the native case command table: a good table, a malformed
    non-list command or no table at all."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                     ".pytest_cache/\n.ruff_cache/\n")
    godot = ('[[modules]]\npath = "src"\ndepends_on = []\n\n'
             '[components]\n"game.counter" = "src/counter.gd"\n')
    if cases is True:
        godot += '\n[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n'
    elif cases == "bad":
        godot += '\n[cases]\ncommand = "not-a-list"\n'
    (root / "godot.toml").write_text(godot, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER, encoding="utf-8")
    h.git("init", "-q", cwd=root)


def _mixed(root, cases=True):
    """A mixed project: one owned Python module under a Tach policy plus the
    root godot.toml convention with a native component — and deliberately no
    Python test files, so pytest rides along with an empty suite. `cases`
    selects the native case command table like _game."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                     ".pytest_cache/\n.ruff_cache/\n")
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n',
        encoding="utf-8")
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
    godot = ('[[modules]]\npath = "src"\ndepends_on = []\n\n'
             '[components]\n"game.counter" = "src/counter.gd"\n')
    if cases is True:
        godot += '\n[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n'
    elif cases == "bad":
        godot += '\n[cases]\ncommand = "not-a-list"\n'
    (root / "godot.toml").write_text(godot, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER, encoding="utf-8")
    shutil.copyfile(REPO / "ruff.toml", root / "ruff.toml")
    h.git("init", "-q", cwd=root)


def _stubs(bin_dir):
    """Stubbed native tooling on PATH: a gdlint that passes and a case runner
    that copies the canned report to the harness-controlled path."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "gdlint.cmd").write_text("@echo off\r\nexit /b 0\r\n",
                                        encoding="ascii")
    (bin_dir / "gdselftest.cmd").write_text(
        '@echo off\r\ncopy /y "%~dp0report.json" "%~2" >nul\r\nexit /b 0\r\n',
        encoding="ascii")


def _report(bin_dir, rows):
    """The stub runner's canned report: what the project's real headless
    runner would have written at the {report} placeholder."""
    (bin_dir / "report.json").write_text(json.dumps({"cases": rows}),
                                         encoding="utf-8")


def _env(tmp_path, monkeypatch, root):
    """Install the stubs on PATH and enter the project root; the caller
    commits the baseline and writes its report."""
    bin_dir = tmp_path / "bin"
    _stubs(bin_dir)
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(
        [str(bin_dir), os.environ.get("PATH", "")]))
    return bin_dir


def _render():
    """The rendered catalog a mixed project needs before doc_gates can pass."""
    h.run(sys.executable, str(h.INSTALL / "scripts" / "doc_catalog.py"),
          "render", ".")


def test_single_quoted_script_imports_fail_the_boundary_check(tmp_path):
    """REQ-FIX4-QUOTES: GDScript allows single quotes, so the boundary check
    must extract preload, load and extends in both quote styles — an
    undeclared cross-module dependency cannot hide behind single quotes —
    while a declared dependency keeps passing and `.gd` case sensitivity
    stays exactly as it was."""
    from scripts import godot_boundaries as gb

    def policy(depends):
        return {"modules": [{"path": "src", "depends_on": depends},
                            {"path": "core", "depends_on": []}]}

    def build(root, source, declared=False):
        (root / "src").mkdir(parents=True, exist_ok=True)
        (root / "core").mkdir(parents=True, exist_ok=True)
        deps = '["core"]' if declared else "[]"
        (root / "godot.toml").write_text(
            f'[[modules]]\npath = "src"\ndepends_on = {deps}\n\n'
            '[[modules]]\npath = "core"\ndepends_on = []\n', encoding="utf-8")
        (root / "src" / "a.gd").write_text(source, encoding="utf-8")
        (root / "core" / "b.gd").write_text("extends Node\n", encoding="utf-8")

    single_preload = tmp_path / "single_preload"
    build(single_preload, "const S = preload('res://core/b.gd')\n")
    problems = gb.check(single_preload, policy([]))
    assert any("from module 'core'" in problem for problem in problems)

    single_load = tmp_path / "single_load"
    build(single_load, "func use() -> void:\n"
                       "\tvar s = load('res://core/b.gd')\n"
                       "\treturn s\n")
    problems = gb.check(single_load, policy([]))
    assert any("from module 'core'" in problem for problem in problems)

    single_extends = tmp_path / "single_extends"
    build(single_extends, "extends 'res://core/b.gd'\n")
    problems = gb.check(single_extends, policy([]))
    assert any("from module 'core'" in problem for problem in problems)

    double_control = tmp_path / "double_control"
    build(double_control, 'const S = preload("res://core/b.gd")\n')
    problems = gb.check(double_control, policy([]))
    assert any("from module 'core'" in problem for problem in problems)

    declared_control = tmp_path / "declared_control"
    build(declared_control, "const S = preload('res://core/b.gd')\n",
          declared=True)
    assert gb.check(declared_control, policy(["core"])) == []


def test_empty_evidence_rows_record_but_do_not_fail(tmp_path, monkeypatch):
    """REQ-FIX4-EMPTY: pytest's empty suite (exit 5) is recorded without
    failing a contract whose evidence comes from the other world — in
    verification and on the bounded edit path alike — while requirement
    links still demand the acceptance file's own producer, so a Python
    acceptance file that collects no test cannot slip through."""
    # Scenario A — verify: a native-only ticket in a mixed project with no
    # Python test files passes; the pytest row records exit 5 and the native
    # link resolves through its own producer.
    root = tmp_path / "mixed_a"
    _mixed(root)
    bin_dir = _env(tmp_path, monkeypatch, root)
    _report(bin_dir, [{"id": "tests/test_mixd_400.gd::case_one",
                       "status": "passed"}])
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MIXD-400",
                      intent="The counter reports its running total",
                      components=["game.counter"], actions=["extend_behavior"],
                      requirements={"REQ-FIX4-EMPTY-A": "the counter change "
                                    "closes with linked native evidence"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    assert compiled["task"]["acceptance_file"] == "tests/test_mixd_400.gd"
    (root / "tests" / "test_mixd_400.gd").write_text(CASE_SOURCE,
                                                     encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-FIX4-EMPTY-A": ["tests/test_mixd_400.gd::case_one"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["pytest"]["exit"] == 5
    assert result["tests"]["tests/test_mixd_400.gd::case_one"] is True

    # Scenario B — bounded edit path: the same mixed project with no Python
    # tests; the empty pytest suite is recorded without failing the edit.
    root = tmp_path / "mixed_b"
    _mixed(root)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt"), "HEAD")
    from scripts import codex_role as roles

    def fake_invoke(role, task, prompt, *, worktree=None, write=False,
                    schema=None):
        folder = tmp_path / "roles" / "r"
        folder.mkdir(parents=True, exist_ok=True)
        stub_receipt = folder / "receipt.json"
        stub_receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": COUNTER_FIXED}),
                {"thread_id": "test-thread", "receipt": str(stub_receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke)
    record = roles._edit_file("MIXD-401", "fix the return", tmp_path / "wt",
                              "src/counter.gd")
    assert record["passed"] is True
    assert record["checks"]["pytest"]["exit"] == 5

    # Scenario C — guard: a Python ticket whose acceptance file collects no
    # test still fails, through the requirement link and never through a
    # phantom "pytest failed".
    root = tmp_path / "mixed_c"
    _mixed(root)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MIXD-402", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-FIX4-EMPTY-C": "count counts the "
                                    "items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_mixd_402.py").write_text(
        "def _filler():\n    return 1\n", encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-FIX4-EMPTY-C": ["tests/test_mixd_402.py::test_absent"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "pytest failed" not in result["problems"]
    assert ("REQ-FIX4-EMPTY-C lacks passing linked acceptance tests"
            in result["problems"])


def test_missing_cases_table_does_not_fail_python_contracts(tmp_path,
                                                            monkeypatch):
    """REQ-FIX4-EMPTY (cases row): an absent [cases] table is an OK empty
    state that fails no contract — Python or native — while a present but
    malformed table still fails closed, and native requirement links keep
    demanding their own producer."""
    # Scenario A: a mixed project without a [cases] table verifies a real
    # Python ticket green; the cases row records the empty state, exit 0.
    root = tmp_path / "mixed_cases_a"
    _mixed(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MIXD-403", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-FIX4-CASES-A": "count counts the "
                                    "items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_mixd_403.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-FIX4-CASES-A": ["tests/test_mixd_403.py::test_present"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert ("no native case command declared"
            in result["checks"]["godot_cases"]["output"])

    # Scenario B — guard: a [cases] value that is not a table still fails
    # closed, today's exact failure.
    root = tmp_path / "mixed_cases_b"
    _mixed(root, cases="bad")
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MIXD-404", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-FIX4-CASES-B": "count counts the "
                                    "items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_mixd_404.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-FIX4-CASES-B": ["tests/test_mixd_404.py::test_present"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "godot_cases failed" in result["problems"]

    # Scenario C — guard: a native-only project without a [cases] table
    # records the empty state, but its native requirement links still demand
    # the acceptance file's own producer, so a receipt pointing at a case no
    # runner ever reported fails the link.
    root = tmp_path / "native_cases_c"
    _game(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _commit("baseline")
    ticket = h.Ticket(version=1, id="NATV-405",
                      intent="The counter reports its running total",
                      components=["game.counter"], actions=["extend_behavior"],
                      requirements={"REQ-FIX4-CASES-C": "the counter change "
                                    "closes with linked native evidence"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    assert compiled["task"]["acceptance_file"] == "tests/test_natv_405.gd"
    (root / "tests" / "test_natv_405.gd").write_text(CASE_SOURCE,
                                                     encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-FIX4-CASES-C": ["tests/test_natv_405.gd::case_one"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert ("REQ-FIX4-CASES-C lacks passing linked acceptance tests"
            in result["problems"])


def test_nameless_class_header_refuses_cleanly():
    """REQ-FIX4-NAMELESS: a class header without a name — `class:` or
    `class 123:` — refuses cleanly with a ValueError instead of crashing the
    surface fingerprint with a bare AttributeError, while every named shape
    keeps its exact digest behavior: the FIX-003 moved-member pair still
    flips and a named inner class parameter change still flips."""
    with pytest.raises(ValueError, match="class declaration needs a name"):
        h.surface_digest("src/x.gd", "class:\n\tvar a := 1\n")
    with pytest.raises(ValueError, match="class declaration needs a name"):
        h.surface_digest("src/x.gd", "class 123:\n\tvar a := 1\n")
    reader = ("class_name Doc\n"
              "extends Node\n"
              "class Reader:\n"
              "\tfunc value() -> int:\n"
              "\t\treturn 1\n"
              "class Writer:\n"
              "\tpass\n")
    moved = ("class_name Doc\n"
             "extends Node\n"
             "class Reader:\n"
             "\tpass\n"
             "class Writer:\n"
             "\tfunc value() -> int:\n"
             "\t\treturn 1\n")
    assert h.surface_digest("src/x.gd", reader) != h.surface_digest(
        "src/x.gd", moved)
    inner = ("class_name G\nextends Node\n"
             "class Inner:\n\tfunc greet(n: int) -> void:\n\t\tpass\n")
    assert h.surface_digest("src/x.gd", inner) != h.surface_digest(
        "src/x.gd", inner.replace("n: int", "n: String"))
