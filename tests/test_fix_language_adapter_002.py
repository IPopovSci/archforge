"""Acceptance tests for FIX-LANGUAGE-ADAPTER-002: the five findings from the
second external review round of the language-adapter boundary — the surface
fingerprint discarding inner-class members, static members and quoted
defaults (REQ-REPAIR2-SURFACE), the bounded engineer path unable to edit the
native files it routes (REQ-REPAIR2-EDIT), routing and the catalog
disagreeing on component ownership (REQ-REPAIR2-OWNED), shared test
configuration under tests/ routing as routine work (REQ-REPAIR2-TESTCFG)
and the generated catalog hard-coding the Python acceptance suffix
(REQ-REPAIR2-CATALOG)."""
import json
import os

import pytest

import harness as h

COUNTER = ("class_name GCounter\n"
           "extends Node\n"
           "\n"
           "var total := 0\n"
           "\n"
           "func add(n: int) -> int:\n"
           "\ttotal += n\n"
           "\treturn n\n")

COUNTER_FIXED = COUNTER.replace("return n", "return total")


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


def test_inner_class_and_quoted_surface_changes_flip_the_digest():
    """REQ-REPAIR2-SURFACE: the GDScript fingerprint covers what the language
    declares at class scope — an inner-class method's parameter change, a
    renamed public static var and a changed quoted default each flip the
    digest, while a function-local rename stays invisible, the round-1
    multiline-signature case still flips and private members stay out."""
    inner = ("class_name G\nextends Node\n"
             "class Inner:\n\tfunc greet(n: int) -> void:\n\t\tpass\n")
    changed = inner.replace("n: int", "n: String")
    assert h.surface_digest("src/x.gd", inner) != h.surface_digest("src/x.gd", changed)
    static = "var base := 1\nstatic var speed := 10\n"
    assert h.surface_digest("src/x.gd", static) != h.surface_digest(
        "src/x.gd", static.replace("speed", "max_speed"))
    quoted = 'var color := "#red"\n'
    assert h.surface_digest("src/x.gd", quoted) != h.surface_digest(
        "src/x.gd", quoted.replace("#red", "#blue"))
    local = "func add(n: int) -> int:\n\tvar acc := n\n\treturn acc\n"
    assert h.surface_digest("src/x.gd", local) == h.surface_digest(
        "src/x.gd", local.replace("acc", "tally"))
    signature = "func add(\n\t\tn: int,\n\t\tm: int,\n) -> int:\n\treturn n + m\n"
    assert h.surface_digest("src/x.gd", signature) != h.surface_digest(
        "src/x.gd", signature.replace("m: int", "m: String"))
    assert (h.surface_digest("src/x.gd", "func _ready() -> void:\n\tpass\n")
            == h.surface_digest("src/x.gd", "func _ready() -> void:\n\treturn\n"))


def test_native_files_edit_through_the_bounded_engineer_path(tmp_path, monkeypatch):
    """REQ-REPAIR2-EDIT: an owned native file routed STANDARD edits through
    the bounded --edit-file path in a clean linked worktree — ownership
    resolved through the shared convention resolver, the surface comparison
    dispatched by extension and the checks drawn from the project's own
    conventions — and a proposed native signature change is still rejected
    as requiring FULL review."""
    _native_env(tmp_path, monkeypatch)
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt"), "HEAD")
    from scripts import codex_role as roles
    fixed = COUNTER_FIXED

    def fake_invoke(role, task, prompt, *, worktree=None, write=False, schema=None):
        folder = tmp_path / "roles" / "r"
        folder.mkdir(parents=True, exist_ok=True)
        receipt = folder / "receipt.json"
        receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": fixed}),
                {"thread_id": "test-thread", "receipt": str(receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke)
    record = roles._edit_file("NATV-300", "fix the return", tmp_path / "wt",
                              "src/counter.gd")
    assert record["passed"] is True
    assert record["checks"]["gdlint"]["exit"] == 0
    assert record["checks"]["godot_boundaries"]["exit"] == 0
    assert "tach" not in record["checks"]
    assert record["changed"] == ["src/counter.gd"]
    with pytest.raises(ValueError,
                       match="Proposed public interface change requires FULL review"):
        roles._validate_edit("src/counter.gd", COUNTER,
                             COUNTER + "\nfunc reset() -> void:\n\ttotal = 0\n")


def test_routing_and_catalog_agree_on_component_ownership(tmp_path, monkeypatch):
    """REQ-REPAIR2-OWNED: routing applies the catalog's module-path
    validation to convention components — a valid row routes STANDARD
    exactly as before, a component mapped outside its declared module path
    is unowned and routes FULL, and compilation still refuses the invalid
    row until the policy is corrected."""
    root = tmp_path / "game"
    _game(root)
    (root / "outside.gd").write_text("extends Node\n", encoding="utf-8")
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"game.counter" = "src/counter.gd"\n'
        '"game.stray" = "outside.gd"\n\n'
        '[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n',
        encoding="utf-8")
    monkeypatch.chdir(root)
    _commit("stray component")
    assert h.profile(["src/counter.gd"]) == "STANDARD"
    assert h.profile(["outside.gd"]) == "FULL"
    with pytest.raises(ValueError):
        h.catalog()
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"game.counter" = "src/counter.gd"\n\n'
        '[cases]\ncommand = ["gdselftest", "--report", "{report}"]\n',
        encoding="utf-8")
    _commit("valid components")
    assert h.catalog().modules["game.counter"] == "src/counter.gd"


def test_shared_test_configuration_routes_full(tmp_path, monkeypatch):
    """REQ-REPAIR2-TESTCFG: shared test configuration under tests/ steers
    collection and routes FULL, while test source files of every managed
    language stay on the routine path; a malformed root policy is never a
    crash — its rows simply leave the ownership map."""
    root = _native_env(tmp_path, monkeypatch)[0]
    assert h.profile(["src/counter.gd", "tests/pytest.ini"]) == "FULL"
    assert h.profile(["src/counter.gd", "tests/test_natv_100.gd"]) == "STANDARD"
    assert h.profile(["src/counter.gd", "tests/data.txt"]) == "FULL"
    # A policy the router cannot read is unowned, never a crash: the Tach
    # rows vanish from the ownership map, so the file only a Tach policy
    # owned now routes FULL, while the valid convention policy keeps its
    # component on the routine path — compilation remains the gate that
    # refuses the malformed policy itself.
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
    (root / "tach.toml").write_text("not = valid\n", encoding="utf-8")
    assert h.profile(["items.py"]) == "FULL"
    assert h.profile(["src/counter.gd"]) == "STANDARD"


def test_native_ticket_coverage_uses_the_native_acceptance_file(tmp_path):
    """REQ-REPAIR2-CATALOG: the generated catalog derives a ticket's
    acceptance file per language through the compiler's own component
    derivation — a ticket verified against a native .gd case file shows that
    file and counts as covered, and a ticket with no acceptance file stays
    open with the Python-derived name."""
    root = tmp_path / "mixed"
    root.mkdir()
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n',
        encoding="utf-8")
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tickets").mkdir()
    (root / "src").mkdir()
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"game.counter" = "src/counter.gd"\n', encoding="utf-8")
    (root / "src" / "counter.gd").write_text("extends Node\n", encoding="utf-8")
    (root / "tests" / "test_natv_200.gd").write_text("extends SceneTree\n",
                                                     encoding="utf-8")
    (root / "tickets" / "NATV-200.json").write_text(json.dumps({
        "version": 1, "id": "NATV-200", "intent": "x",
        "components": ["game.counter"],
        "actions": ["extend_behavior"], "requirements": {"REQ-A": "a"},
        "unknowns": []}), encoding="utf-8")
    from scripts import doc_catalog as dc
    data = dc.build(root)
    row = next(t for t in data["tickets"] if t["id"] == "NATV-200")
    assert row["acceptance"] == "tests/test_natv_200.gd"
    assert row["open"] is False
    (root / "tickets" / "NATV-201.json").write_text(json.dumps({
        "version": 1, "id": "NATV-201", "intent": "x", "components": ["items"],
        "actions": ["extend_behavior"], "requirements": {"REQ-B": "b"},
        "unknowns": []}), encoding="utf-8")
    data = dc.build(root)
    row = next(t for t in data["tickets"] if t["id"] == "NATV-201")
    assert row["open"] is True
    assert row["acceptance"] == "tests/test_natv_201.py"
