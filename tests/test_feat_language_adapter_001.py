"""Acceptance tests for FEAT-LANGUAGE-ADAPTER-001: the boundary between the
language-neutral contract lifecycle and project-specific component and
evidence adapters, exercised through a disposable synthetic GDScript project
with no Python module, Tach policy or pytest of its own."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import harness as h

REPO = Path(__file__).resolve().parents[1]
ADAPTER = REPO / "scripts" / "godot_check.py"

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


def _game(root):
    """A minimal synthetic GDScript project: one owned native component, the
    components and cases tables, a vendored adapter script and stubbed native
    tooling — no Python module, Tach policy or pytest of its own."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "scripts").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\nscripts/\n__pycache__/\n"
                                      ".pytest_cache/\n.ruff_cache/\n")
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"game.counter" = "src/counter.gd"\n\n'
        '[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n')
    (root / "src" / "counter.gd").write_text(COUNTER, encoding="utf-8")
    shutil.copyfile(ADAPTER, root / "scripts" / "godot_check.py")
    h.git("init", "-q", cwd=root)


def _canned(bin_dir, case_id, status):
    """The stub runner's canned report: what the project's real headless
    runner would have written at the {report} placeholder."""
    (bin_dir / "report.json").write_text(json.dumps(
        {"cases": [{"id": f"tests/test_natv_100.gd::{case_id}", "status": status,
                    "output": "stubbed native run"}]}), encoding="utf-8")


def _stubs(bin_dir, case_id, status):
    """Stubbed native tooling on PATH: a gdlint that passes and a case runner
    that copies the canned report to the harness-controlled path."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "gdlint.cmd").write_text("@echo off\r\nexit /b 0\r\n",
                                        encoding="ascii")
    (bin_dir / "gdselftest.cmd").write_text(
        '@echo off\r\ncopy /y "%~dp0report.json" "%~2" >nul\r\nexit /b 0\r\n',
        encoding="ascii")
    _canned(bin_dir, case_id, status)


def _ticket():
    return h.Ticket(version=1, id="NATV-100",
                    intent="The counter reports its running total",
                    components=["game.counter"], actions=["extend_behavior"],
                    requirements={"REQ-NATV-A": "counter.add returns the running "
                                                "total"},
                    unknowns=[])


def _review(revision, ticket, public_api=None):
    return h.ReviewedDelta(
        version=1, revision=revision, ticket_digest=h.ticket_digest(ticket),
        rationale="Approve the native component change through the shared "
                  "scope, revision, review and evidence lifecycle",
        extra_paths=[], public_api=public_api or {},
        intent_review=h.IntentReview(
            version=1, affected="Callers of the counter component",
            preserve="The counter keeps its reviewed public surface unless "
                     "this review approves the adapter's digest",
            incomplete="A surface change that skips this approval or a case "
                       "report the adapter never validated",
            example_requirement="REQ-NATV-A",
            example="The native case tests/test_natv_100.gd::case_one "
                    "resolves through the adapter's written case report "
                    "with no pytest in the target project"))


def _native_env(tmp_path, monkeypatch, case_id="case_one", status="passed"):
    """Build the synthetic project, install the stubs on PATH and enter the
    project root; the caller commits the baseline."""
    root = tmp_path / "game"
    _game(root)
    bin_dir = tmp_path / "bin"
    _stubs(bin_dir, case_id, status)
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(
        [str(bin_dir), os.environ.get("PATH", "")]))
    return root


def test_native_project_declares_and_compiles(tmp_path, monkeypatch):
    """REQ-ADAPTER-CATALOG: a minimal non-Python project declares an owned
    native component, resolves it in the catalog and compiles an ordinary
    FULL ticket against it — no surrogate Python module or Tach policy."""
    root = _native_env(tmp_path, monkeypatch)
    _commit("baseline")
    assert h.catalog().modules == {"game.counter": "src/counter.gd"}
    ticket = _ticket()
    compiled = h.compile_ticket(ticket, _review(h.clean_revision(), ticket))
    task = compiled["task"]
    assert task["scope"] == ["src/counter.gd", "tests/test_natv_100.gd"]
    assert task["acceptance_file"] == "tests/test_natv_100.gd"
    for row in ("godot_cases", "gdlint"):
        assert row in task["checks"]
    for row in ("tach", "pytest", "doc_gates", "ruff"):
        assert row not in task["checks"]
    assert not h.git("ls-files", "--", "*.py")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-NATV-A": ["tests/test_natv_100.gd::case_one"]})
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert result["tests"]["tests/test_natv_100.gd::case_one"] is True
    Path("godot.toml").unlink()
    _commit("policy removed")
    with pytest.raises(ValueError, match="No recognized ownership policy"):
        h.catalog()
    Path("godot.toml").write_text('[[modules]]\npath = "src"\ndepends_on = []\n\n'
                                  '[components]\n"game.stray" = "stray.gd"\n')
    Path("stray.gd").write_text("extends Node\n", encoding="utf-8")
    _commit("stray component")
    with pytest.raises(ValueError, match="inside a declared module path"):
        h.catalog()


def test_native_surface_change_requires_matching_approval(tmp_path, monkeypatch):
    """REQ-ADAPTER-SURFACE: the change-review workflow recognizes a public
    surface change reported by the project's adapter and requires a matching
    approval; a body-only edit stays routine."""
    root = _native_env(tmp_path, monkeypatch)
    _commit("baseline")
    base = h.clean_revision()
    ticket = _ticket()
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-NATV-A": ["tests/test_natv_100.gd::case_one"]})
    surface_change = COUNTER + "\nfunc reset() -> void:\n\ttotal = 0\n"
    after = h.surface_digest("src/counter.gd", surface_change)
    assert after != h.surface_digest("src/counter.gd", COUNTER)
    compiled = h.compile_ticket(ticket, _review(base, ticket))
    approved = h.compile_ticket(
        ticket, _review(base, ticket, public_api={"src/counter.gd": after}))
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(surface_change, encoding="utf-8")
    _commit("unapproved surface candidate")
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert any("Unapproved public interface change in src/counter.gd" in problem
               for problem in result["problems"])
    body_only = COUNTER.replace("total += n", "total = total + n")
    (root / "src" / "counter.gd").write_text(body_only, encoding="utf-8")
    _commit("body-only candidate")
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    (root / "src" / "counter.gd").write_text(surface_change, encoding="utf-8")
    _commit("approved surface candidate")
    result = h.verify(approved["contract"], root, receipt)
    assert result["passed"], result
    cli = subprocess.run([sys.executable, str(REPO / "harness.py"), "api-digest",
                          "src/counter.gd"], capture_output=True, encoding="utf-8",
                         timeout=60, check=True)
    assert json.loads(cli.stdout) == after


def test_native_case_evidence_has_pytest_semantics(tmp_path, monkeypatch):
    """REQ-ADAPTER-EVIDENCE: an adapter check reports a stable native case
    linked to a requirement, and passing, failing and absent cases keep the
    Python verification semantics without pytest in the target project."""
    root = _native_env(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    _commit("baseline")
    ticket = _ticket()
    compiled = h.compile_ticket(ticket, _review(h.clean_revision(), ticket))
    assert "pytest" not in compiled["task"]["checks"]
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-NATV-A": ["tests/test_natv_100.gd::case_one"]})
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["tests"]["tests/test_natv_100.gd::case_one"] is True
    _canned(bin_dir, "case_one", "failed")
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "godot_cases failed" in result["problems"]
    assert "REQ-NATV-A lacks passing linked acceptance tests" in result["problems"]
    assert result["tests"]["tests/test_natv_100.gd::case_one"] is False
    assert h.demonstrates_defect(result) is True
    _canned(bin_dir, "case_other", "passed")
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "REQ-NATV-A lacks passing linked acceptance tests" in result["problems"]
    assert h.demonstrates_defect(result) is False


def test_python_lifecycle_is_unchanged(tmp_path, monkeypatch):
    """REQ-ADAPTER-COMPAT: the second-language example and the Python world
    share the lifecycle; Tach-only repositories compile byte-identical
    contracts, and a project carrying both conventions runs both worlds'
    gates."""
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    h.git("init", "-q")
    Path(".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                  ".pytest_cache/\n")
    Path("items.py").write_text("def count(items): return len(items)\n")
    Path("tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n')
    _commit("baseline")
    ticket = h.Ticket(version=1, id="COMPAT-100", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-C-A": "count counts the items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    task = compiled["task"]
    assert h.catalog().modules == {"items": "items.py"}
    assert task["scope"] == ["items.py", "tests/test_compat_100.py"]
    assert task["acceptance_file"] == "tests/test_compat_100.py"
    assert task["checks"] == list(h.DEFAULT_CHECKS)
    Path("godot.toml").write_text('[[modules]]\npath = "src"\ndepends_on = []\n')
    _commit("convention")
    both = h.compile_ticket(ticket.model_copy(update={"id": "COMPAT-101"}))
    assert both["task"]["checks"] == [*h.DEFAULT_CHECKS, "gdlint", "godot_cases"]
