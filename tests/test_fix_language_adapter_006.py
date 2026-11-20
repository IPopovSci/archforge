"""Acceptance tests for FIX-LANGUAGE-ADAPTER-006: the three regressions the
round-5 review found in FIX-LANGUAGE-ADAPTER-004's own landed changes — a
Python-only bounded edit passing with pytest's empty-suite exit 5
(REQ-REPAIR6-EDITVERDICT), an explicitly declared godot_cases check passing
while the policy declares no [cases] runner (REQ-REPAIR6-EXPLICITCHECK), and
GDScript import extraction missing escaped quotes in single-quoted paths,
rejecting valid same-directory preloads and counting preloads that appear
only in comments (REQ-REPAIR6-IMPORTS)."""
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

ITEMS = "def count(items):\n    return len(items)\n"
ITEMS_FIXED = "def count(items): return len(items)\n"


def _commit(message):
    h.git("add", "-A")
    h.git("-c", "user.name=Test", "-c", "user.email=test@localhost",
          "commit", "-qm", message)


def _tached(root, tests=False):
    """A Tach-only project: one owned Python module under a Tach policy —
    no godot.toml, no native rows. `tests=True` additionally writes a real
    passing test for the edited module, baseline-committed so the worktree
    carries it."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                     ".pytest_cache/\n.ruff_cache/\n")
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n',
        encoding="utf-8")
    (root / "items.py").write_text(ITEMS, encoding="utf-8")
    if tests:
        (root / "tests" / "test_items.py").write_text(
            "import items\n\n\ndef test_count():\n"
            "    assert items.count([1]) == 1\n", encoding="utf-8")
    h.git("init", "-q", cwd=root)


def _mixed(root, cases=True):
    """A mixed project: one owned Python module under a Tach policy plus the
    root godot.toml convention with a native component — and deliberately no
    Python test files, so pytest rides along with an empty suite. `cases`
    selects the native case command table: a good table or no table at all."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                     ".pytest_cache/\n.ruff_cache/\n")
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n',
        encoding="utf-8")
    (root / "items.py").write_text(ITEMS, encoding="utf-8")
    godot = ('[[modules]]\npath = "src"\ndepends_on = []\n\n'
             '[components]\n"game.counter" = "src/counter.gd"\n')
    if cases is True:
        godot += '\n[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n'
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


def test_python_edits_fail_when_no_python_test_judged_them(tmp_path,
                                                           monkeypatch):
    """REQ-REPAIR6-EDITVERDICT: pytest judges Python, so a bounded edit to a
    `.py` file an empty suite did not run is unverified and fails like any
    other row — in a Tach-only project and in a mixed project alike — while a
    native edit in a mixed project keeps the empty-suite exemption and a
    Python edit with a real passing suite keeps passing."""
    from scripts import codex_role as roles

    # Repro — Tach-only project, empty suite: the Python edit fails and the
    # record beside the stub receipt shows the unjudged pytest row.
    root = tmp_path / "tached_repro"
    _tached(root)
    _env(tmp_path, monkeypatch, root)
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt_repro"), "HEAD")
    folder = tmp_path / "roles" / "repro"
    folder.mkdir(parents=True, exist_ok=True)
    stub_receipt = folder / "receipt.json"
    stub_receipt.write_text("{}", encoding="utf-8")

    def fake_invoke(role, task, prompt, *, worktree=None, write=False,
                    schema=None):
        return (json.dumps({"source": ITEMS_FIXED}),
                {"thread_id": "test-thread", "receipt": str(stub_receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke)
    with pytest.raises(ValueError, match="Verification failed"):
        roles._edit_file("EDIT-600", "tidy the count",
                         tmp_path / "wt_repro", "items.py")
    record = json.loads((folder / "edit.json").read_text(encoding="utf-8"))
    assert record["passed"] is False
    assert record["checks"]["pytest"]["exit"] == 5
    assert record["checks"]["tach"]["exit"] == 0

    # Control A — mixed project native edit with an empty Python suite: the
    # landed Scenario B exemption is preserved.
    root = tmp_path / "mixed_native"
    _mixed(root)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt_native"), "HEAD")

    def fake_invoke_native(role, task, prompt, *, worktree=None, write=False,
                           schema=None):
        folder = tmp_path / "roles" / "native"
        folder.mkdir(parents=True, exist_ok=True)
        stub_receipt = folder / "receipt.json"
        stub_receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": COUNTER_FIXED}),
                {"thread_id": "test-thread", "receipt": str(stub_receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke_native)
    record = roles._edit_file("EDIT-601", "fix the return",
                              tmp_path / "wt_native", "src/counter.gd")
    assert record["passed"] is True
    assert record["checks"]["pytest"]["exit"] == 5

    # Control B — Tach-only project with a real passing test for the edited
    # module: the Python edit passes through the suite that judged it.
    root = tmp_path / "tached_tested"
    _tached(root, tests=True)
    _env(tmp_path, monkeypatch, root)
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt_tested"), "HEAD")

    def fake_invoke_tested(role, task, prompt, *, worktree=None, write=False,
                           schema=None):
        folder = tmp_path / "roles" / "tested"
        folder.mkdir(parents=True, exist_ok=True)
        stub_receipt = folder / "receipt.json"
        stub_receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": ITEMS_FIXED}),
                {"thread_id": "test-thread", "receipt": str(stub_receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke_tested)
    record = roles._edit_file("EDIT-602", "tidy the count",
                              tmp_path / "wt_tested", "items.py")
    assert record["passed"] is True
    assert record["checks"]["pytest"]["exit"] == 0

    # Control C — mixed project Python edit with an empty suite: the edit
    # fails exactly like the Tach-only repro.
    root = tmp_path / "mixed_python"
    _mixed(root)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt_python"), "HEAD")

    def fake_invoke_python(role, task, prompt, *, worktree=None, write=False,
                           schema=None):
        folder = tmp_path / "roles" / "python"
        folder.mkdir(parents=True, exist_ok=True)
        stub_receipt = folder / "receipt.json"
        stub_receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": ITEMS_FIXED}),
                {"thread_id": "test-thread", "receipt": str(stub_receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke_python)
    with pytest.raises(ValueError, match="Verification failed"):
        roles._edit_file("EDIT-603", "tidy the count",
                         tmp_path / "wt_python", "items.py")
    record = json.loads(
        ((tmp_path / "roles" / "python") / "edit.json").read_text(
            encoding="utf-8"))
    assert record["passed"] is False
    assert record["checks"]["pytest"]["exit"] == 5


def test_explicitly_declared_native_cases_fail_without_a_runner(tmp_path,
                                                                monkeypatch):
    """REQ-REPAIR6-EXPLICITCHECK: a check the ticket itself declares is an
    assertion about the project — it runs marked and the native case row
    fails closed when the policy declares no [cases] runner — while the
    unmarked default row keeps riding leniently and a configured runner
    keeps passing under the same marker."""
    # Repro — mixed project without a [cases] table, a Python ticket that
    # declares godot_cases: the marked row fails closed and fails the verify.
    root = tmp_path / "expl_repro"
    _mixed(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="EXPL-600", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR6-EXPLICITCHECK-600":
                                    "count counts the items"},
                      unknowns=[], checks=["godot_cases"])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_expl_600.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR6-EXPLICITCHECK-600": ["tests/test_expl_600.py::test_present"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert result["checks"]["godot_cases"]["exit"] == 1
    assert "godot_cases failed" in result["problems"]

    # Control A — the identical project and ticket without declaring checks:
    # the unmarked default row rides leniently and the contract passes.
    root = tmp_path / "expl_default"
    _mixed(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="EXPL-601", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR6-EXPLICITCHECK-601":
                                    "count counts the items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_expl_601.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR6-EXPLICITCHECK-601": ["tests/test_expl_601.py::test_present"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert ("no native case command declared"
            in result["checks"]["godot_cases"]["output"])

    # Control B — a configured project: the ticket-declared row runs marked
    # through the configured runner and passes.
    root = tmp_path / "expl_configured"
    _mixed(root, cases=True)
    bin_dir = _env(tmp_path, monkeypatch, root)
    _report(bin_dir, [{"id": "tests/test_expl_602.gd::case_one",
                       "status": "passed"}])
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="EXPL-602", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR6-EXPLICITCHECK-602":
                                    "count counts the items"},
                      unknowns=[], checks=["godot_cases"])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_expl_602.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR6-EXPLICITCHECK-602": ["tests/test_expl_602.py::test_present"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["godot_cases"]["exit"] == 0


def test_import_extraction_survives_escapes_comments_and_relative_paths(
        tmp_path):
    """REQ-REPAIR6-IMPORTS: extraction matches Godot string semantics — an
    escaped quote inside a single-quoted path stays visible, a same-directory
    preload resolves like Godot's own, a preload mentioned only in a comment
    is never an import — while undeclared relative edges and both quote
    styles keep failing exactly as the round-4 repair pinned them."""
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

    # Repro a — an escaped quote inside a single-quoted path names a real
    # file, so the cross-module dependency must be visible.
    escaped = tmp_path / "escaped"
    build(escaped, "const S = preload('res://core/b\\'s.gd')\n")
    (escaped / "core" / "b's.gd").write_text("extends Node\n", encoding="utf-8")
    problems = gb.check(escaped, policy([]))
    assert any("from module 'core'" in problem for problem in problems)

    # Repro b — a valid same-directory preload resolves against the
    # importing script's own directory and reports nothing.
    same_dir = tmp_path / "same_dir"
    build(same_dir, "const S = preload('helper.gd')\n")
    (same_dir / "src" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
    assert gb.check(same_dir, policy([])) == []

    # Repro c — a preload appearing only in a comment, whole-line and
    # trailing, is speech about a dependency, never the dependency itself.
    commented = tmp_path / "commented"
    build(commented, "# const S = preload('res://core/b.gd')\n"
                     "var x := 1 # load('res://core/c.gd')\n")
    (commented / "core" / "c.gd").write_text("extends Node\n", encoding="utf-8")
    assert gb.check(commented, policy([])) == []

    # Control d — a relative ../ preload crossing modules undeclared is
    # reported: the relative resolution is general, not a same-dir special
    # case.
    relative = tmp_path / "relative"
    build(relative, "const S = preload('../core/b.gd')\n")
    problems = gb.check(relative, policy([]))
    assert any("from module 'core'" in problem for problem in problems)

    # Control e — declared dependencies in both quote styles stay clean.
    declared = tmp_path / "declared"
    build(declared, "const S = preload('res://core/b.gd')\n"
                    'const T = load("res://core/b.gd")\n', declared=True)
    assert gb.check(declared, policy(["core"])) == []

    # Control f — the landed round-4 pinned behaviors stay: a plain
    # single-quoted res:// preload is still detected. The landed
    # tests/test_fix_language_adapter_004.py
    # test_single_quoted_script_imports_fail_the_boundary_check keeps
    # passing untouched alongside it.
    plain = tmp_path / "plain"
    build(plain, "const S = preload('res://core/b.gd')\n")
    problems = gb.check(plain, policy([]))
    assert any("from module 'core'" in problem for problem in problems)
