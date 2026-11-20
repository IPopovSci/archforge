"""Acceptance tests for FIX-LANGUAGE-ADAPTER-005: the repair contract for the
six recovered round-4 findings the round-5 review re-confirmed — a standalone
annotation line digesting as a free block so moving `@export` between members
leaves the surface unchanged (REQ-REPAIR5-ANNOTATE), bracket counting inside
string literals ending a multiline signature early (REQ-REPAIR5-BRACKET),
test-declared class names vanishing from the boundary lookup (REQ-REPAIR5-TESTREF),
ASCII-only identifier matching (REQ-REPAIR5-UNICODE), routing blessing a subset
of a type-malformed convention policy (REQ-REPAIR5-ROUTE) and the vendored
catalog dying on its module-level compiler dependency (REQ-REPAIR5-CATALOG)."""
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import harness as h

REPO = Path(__file__).resolve().parents[1]


def test_annotations_bind_to_the_member_they_decorate():
    """REQ-REPAIR5-ANNOTATE: a standalone annotation line binds to the next
    declaration it decorates — moving an `@export` between two properties
    flips the digest, and deleting it flips too, while an annotation moving
    together with its member between inner classes and a single-line
    annotation keep their current behavior."""
    before = "@export\nvar health := 100\nvar armor := 50\n"
    after = "var health := 100\n@export\nvar armor := 50\n"
    assert h.surface_digest("src/x.gd", before) != h.surface_digest("src/x.gd", after)
    annotated = "@export\nvar shield := 1\n"
    bare = "var shield := 1\n"
    assert h.surface_digest("src/x.gd", annotated) != h.surface_digest("src/x.gd", bare)
    single = h.surface_digest("src/x.gd", "@export var shield := 1\n")
    assert single != h.surface_digest("src/x.gd", bare)
    # An annotation moving TOGETHER with its member between inner classes
    # still flips: the owner prefix travels with the block.
    reader_owner = ("class_name Doc\n"
                    "extends Node\n"
                    "class Reader:\n"
                    "\t@export\n"
                    "\tvar v := 1\n"
                    "class Writer:\n"
                    "\tpass\n")
    writer_owner = ("class_name Doc\n"
                    "extends Node\n"
                    "class Reader:\n"
                    "\tpass\n"
                    "class Writer:\n"
                    "\t@export\n"
                    "\tvar v := 1\n")
    assert h.surface_digest("src/x.gd", reader_owner) != h.surface_digest(
        "src/x.gd", writer_owner)


def test_string_defaults_do_not_end_multiline_signatures():
    """REQ-REPAIR5-BRACKET: bracket counting ignores string literals — a
    parameter default containing ')' no longer closes a multiline signature,
    so the surviving parameter change still flips the digest, while ordinary
    multiline signatures, function-local renames and quoted string content
    keep their previous behavior."""
    int_default = 'func tune(\n\tname: String = ")",\n\tbase: int,\n) -> void:\n\tpass\n'
    float_default = int_default.replace("base: int", "base: float")
    assert h.surface_digest("src/x.gd", int_default) != h.surface_digest(
        "src/x.gd", float_default)
    ordinary = "func add(\n\tn: int,\n\tm: int,\n) -> int:\n\treturn n + m\n"
    changed = ordinary.replace("m: int", "m: String")
    assert h.surface_digest("src/x.gd", ordinary) != h.surface_digest(
        "src/x.gd", changed)
    local = "func add(n: int) -> int:\n\tvar acc := n\n\treturn acc\n"
    renamed = local.replace("acc", "tally")
    assert h.surface_digest("src/x.gd", local) == h.surface_digest(
        "src/x.gd", renamed)
    red = 'var color := "#red"\n'
    blue = 'var color := "#blue"\n'
    assert h.surface_digest("src/x.gd", red) != h.surface_digest("src/x.gd", blue)
    paren = 'func draw(\n\tsize: int,\n\tlabel: String = "(",\n) -> void:\n\tpass\n'
    extended = ('func draw(\n\tsize: int,\n\tlabel: String = "(",\n'
                '\tcolor: String = "#fff",\n) -> void:\n\tpass\n')
    assert h.surface_digest("src/x.gd", paren) != h.surface_digest(
        "src/x.gd", extended)


def test_production_references_to_test_classes_fail(tmp_path):
    """REQ-REPAIR5-TESTREF: test-declared class names stay resolvable
    boundary targets — a production reference to a class only a test
    declares is a real coupling and fails exactly like loading the same
    class by its res://tests/ path — while a harness-derived acceptance case
    file declaring no class_name keeps the boundary check empty."""
    from scripts import godot_boundaries as gb

    def project(root):
        root.mkdir(parents=True, exist_ok=True)
        (root / "src").mkdir()
        (root / "tests").mkdir()
        (root / "godot.toml").write_text(
            '[[modules]]\npath = "src"\ndepends_on = []\n\n'
            '[[modules]]\npath = "tests"\ndepends_on = ["src"]\n',
            encoding="utf-8")
        (root / "tests" / "clock_test.gd").write_text(
            "class_name TestOnlyClock\nextends Node\n",
            encoding="utf-8")

    root = tmp_path / "game"
    project(root)
    (root / "src" / "game.gd").write_text(
        "extends Node\n\nfunc tick() -> void:\n\tvar clock := TestOnlyClock.new()\n",
        encoding="utf-8")
    policy = tomllib.loads((root / "godot.toml").read_text(encoding="utf-8"))
    problems = gb.check(root, policy)
    assert any(p.startswith("src/game.gd:") for p in problems)
    clean = tmp_path / "control"
    project(clean)
    (clean / "src" / "game.gd").write_text(
        "extends Node\n\nfunc tick() -> void:\n\tpass\n",
        encoding="utf-8")
    policy = tomllib.loads((clean / "godot.toml").read_text(encoding="utf-8"))
    assert gb.check(clean, policy) == []
    case = tmp_path / "acceptance"
    project(case)
    (case / "src" / "game.gd").write_text("extends Node\n", encoding="utf-8")
    (case / "tests" / "test_natv_100.gd").write_text(
        "extends SceneTree\n\n"
        "# case_one: the harness derives this acceptance file itself\n"
        "func _case_one() -> void:\n\tassert(true)\n",
        encoding="utf-8")
    policy = tomllib.loads((case / "godot.toml").read_text(encoding="utf-8"))
    assert gb.check(case, policy) == []


def test_unicode_identifiers_fingerprint_and_track(tmp_path):
    """REQ-REPAIR5-UNICODE: Unicode identifiers are first-class — a Unicode
    class name digests without error, its parameter changes flip the digest
    while function-local renames stay invisible, and a Unicode class_name
    declared in one module is tracked and reported when referenced undeclared
    from another."""
    from scripts import godot_boundaries as gb

    base = h.surface_digest(
        "src/x.gd", "class 计数器:\n\tfunc add(n: int) -> int:\n\treturn n\n")
    typed = h.surface_digest(
        "src/x.gd", "class 计数器:\n\tfunc add(n: String) -> int:\n\treturn n\n")
    local = h.surface_digest(
        "src/x.gd", "class 计数器:\n\tfunc add(n: int) -> int:\n\treturn m\n")
    assert base != typed
    assert base == local
    root = tmp_path / "unicode"
    (root / "src").mkdir(parents=True)
    (root / "app").mkdir()
    (root / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[[modules]]\npath = "app"\ndepends_on = []\n',
        encoding="utf-8")
    (root / "src" / "counter.gd").write_text(
        "class_name 计数器\nextends Node\n", encoding="utf-8")
    (root / "app" / "game.gd").write_text(
        "extends Node\n\nfunc tick() -> void:\n\tvar clock := 计数器.new()\n",
        encoding="utf-8")
    policy = tomllib.loads((root / "godot.toml").read_text(encoding="utf-8"))
    problems = gb.check(root, policy)
    assert any(p.startswith("app/game.gd:") for p in problems)


def test_routing_agrees_on_malformed_module_rows(tmp_path, monkeypatch):
    """REQ-REPAIR5-ROUTE: routing refuses a whole type-malformed convention
    policy — the poisoned policy contributes nothing, so both its components
    route FULL and the compiler still refuses with ValueError — while a
    clean policy keeps routing its owned component STANDARD."""
    poisoned = tmp_path / "poison"
    (poisoned / "src").mkdir(parents=True)
    (poisoned / "123").mkdir()
    (poisoned / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[[modules]]\npath = 123\n\n'
        '[components]\n"game.counter" = "123/counter.gd"\n'
        '"src.counter" = "src/counter.gd"\n',
        encoding="utf-8")
    (poisoned / "123" / "counter.gd").write_text("extends Node\n",
                                                 encoding="utf-8")
    (poisoned / "src" / "counter.gd").write_text("extends Node\n",
                                                 encoding="utf-8")
    monkeypatch.chdir(poisoned)
    assert h.profile(["123/counter.gd"]) == "FULL"
    assert h.profile(["src/counter.gd"]) == "FULL"
    with pytest.raises(ValueError):
        h._native_components()
    clean = tmp_path / "clean"
    (clean / "src").mkdir(parents=True)
    (clean / "godot.toml").write_text(
        '[[modules]]\npath = "src"\ndepends_on = []\n\n'
        '[components]\n"src.counter" = "src/counter.gd"\n',
        encoding="utf-8")
    (clean / "src" / "counter.gd").write_text("extends Node\n", encoding="utf-8")
    monkeypatch.chdir(clean)
    assert h.profile(["src/counter.gd"]) == "STANDARD"


def test_vendored_catalog_renders_without_compiler_dependencies(tmp_path):
    """REQ-REPAIR5-CATALOG: a copy of scripts/doc_catalog.py vendored into a
    dependency-free project starts and renders through its fallback — even
    with site-packages hidden, so neither pydantic nor the compiler is
    importable — exactly as before the language-adapter rounds."""
    root = tmp_path / "vendored"
    (root / "tests").mkdir(parents=True)
    (root / "tickets").mkdir()
    (root / "tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n',
        encoding="utf-8")
    (root / "items.py").write_text("def count(items): return len(items)\n",
                                   encoding="utf-8")
    (root / "tickets" / "NATV-600.json").write_text(json.dumps({
        "version": 1, "id": "NATV-600", "intent": "count the items",
        "components": ["items"], "actions": ["extend_behavior"],
        "requirements": {"REQ-A": "counting works"}, "unknowns": []}),
        encoding="utf-8")
    vendored = root / "doc_catalog.py"
    shutil.copyfile(REPO / "scripts" / "doc_catalog.py", vendored)
    result = subprocess.run(
        [sys.executable, "-S", str(vendored), "render", str(root)],
        capture_output=True, timeout=300)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert (root / "docs" / "usage" / "catalog.md").is_file()
