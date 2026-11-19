"""Acceptance tests for FIX-LANGUAGE-ADAPTER-003: the fresh contract after the
prior language-adapter repair contract exhausted its two permitted repair
attempts and the third external review round rejected the boundary with five
findings — the surface digest sorting declarations without their owning class
and omitting enums entirely (REQ-REPAIR3-SURFACE), a mixed project approving a
native edit with only the Python checks (REQ-REPAIR3-EDIT), the GDScript
boundary check rejecting the acceptance files the harness itself derives
(REQ-REPAIR3-BOUNDARY), a metadata sidecar marking generated-catalog coverage
(REQ-REPAIR3-CATALOG) and type-malformed ownership policies still crashing
routing (REQ-REPAIR3-ROUTE)."""
import json
import os
import shutil
import tomllib
from pathlib import Path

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


def test_moved_members_and_renamed_enums_flip_the_digest():
    """REQ-REPAIR3-SURFACE: the fingerprint qualifies every declaration with
    its owning class, so moving a public member between inner classes flips
    the digest even though the declaration text is identical, and enums are
    declaration blocks too — a renamed named member flips it while a private
    enum stays out. The round-2 guards hold: an inner-class parameter change
    still flips and a function-local rename stays invisible."""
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
    assert h.surface_digest("src/x.gd", reader) != h.surface_digest("src/x.gd", moved)
    enum = "enum State {IDLE, RUN}\n"
    assert h.surface_digest("src/x.gd", enum) != h.surface_digest(
        "src/x.gd", enum.replace("IDLE", "OFF"))
    multiline = "enum State {\n\tIDLE,\n\tRUN,\n}\n"
    assert h.surface_digest("src/x.gd", multiline) != h.surface_digest(
        "src/x.gd", multiline.replace("IDLE", "OFF"))
    private = "enum _Hidden {A}\n"
    assert h.surface_digest("src/x.gd", private) == h.surface_digest(
        "src/x.gd", private.replace("A", "B"))
    inner = ("class_name G\nextends Node\n"
             "class Inner:\n\tfunc greet(n: int) -> void:\n\t\tpass\n")
    assert h.surface_digest("src/x.gd", inner) != h.surface_digest(
        "src/x.gd", inner.replace("n: int", "n: String"))
    local = "func add(n: int) -> int:\n\tvar acc := n\n\treturn acc\n"
    assert h.surface_digest("src/x.gd", local) == h.surface_digest(
        "src/x.gd", local.replace("acc", "tally"))


def test_mixed_projects_run_both_worlds_for_native_edits(tmp_path, monkeypatch):
    """REQ-REPAIR3-EDIT: a project carrying both policies composes the edit
    plan by convention exactly as a contract composes its default rows — a
    bounded native edit runs the Tach, pytest and Godot rows together, so it
    can never be approved with only the Python checks."""
    root = tmp_path / "mixed"
    _game(root)
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n',
        encoding="utf-8")
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
    (root / "tests" / "test_items.py").write_text(
        "def test_items():\n    assert True\n", encoding="utf-8")
    shutil.copyfile(REPO / "ruff.toml", root / "ruff.toml")
    bin_dir = tmp_path / "bin"
    _stubs(bin_dir)
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(
        [str(bin_dir), os.environ.get("PATH", "")]))
    _commit("baseline")
    h.git("worktree", "add", str(tmp_path / "wt"), "HEAD")
    from scripts import codex_role as roles

    def fake_invoke(role, task, prompt, *, worktree=None, write=False, schema=None):
        folder = tmp_path / "roles" / "r"
        folder.mkdir(parents=True, exist_ok=True)
        receipt = folder / "receipt.json"
        receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": COUNTER_FIXED}),
                {"thread_id": "test-thread", "receipt": str(receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke)
    record = roles._edit_file("MIXE-400", "fix the return", tmp_path / "wt",
                              "src/counter.gd")
    assert record["passed"] is True
    assert set(record["checks"]) == {"tach", "pytest",
                                     "godot_boundaries", "gdlint"}
    assert record["checks"]["gdlint"]["exit"] == 0
    assert record["checks"]["godot_boundaries"]["exit"] == 0


def test_routine_edits_pass_after_a_verified_acceptance_file(tmp_path, monkeypatch):
    """REQ-REPAIR3-BOUNDARY: acceptance case files the harness derives live
    under tests/ and are evidence, not project source — the boundary check
    exempts them, so a project's first verified ticket does not make every
    later routine edit fail its own boundary check."""
    root = _native_env(tmp_path, monkeypatch)[0]
    _commit("baseline")
    (root / "tests" / "test_natv_100.gd").write_text(CASE_SOURCE, encoding="utf-8")
    _commit("acceptance case")
    from scripts import godot_boundaries as gb
    policy = tomllib.loads((root / "godot.toml").read_text(encoding="utf-8"))
    assert gb.check(root, policy) == []
    h.git("worktree", "add", str(tmp_path / "wt"), "HEAD")
    from scripts import codex_role as roles

    def fake_invoke(role, task, prompt, *, worktree=None, write=False, schema=None):
        folder = tmp_path / "roles" / "r"
        folder.mkdir(parents=True, exist_ok=True)
        receipt = folder / "receipt.json"
        receipt.write_text("{}", encoding="utf-8")
        return (json.dumps({"source": COUNTER_FIXED}),
                {"thread_id": "test-thread", "receipt": str(receipt)})

    monkeypatch.setattr(roles, "invoke", fake_invoke)
    record = roles._edit_file("NATV-400", "fix the return", tmp_path / "wt",
                              "src/counter.gd")
    assert record["passed"] is True
    assert record["checks"]["godot_boundaries"]["exit"] == 0


def test_coverage_requires_the_exact_acceptance_file(tmp_path):
    """REQ-REPAIR3-CATALOG: the catalog checks the exact acceptance path the
    compiler derives from the ticket's components — a .uid sidecar neither
    marks the ticket covered nor is named as its acceptance file, for native
    and Python tickets alike."""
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
    (root / "tests" / "test_natv_500.gd.uid").write_text("uid://one",
                                                         encoding="utf-8")
    (root / "tests" / "test_natv_501.py.uid").write_text("uid://two",
                                                         encoding="utf-8")
    for ticket_id, component in (("NATV-500", "game.counter"),
                                 ("NATV-501", "items")):
        (root / "tickets" / f"{ticket_id}.json").write_text(json.dumps({
            "version": 1, "id": ticket_id, "intent": "x",
            "components": [component], "actions": ["extend_behavior"],
            "requirements": {"REQ-A": "a"}, "unknowns": []}), encoding="utf-8")
    from scripts import doc_catalog as dc
    row = next(t for t in dc.build(root)["tickets"] if t["id"] == "NATV-500")
    assert row["open"] is True
    assert row["acceptance"] == "tests/test_natv_500.gd"
    (root / "tests" / "test_natv_500.gd").write_text("extends SceneTree\n",
                                                     encoding="utf-8")
    row = next(t for t in dc.build(root)["tickets"] if t["id"] == "NATV-500")
    assert row["open"] is False
    assert row["acceptance"] == "tests/test_natv_500.gd"
    row = next(t for t in dc.build(root)["tickets"] if t["id"] == "NATV-501")
    assert row["open"] is True
    assert row["acceptance"] == "tests/test_natv_501.py"
    (root / "tests" / "test_natv_501.py").write_text(
        "def test_count(): assert True\n", encoding="utf-8")
    row = next(t for t in dc.build(root)["tickets"] if t["id"] == "NATV-501")
    assert row["open"] is False
    assert row["acceptance"] == "tests/test_natv_501.py"


def test_malformed_policies_route_full_without_crashing(tmp_path, monkeypatch):
    """REQ-REPAIR3-ROUTE: a components table that is not a table and a
    numeric Tach module path each leave their policy's sources unowned and
    route FULL — routing never crashes on a type the policy parser did not
    expect, and compilation remains the gate that refuses the policy."""
    root = _native_env(tmp_path, monkeypatch)[0]
    (root / "godot.toml").write_text(
        'components = []\n\n[[modules]]\npath = "src"\ndepends_on = []\n',
        encoding="utf-8")
    assert h.profile(["src/counter.gd"]) == "FULL"
    py_root = tmp_path / "pyproj"
    py_root.mkdir()
    (py_root / "tach.toml").write_text('[[modules]]\npath = 5\ndepends_on = []\n',
                                       encoding="utf-8")
    (py_root / "items.py").write_text("def count(items): return len(items)\n",
                                      encoding="utf-8")
    monkeypatch.chdir(py_root)
    assert h.profile(["items.py"]) == "FULL"
