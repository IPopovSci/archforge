"""Acceptance tests for FIX-LANGUAGE-ADAPTER-007: the seven findings of the
external round-6 review — standalone annotations unbinding across comments,
blank lines and multiline or parenthesized arguments while exported
private-named properties vanish from the surface (REQ-REPAIR7-ANNOTATE), the
piped surface adapter decoding stdin with the host's console encoding so
Unicode class ownership collapses (REQ-REPAIR7-UTF8), load() conflated with
preload() relative resolution (REQ-REPAIR7-LOADROOT), an explicitly declared
pytest row riding the empty-suite exemption (REQ-REPAIR7-EXPLICITPYTEST), the
explicit-check marker inherited from the calling environment
(REQ-REPAIR7-MARKER), comment text surviving the marker-only stripper as
class references and backslash-Unicode escapes staying literal in quoted
paths (REQ-REPAIR7-COMMENTS), and a type-malformed [components] value
letting routing bless a policy the catalog refuses (REQ-REPAIR7-COMPONENTS)."""
import json
import os
import shutil
import subprocess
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
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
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


def test_annotations_bind_across_comments_whitespace_and_arguments():
    """REQ-REPAIR7-ANNOTATE: a standalone annotation binds to the member it
    decorates across every Godot-valid form — comments, blank lines and
    multiline or parenthesized arguments do not break the run — an explicitly
    exported private-named property stays in the public surface while an
    unannotated one stays invisible, and the landed FIX-005 annotation
    outcomes keep holding."""
    # Repro — a comment between the annotation and its member no longer
    # breaks the run: the moved annotation flips the digest.
    comment_first = "@export\n# note\nvar health := 100\nvar armor := 50\n"
    comment_moved = "var health := 100\n@export\n# note\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", comment_first)
            != h.surface_digest("src/x.gd", comment_moved))
    # Repro — a blank line binds too: Godot decorates across blank lines,
    # superseding the landed "a blank line breaks the decorator run" rule.
    blank_first = "@export\n\nvar health := 100\nvar armor := 50\n"
    blank_moved = "var health := 100\n\n@export\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", blank_first)
            != h.surface_digest("src/x.gd", blank_moved))
    # Repro — a multiline annotation's arguments collect until its
    # brackets close.
    range_first = ("@export_range(\n\t1, 10\n)\n"
                   "var health := 100\nvar armor := 50\n")
    range_moved = ("var health := 100\n"
                   "@export_range(\n\t1, 10\n)\nvar armor := 50\n")
    assert (h.surface_digest("src/x.gd", range_first)
            != h.surface_digest("src/x.gd", range_moved))
    # Repro — parenthesized arguments whose strings contain brackets do not
    # break the annotation run: bracket counting ignores quoted brackets.
    enum_first = ('@export_enum("Small (S)", "Large (L)")\n'
                  "var health := 100\nvar armor := 50\n")
    enum_moved = ('var health := 100\n'
                  '@export_enum("Small (S)", "Large (L)")\nvar armor := 50\n')
    assert (h.surface_digest("src/x.gd", enum_first)
            != h.surface_digest("src/x.gd", enum_moved))
    # Repro — an explicitly exported private-named property stays in the
    # surface (the Inspector shows it); an unannotated private member stays
    # invisible, its digest equal to the empty source's.
    exported_private = "@export\nvar _speed: int = 1\n"
    bare_private = "var _speed: int = 1\n"
    assert (h.surface_digest("src/x.gd", exported_private)
            != h.surface_digest("src/x.gd", bare_private))
    assert (h.surface_digest("src/x.gd", bare_private)
            == h.surface_digest("src/x.gd", ""))
    # Regression guards — the landed FIX-005 forms keep their outcomes: the
    # adjacent-annotation move flips, the deleted annotation flips, an
    # annotation moving together with its member between inner classes
    # flips, and a single-line annotated declaration differs from bare.
    adjacent_first = "@export\nvar health := 100\nvar armor := 50\n"
    adjacent_moved = "var health := 100\n@export\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", adjacent_first)
            != h.surface_digest("src/x.gd", adjacent_moved))
    assert (h.surface_digest("src/x.gd", "@export\nvar shield := 1\n")
            != h.surface_digest("src/x.gd", "var shield := 1\n"))
    reader_annotated = ("class_name Doc\nextends Node\n"
                        "class Reader:\n"
                        "\t@export\n"
                        "\tvar value := 1\n"
                        "class Writer:\n"
                        "\tpass\n")
    writer_annotated = ("class_name Doc\nextends Node\n"
                        "class Reader:\n"
                        "\tpass\n"
                        "class Writer:\n"
                        "\t@export\n"
                        "\tvar value := 1\n")
    assert (h.surface_digest("src/x.gd", reader_annotated)
            != h.surface_digest("src/x.gd", writer_annotated))
    assert (h.surface_digest("src/x.gd", "@export var shield := 1\n")
            != h.surface_digest("src/x.gd", "var shield := 1\n"))


def test_piped_surface_source_is_decoded_as_utf8(tmp_path):
    """REQ-REPAIR7-UTF8: the piped surface adapter decodes its stdin as
    UTF-8 explicitly, so two sources differing only in which Unicode-named
    inner class holds a member produce different digests through the public
    api-digest CLI even under a non-UTF-8 host console encoding, and the
    file-based path keeps differing as it already does."""
    variant_a = ("class_name Doc\n"
                 "extends Node\n"
                 "class 计数器甲:\n"
                 "\tfunc value() -> int:\n"
                 "\t\treturn 1\n"
                 "class 计数器乙:\n"
                 "\tpass\n")
    variant_b = ("class_name Doc\n"
                 "extends Node\n"
                 "class 计数器甲:\n"
                 "\tpass\n"
                 "class 计数器乙:\n"
                 "\tfunc value() -> int:\n"
                 "\t\treturn 1\n")
    file_a = tmp_path / "counter_a.gd"
    file_b = tmp_path / "counter_b.gd"
    file_a.write_text(variant_a, encoding="utf-8")
    file_b.write_text(variant_b, encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "cp1251"}

    def piped_digest(path):
        result = subprocess.run(
            [sys.executable, str(h.INSTALL / "harness.py"), "api-digest",
             str(path)], capture_output=True, encoding="utf-8",
            errors="replace", timeout=60, check=True, env=env)
        return result.stdout.strip()

    # Repro — the piped digests differ: ownership survives the console
    # encoding because the adapter decodes stdin as UTF-8 itself.
    assert piped_digest(file_a) != piped_digest(file_b)

    # Control — the file-based path differs as it already did: the adapter
    # reads files as UTF-8 regardless of the console.
    def file_digest(path):
        result = subprocess.run(
            [sys.executable, str(h.INSTALL / "scripts" / "godot_check.py"),
             "surface", str(path)], capture_output=True, encoding="utf-8",
            errors="replace", timeout=60, check=True, env=env)
        return result.stdout.strip()

    assert file_digest(file_a) != file_digest(file_b)


def test_load_resolves_from_project_root_and_preload_from_script_dir(tmp_path):
    """REQ-REPAIR7-LOADROOT: relative path resolution follows the operation —
    load() resolves against the project root exactly like an implicit
    res://, so an undeclared dependency on a root file fails where preload()
    of the same sibling stays clean, while every res:// behavior landed in
    FIX-006 keeps its outcome."""
    from scripts import godot_boundaries as gb

    def policy(depends):
        return {"modules": [{"path": "src", "depends_on": depends},
                            {"path": "helper.gd", "depends_on": []}]}

    def build(root, source, declared=False, root_helper=True):
        (root / "src").mkdir(parents=True, exist_ok=True)
        deps = '["helper.gd"]' if declared else "[]"
        (root / "godot.toml").write_text(
            f'[[modules]]\npath = "src"\ndepends_on = {deps}\n\n'
            '[[modules]]\npath = "helper.gd"\ndepends_on = []\n',
            encoding="utf-8")
        if root_helper:
            (root / "helper.gd").write_text("extends Node\n", encoding="utf-8")
        (root / "src" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")

    # Repro — load("helper.gd") reads the ROOT file, Godot's runtime
    # loader's project-root resolution: the undeclared root module fails.
    load_root = tmp_path / "load_root"
    build(load_root, 'func go():\n\tvar s = load("helper.gd")\n\treturn s\n')
    problems = gb.check(load_root, policy([]))
    assert any("from module 'helper.gd'" in problem for problem in problems)

    # Repro control — preload("helper.gd") reads the sibling, correct for
    # preload's script-directory resolution: no problems.
    preload_sibling = tmp_path / "preload_sibling"
    build(preload_sibling, "const S = preload('helper.gd')\n")
    assert gb.check(preload_sibling, policy([])) == []

    # Control — declaring the root module in src's depends_on makes the
    # load project clean.
    load_declared = tmp_path / "load_declared"
    build(load_declared, 'func go():\n\tvar s = load("helper.gd")\n\treturn s\n',
          declared=True)
    assert gb.check(load_declared, policy(["helper.gd"])) == []

    # Controls — the landed FIX-006 outcomes keep their verdicts: a res://
    # load keeps its landed resolution (strip res://, unchanged by the verb
    # split), and a same-directory preload where only src/helper.gd exists
    # stays clean.
    res_load = tmp_path / "res_load"
    build(res_load, 'func go():\n\tvar s = load("res://helper.gd")\n\treturn s\n')
    problems = gb.check(res_load, policy([]))
    assert any("from module 'helper.gd'" in problem for problem in problems)
    same_dir = tmp_path / "same_dir"
    build(same_dir, "const S = preload('helper.gd')\n", root_helper=False)
    assert gb.check(same_dir, policy([])) == []


def test_explicitly_required_pytest_runs_tests(tmp_path, monkeypatch):
    """REQ-REPAIR7-EXPLICITPYTEST: a ticket-declared pytest row runs tests —
    verification fails when the suite collects nothing for a contract that
    explicitly requires pytest — while the default row keeps the
    empty-suite exemption and a declared row with collected, passing tests
    verifies at exit 0."""
    # Repro — a native ticket in a mixed project with no Python test files
    # declares pytest: the empty suite (exit 5) fails the verify.
    root = tmp_path / "xpyt_repro"
    _mixed(root, cases=True)
    bin_dir = _env(tmp_path, monkeypatch, root)
    _report(bin_dir, [{"id": "tests/test_xpyt_700.gd::case_one",
                       "status": "passed"}])
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="XPYT-700",
                      intent="The counter reports its running total",
                      components=["game.counter"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR7-EXPLICITPYTEST-A": "the "
                                    "counter change closes with linked "
                                    "native evidence"},
                      unknowns=[], checks=["pytest"])
    compiled = h.compile_ticket(ticket)
    assert compiled["task"]["acceptance_file"] == "tests/test_xpyt_700.gd"
    (root / "tests" / "test_xpyt_700.gd").write_text(CASE_SOURCE,
                                                     encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR7-EXPLICITPYTEST-A": ["tests/test_xpyt_700.gd::case_one"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert "pytest failed" in result["problems"]
    assert result["checks"]["pytest"]["exit"] == 5

    # Control A — the identical project and ticket WITHOUT declared checks
    # verifies: the default empty-suite exemption (landed Scenario A
    # behavior) holds.
    root = tmp_path / "xpyt_default"
    _mixed(root, cases=True)
    bin_dir = _env(tmp_path, monkeypatch, root)
    _report(bin_dir, [{"id": "tests/test_xpyt_701.gd::case_one",
                       "status": "passed"}])
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="XPYT-701",
                      intent="The counter reports its running total",
                      components=["game.counter"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR7-EXPLICITPYTEST-B": "the "
                                    "counter change closes with linked "
                                    "native evidence"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_xpyt_701.gd").write_text(CASE_SOURCE,
                                                     encoding="utf-8")
    (root / "src" / "counter.gd").write_text(COUNTER_FIXED, encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR7-EXPLICITPYTEST-B": ["tests/test_xpyt_701.gd::case_one"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["pytest"]["exit"] == 5

    # Control B — a Python ticket declaring pytest with a real passing
    # Python test file verifies at pytest exit 0.
    root = tmp_path / "xpyt_python"
    _mixed(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="XPYT-702", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR7-EXPLICITPYTEST-C": "count "
                                    "counts the items"},
                      unknowns=[], checks=["pytest"])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_xpyt_702.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR7-EXPLICITPYTEST-C": ["tests/test_xpyt_702.py::test_present"]})
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["pytest"]["exit"] == 0


def test_the_explicit_marker_is_not_inherited_from_callers(tmp_path,
                                                           monkeypatch):
    """REQ-REPAIR7-MARKER: the explicit-check marker is set per row from the
    current contract alone — an ARCHFORGE_EXPLICIT_CHECK value inherited
    from the calling environment cannot change an unmarked row's verdict —
    while a ticket-declared row still fails closed without its runner and
    with no ambient marker."""
    # Repro — a mixed project with a runnerless policy, a Python ticket with
    # no declared checks, and the marker set in the ambient environment:
    # the unmarked godot_cases row records its lenient OK and the contract
    # passes — the marker cannot leak into the default rows.
    root = tmp_path / "marker_repro"
    _mixed(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MARK-700", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR7-MARKER-A": "count counts "
                                    "the items"},
                      unknowns=[])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_mark_700.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR7-MARKER-A": ["tests/test_mark_700.py::test_present"]})
    monkeypatch.setenv("ARCHFORGE_EXPLICIT_CHECK", "1")
    result = h.verify(compiled["contract"], root, receipt)
    assert result["passed"], result
    assert result["checks"]["godot_cases"]["exit"] == 0
    assert ("no native case command declared"
            in result["checks"]["godot_cases"]["output"])

    # Control — a ticket declaring godot_cases explicitly still fails
    # closed without a runner, with NO ambient marker: the landed
    # FIX-006 fail-closed behavior holds.
    root = tmp_path / "marker_explicit"
    _mixed(root, cases=False)
    _env(tmp_path, monkeypatch, root)
    _render()
    _commit("baseline")
    ticket = h.Ticket(version=1, id="MARK-701", intent="items count",
                      components=["items"], actions=["extend_behavior"],
                      requirements={"REQ-REPAIR7-MARKER-B": "count counts "
                                    "the items"},
                      unknowns=[], checks=["godot_cases"])
    compiled = h.compile_ticket(ticket)
    (root / "tests" / "test_mark_701.py").write_text(
        "import items\n\n\ndef test_present():\n    assert items.count([1]) == 1\n",
        encoding="utf-8")
    _commit("candidate")
    receipt = h.Receipt(version=1, requirement_test_links={
        "REQ-REPAIR7-MARKER-B": ["tests/test_mark_701.py::test_present"]})
    monkeypatch.delenv("ARCHFORGE_EXPLICIT_CHECK", raising=False)
    result = h.verify(compiled["contract"], root, receipt)
    assert not result["passed"]
    assert result["checks"]["godot_cases"]["exit"] == 1
    assert "godot_cases failed" in result["problems"]


def test_comment_mentions_and_unicode_escapes_are_not_dependencies(tmp_path):
    """REQ-REPAIR7-COMMENTS: a class mentioned only in a comment — whole-line
    or trailing — is never a reference, and backslash-Unicode escapes in
    quoted paths decode to the file Godot actually loads, while genuine code
    references and genuinely missing scripts keep failing."""
    from scripts import godot_boundaries as gb

    policy = {"modules": [{"path": "src", "depends_on": []}]}

    def clock_project(root, source):
        (root / "src").mkdir(parents=True, exist_ok=True)
        (root / "tests").mkdir(parents=True, exist_ok=True)
        (root / "src" / "prod.gd").write_text(source, encoding="utf-8")
        (root / "tests" / "test_clock.gd").write_text(
            "class_name TestClock\nextends Node\n", encoding="utf-8")

    # Repro — the ONLY mentions of TestClock are a whole-line comment and a
    # trailing comment: no problems, even though the class is declared only
    # by a test file, which stays a resolvable target.
    commented = tmp_path / "commented"
    clock_project(commented,
                  "# TestClock ticks here\nvar t := 1 # TestClock again\n")
    assert gb.check(commented, policy) == []

    # Control — a genuine code reference still fails.
    referenced = tmp_path / "referenced"
    clock_project(referenced, "var clock := TestClock.new()\n")
    assert gb.check(referenced, policy)

    # Repro — the GDScript source carries the literal characters \u00e9
    # inside the quoted path; they decode to café.gd, which exists in the
    # same module: clean.
    escaped = tmp_path / "escaped"
    (escaped / "src").mkdir(parents=True)
    (escaped / "src" / "main.gd").write_text(
        'const s = preload("caf\\u00e9.gd")\n', encoding="utf-8")
    (escaped / "src" / "caf\u00e9.gd").write_text("extends Node\n",
                                                  encoding="utf-8")
    assert gb.check(escaped, policy) == []

    # Control — a genuinely missing escaped target still fails, naming the
    # DECODED path the loader would look for.
    missing = tmp_path / "missing"
    (missing / "src").mkdir(parents=True)
    (missing / "src" / "main.gd").write_text(
        'const s = preload("caf\\u00eb.gd")\n', encoding="utf-8")
    problems = gb.check(missing, policy)
    assert any("imports missing script src/caf\u00eb.gd" in problem
               for problem in problems)


def test_malformed_component_values_unown_the_whole_policy(tmp_path,
                                                          monkeypatch):
    """REQ-REPAIR7-COMPONENTS: routing and the catalog agree on
    type-malformed [components] rows — a non-string component value unowns
    the whole convention exactly as a malformed module row does, so every
    component of that policy routes FULL while the catalog refuses it — and
    a clean policy keeps routing its owned component STANDARD."""
    poisoned = tmp_path / "poison"
    (poisoned / "src").mkdir(parents=True)
    (poisoned / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"src.counter" = "src/counter.gd"\nmenu = 42\n',
        encoding="utf-8")
    (poisoned / "src" / "counter.gd").write_text("extends Node\n",
                                                 encoding="utf-8")
    monkeypatch.chdir(poisoned)
    assert h.profile(["src/counter.gd"]) == "FULL"
    with pytest.raises(ValueError):
        h._native_components()
    clean = tmp_path / "clean"
    (clean / "src").mkdir(parents=True)
    (clean / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"src.counter" = "src/counter.gd"\n', encoding="utf-8")
    (clean / "src" / "counter.gd").write_text("extends Node\n",
                                              encoding="utf-8")
    monkeypatch.chdir(clean)
    assert h.profile(["src/counter.gd"]) == "STANDARD"
