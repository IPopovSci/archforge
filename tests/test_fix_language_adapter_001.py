"""Acceptance tests for FIX-LANGUAGE-ADAPTER-001: the six findings from the
first external review round of the language-adapter boundary — routing and
compilation in a policy-less native project (finding 1), adapter scripts
resolved from the Archforge installation (finding 2), complete class-scope
surface fingerprints (finding 3), whole-report validation before any
observation is admitted (finding 4), requirement links bound to the
acceptance file's evidence producer (finding 5) and skip accounting that
does not fail a contract on an unrelated skipped case (finding 6)."""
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

SURFACE_CHANGE = COUNTER + "\nfunc reset() -> void:\n\ttotal = 0\n"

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
    components and cases tables and stubbed native tooling — no Python
    module, Tach policy, pytest, scripts/ directory or vendored adapter of
    its own; the registered checks must resolve from the installation."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                      ".pytest_cache/\n.ruff_cache/\n")
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"game.counter" = "src/counter.gd"\n\n'
        '[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n')
    (root / "src" / "counter.gd").write_text(COUNTER, encoding="utf-8")
    h.git("init", "-q", cwd=root)


def _mixed(root):
    """A mixed project: one owned Python module under a Tach policy plus the
    root godot.toml convention with a native case command and a covered .gd
    file, so both worlds' gates ride one contract."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / ".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n"
                                      ".pytest_cache/\n.ruff_cache/\n")
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n')
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n')
    (root / "src" / "x.gd").write_text("extends Node\n", encoding="utf-8")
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


def _native_env(tmp_path, monkeypatch):
    """Build the native project, install the stubs on PATH and enter the
    project root; the caller commits the baseline and writes its report."""
    root = tmp_path / "game"
    _game(root)
    bin_dir = tmp_path / "bin"
    _stubs(bin_dir)
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(
        [str(bin_dir), os.environ.get("PATH", "")]))
    return root, bin_dir


def _ticket(requirement):
    return h.Ticket(version=1, id="NATV-100",
                    intent="The counter reports its running total",
                    components=["game.counter"], actions=["extend_behavior"],
                    requirements={requirement: "the counter change closes "
                                               "with linked native evidence"},
                    unknowns=[])


def _review(revision, ticket, requirement):
    return h.ReviewedDelta(
        version=1, revision=revision, ticket_digest=h.ticket_digest(ticket),
        rationale="Approve the native component change through the shared "
                  "scope, revision, review and evidence lifecycle",
        extra_paths=[], public_api={},
        intent_review=h.IntentReview(
            version=1, affected="Callers of the counter component",
            preserve="The counter keeps its reviewed public surface unless "
                     "this review approves the adapter's digest",
            incomplete="A surface change that skips this approval or a case "
                       "report the adapter never validated",
            example_requirement=requirement,
            example="The native case tests/test_natv_100.gd::case_one "
                    "resolves through the adapter's written case report "
                    "with no pytest in the target project"))


def test_routing_uses_the_same_ownership_as_the_catalog(tmp_path, monkeypatch):
    """REQ-REPAIR-ROUTE: a Godot-only project routes and compiles through the
    catalog's ownership conventions — no tach.toml to open, no vendored
    scripts to find — and an unapproved native surface change still promotes
    on the actual-diff recheck."""
    root, bin_dir = _native_env(tmp_path, monkeypatch)
    _report(bin_dir, [{"id": "tests/test_natv_100.gd::case_one",
                       "status": "passed"}])
    _commit("baseline")
    base = h.clean_revision()
    assert h.profile(["src/counter.gd"]) == "STANDARD"
    assert h.profile(["src/counter.gd", "tests/test_natv_100.gd"]) == "STANDARD"
    assert h.profile(["src/counter.gd", "notes.md"]) == "FULL"
    assert h.profile(["stray.gd"]) == "FULL"
    ticket = _ticket("REQ-REPAIR-ROUTE")
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(SURFACE_CHANGE, encoding="utf-8")
    _commit("surface candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR-ROUTE": ["tests/test_natv_100.gd::case_one"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert any("Unapproved public interface change in src/counter.gd" in problem
               for problem in result["problems"])
    result = h.recheck(base)
    assert result["choice"] == "FULL", result
    assert result["reason"] == "Public interface changed: src/counter.gd"
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"game.counter" = "src/counter.gd"\n'
        '"game.other" = "src/other.gd"\n\n'
        '[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n')
    (root / "src" / "other.gd").write_text("extends Node\n", encoding="utf-8")
    _commit("second component")
    second = ticket.model_copy(update={"id": "NATV-101",
                                       "components": ["game.counter",
                                                      "game.other"]})
    with pytest.raises(ValueError,
                       match="FULL-routed work requires the architect's reviewed challenge"):
        h.compile_ticket(second)


def test_adapter_scripts_resolve_from_the_installation(tmp_path, monkeypatch):
    """REQ-REPAIR-PATHS: the registered script rows point at the Archforge
    installation, so verification passes in an attempt checkout that never
    contained the adapter or documentation scripts."""
    commands = h.check_commands(Path("report.xml"))
    assert commands["doc_gates"] == [sys.executable,
                                     str(h.INSTALL / "scripts" / "doc_catalog.py"),
                                     "check", "."]
    assert commands["godot_boundaries"] == [sys.executable,
                                            str(h.INSTALL / "scripts" / "godot_boundaries.py"),
                                            ".", "--policy", "godot.toml"]
    assert commands["gdlint"] == [sys.executable,
                                  str(h.INSTALL / "scripts" / "godot_check.py"), "lint", ".",
                                  "--policy", "godot.toml"]
    assert commands["godot_cases"] == [sys.executable,
                                       str(h.INSTALL / "scripts" / "godot_check.py"), "cases", ".",
                                       "--policy", "godot.toml", "--report",
                                       str(Path("report.xml").with_suffix(".cases.json"))]
    root, bin_dir = _native_env(tmp_path, monkeypatch)
    _report(bin_dir, [{"id": "tests/test_natv_100.gd::case_one",
                       "status": "passed"}])
    _commit("baseline")
    ticket = _ticket("REQ-REPAIR-PATHS")
    compiled = h.compile_ticket(ticket, _review(h.clean_revision(), ticket,
                                                "REQ-REPAIR-PATHS"))
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    attempt = tmp_path / "attempt"
    h.git("clone", "-q", str(root), str(attempt))
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR-PATHS": ["tests/test_natv_100.gd::case_one"]})
    result = h.verify(compiled["contract"], attempt, receipt)
    assert result["passed"], result
    assert result["checks"]["gdlint"]["exit"] == 0
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert not (attempt / "scripts").exists()


def test_surface_fingerprints_complete_class_scope_declarations():
    """REQ-REPAIR-SURFACE: a parameter change inside a multiline signature
    flips the digest, a renamed function-local variable does not, and
    private members stay out of the fingerprint entirely."""
    signature = ("class_name GCounter\nextends Node\n"
                 "func add(\n\t\tn: int,\n\t\tm: int,\n) -> int:\n\treturn n + m\n")
    changed = signature.replace("m: int", "m: String")
    assert h.surface_digest("src/x.gd", signature) != h.surface_digest("src/x.gd", changed)
    local = "func add(n: int) -> int:\n\tvar acc := n\n\treturn acc\n"
    renamed = local.replace("acc", "tally")
    assert h.surface_digest("src/x.gd", local) == h.surface_digest("src/x.gd", renamed)
    assert (h.surface_digest("src/x.gd", "var total := 0\n")
            != h.surface_digest("src/x.gd", "var count := 0\n"))
    assert (h.surface_digest("src/x.gd", "func _ready() -> void:\n\tpass\n")
            == h.surface_digest("src/x.gd", "func _ready() -> void:\n\treturn\n"))


def test_rejected_report_observations_are_not_admitted(tmp_path, monkeypatch):
    """REQ-REPAIR-EVIDENCE: a case report the adapter rejects admits nothing,
    so it can neither satisfy a link nor establish a baseline defect, while
    failed cases from structurally valid reports stay visible."""
    root, bin_dir = _native_env(tmp_path, monkeypatch)
    _commit("baseline")
    ticket = _ticket("REQ-REPAIR-EVIDENCE")
    compiled = h.compile_ticket(ticket, _review(h.clean_revision(), ticket,
                                                "REQ-REPAIR-EVIDENCE"))
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR-EVIDENCE": ["tests/test_natv_100.gd::case_one"]})
    _report(bin_dir, [{"id": "tests/test_natv_100.gd::case_one", "status": "failed"},
                      {"id": 7}])
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "godot_cases failed" in result["problems"]
    assert "REQ-REPAIR-EVIDENCE lacks passing linked acceptance tests" in result["problems"]
    assert h.demonstrates_defect(result) is False
    _report(bin_dir, [{"id": "tests/test_natv_100.gd::case_one", "status": "failed"}])
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "REQ-REPAIR-EVIDENCE lacks passing linked acceptance tests" in result["problems"]
    assert h.demonstrates_defect(result) is True


def test_links_bind_to_the_acceptance_files_producer(tmp_path, monkeypatch):
    """REQ-REPAIR-OWNER: a native case report cannot satisfy a missing
    pytest case in a mixed project, and the linked pytest case itself can."""
    root = tmp_path / "mixed"
    _mixed(root)
    bin_dir = tmp_path / "bin"
    _stubs(bin_dir)
    _report(bin_dir, [{"id": "tests/test_mixd_100.py::test_missing",
                       "status": "passed"}])
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(
        [str(bin_dir), os.environ.get("PATH", "")]))
    h.run(sys.executable, str(h.INSTALL / "scripts" / "doc_catalog.py"),
          "render", ".")
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MIXD-100", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-MIX-A": "count counts the items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    assert compiled["task"]["acceptance_file"] == "tests/test_mixd_100.py"
    (root / "tests" / "test_mixd_100.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    missing = h.Receipt(version=1, requirement_test_links={
        "REQ-MIX-A": ["tests/test_mixd_100.py::test_missing"]})
    result = h.verify(compiled["contract"], root, missing)
    assert not result["passed"]
    assert "REQ-MIX-A lacks passing linked acceptance tests" in result["problems"]
    present = h.Receipt(version=1, requirement_test_links={
        "REQ-MIX-A": ["tests/test_mixd_100.py::test_present"]})
    result = h.verify(compiled["contract"], root, present)
    assert result["passed"], result


def test_unrelated_skips_do_not_fail_the_contract(tmp_path, monkeypatch):
    """REQ-REPAIR-SKIP: an unrelated skipped native case is accounted, never
    failed, so the contract still passes; a skipped case the receipt depends
    on still fails the requirement link."""
    root, bin_dir = _native_env(tmp_path, monkeypatch)
    _report(bin_dir, [{"id": "tests/test_natv_100.gd::case_one", "status": "passed"},
                      {"id": "tests/test_natv_100.gd::case_two", "status": "skipped"}])
    _commit("baseline")
    ticket = _ticket("REQ-REPAIR-SKIP")
    compiled = h.compile_ticket(ticket, _review(h.clean_revision(), ticket,
                                                "REQ-REPAIR-SKIP"))
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR-SKIP": ["tests/test_natv_100.gd::case_one"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert result["tests"]["tests/test_natv_100.gd::case_two"] is False
    assert "tests/test_natv_100.gd::case_two" in result["skipped"]
    _report(bin_dir, [{"id": "tests/test_natv_100.gd::case_one",
                       "status": "skipped"}])
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "REQ-REPAIR-SKIP lacks passing linked acceptance tests" in result["problems"]
    assert "tests/test_natv_100.gd::case_one" in result["skipped"]
