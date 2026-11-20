"""Acceptance tests for FIX-LANGUAGE-ADAPTER-008: the three code findings of
the external round-7 review — an inline-decorated declaration consumed as a
pending annotation, merged with the private member that follows and
discarded with it so a public rename verifies without approval
(REQ-REPAIR8-INLINE), a literal `.gd` requirement in SCRIPT_URL letting an
escaped spelling of the dot skip the dependency check entirely
(REQ-REPAIR8-DECODEFIRST), and Godot's six-digit capital-U escape and
UTF-16 surrogate pairs left literal or decoded to lone surrogates so an
existing astral-named script is reported missing (REQ-REPAIR8-ASTRAL)."""
import harness as h


def test_inline_decorated_declarations_are_their_own_members():
    """REQ-REPAIR8-INLINE: an inline-decorated declaration is its own member
    block, never a pending annotation — the reviewer's three-line script
    flips the digest when only the public name is renamed, the merged block
    is gone while both declarations carry their own blocks, a private-only
    rename stays invisible, an inline exported private stays in the
    surface, and every separate-line annotation binding landed in FIX-007
    keeps its outcome."""
    from scripts import godot_check

    # Repro — the reviewer's exact round-7 finding-1 script: renaming only
    # `health` to `armor` flips the digest.
    reviewer = ("extends Node\n"
                "@onready var health: int = 10\n"
                "var _cache: int\n")
    renamed = reviewer.replace("health", "armor")
    assert (h.surface_digest("src/x.gd", reviewer)
            != h.surface_digest("src/x.gd", renamed))
    # Repro — block level: the inline-decorated declaration and the private
    # member are their own blocks; the merged block is gone.
    blocks = godot_check._surface_blocks(reviewer)
    assert "@onready var health: int = 10" in blocks
    assert "var _cache: int" in blocks
    assert "@onready var health: int = 10 var _cache: int" not in blocks
    # Control — a private-only rename stays invisible: equal digests.
    assert (h.surface_digest("src/x.gd", reviewer)
            == h.surface_digest("src/x.gd", reviewer.replace("_cache",
                                                             "_buffer")))
    # Controls — an explicitly exported private-named property stays in the
    # surface (the Inspector shows it) and differs from the bare form; a
    # plain private member equals the empty source's digest.
    assert (h.surface_digest("src/x.gd", "@export var _shield: int = 1\n")
            != h.surface_digest("src/x.gd", "var _shield: int = 1\n"))
    assert (h.surface_digest("src/x.gd", "var _speed: int = 1\n")
            == h.surface_digest("src/x.gd", ""))
    # Regression guards — the landed FIX-007 forms keep their outcomes: the
    # comment-separated move, the blank-line move, the multiline
    # @export_range move and the parenthesized @export_enum move still
    # flip.
    comment_first = "@export\n# note\nvar health := 100\nvar armor := 50\n"
    comment_moved = "var health := 100\n@export\n# note\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", comment_first)
            != h.surface_digest("src/x.gd", comment_moved))
    blank_first = "@export\n\nvar health := 100\nvar armor := 50\n"
    blank_moved = "var health := 100\n\n@export\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", blank_first)
            != h.surface_digest("src/x.gd", blank_moved))
    range_first = ("@export_range(\n\t1, 10\n)\n"
                   "var health := 100\nvar armor := 50\n")
    range_moved = ("var health := 100\n"
                   "@export_range(\n\t1, 10\n)\nvar armor := 50\n")
    assert (h.surface_digest("src/x.gd", range_first)
            != h.surface_digest("src/x.gd", range_moved))
    enum_first = ('@export_enum("Small (S)", "Large (L)")\n'
                  "var health := 100\nvar armor := 50\n")
    enum_moved = ('var health := 100\n'
                  '@export_enum("Small (S)", "Large (L)")\nvar armor := 50\n')
    assert (h.surface_digest("src/x.gd", enum_first)
            != h.surface_digest("src/x.gd", enum_moved))
    # An annotation + member moving together between inner classes still
    # flips, and the adjacent separate-line annotation move still flips.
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
    adjacent_first = "@export\nvar health := 100\nvar armor := 50\n"
    adjacent_moved = "var health := 100\n@export\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", adjacent_first)
            != h.surface_digest("src/x.gd", adjacent_moved))
    # The single-line annotated form differs from bare as before — now as
    # its own block instead of a flushed pending, with identical text
    # either way.
    assert (h.surface_digest("src/x.gd", "@export var shield := 1\n")
            != h.surface_digest("src/x.gd", "var shield := 1\n"))


def test_escaped_spellings_of_script_paths_fail_and_pass_together(tmp_path):
    """REQ-REPAIR8-DECODEFIRST: script paths classify after decoding — the
    reviewer's escaped spelling of the dot reports exactly the plain
    spelling's undeclared dependency and both pass declared together, a
    non-script resource produces no boundary evidence, and every landed
    resolution behavior keeps its verdict."""
    from scripts import godot_boundaries as gb

    def project(root, source, declared=False, lib_helper=True):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        if lib_helper:
            (root / "lib" / "helper.gd").write_text("extends Node\n",
                                                    encoding="utf-8")
        (root / "src" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        return {"modules": [
            {"path": "src", "depends_on": ["lib"] if declared else []},
            {"path": "lib", "depends_on": []}]}

    # The reviewer's exact finding-2 spellings: the escaped dot is the dot.
    escaped = 'const s = preload("res://lib/helper\\u002egd")\n'
    plain = 'const s = preload("res://lib/helper.gd")\n'

    # Repro — both spellings report the same undeclared dependency.
    escaped_root = tmp_path / "escaped"
    problems = gb.check(escaped_root, project(escaped_root, escaped))
    assert any("cannot use 'helper' from module 'lib'" in problem
               for problem in problems)
    plain_root = tmp_path / "plain"
    problems = gb.check(plain_root, project(plain_root, plain))
    assert any("cannot use 'helper' from module 'lib'" in problem
               for problem in problems)

    # Control — declaring the lib edge makes both spellings clean.
    escaped_declared = tmp_path / "escaped_declared"
    assert gb.check(escaped_declared,
                    project(escaped_declared, escaped, declared=True)) == []
    plain_declared = tmp_path / "plain_declared"
    assert gb.check(plain_declared,
                    project(plain_declared, plain, declared=True)) == []

    # Control — a preload of a non-script resource (the file present)
    # produces no boundary evidence and no missing-script error.
    icon_root = tmp_path / "icon"
    policy = project(icon_root, 'const s = preload("res://lib/icon.png")\n')
    (icon_root / "lib" / "icon.png").write_bytes(b"png")
    assert gb.check(icon_root, policy) == []

    # Control — a same-directory preload where only src/helper.gd exists
    # stays clean (preload resolves against the importing script's
    # directory).
    sibling = tmp_path / "sibling"
    assert gb.check(sibling, project(sibling,
                                     "const S = preload('helper.gd')\n",
                                     lib_helper=False)) == []

    # Control — load("helper.gd") from src against a root helper.gd
    # declared as its own module keeps the landed FIX-007 undeclared-root
    # problem (load resolves against the project root).
    load_root = tmp_path / "load_root"
    (load_root / "src").mkdir(parents=True)
    (load_root / "helper.gd").write_text("extends Node\n", encoding="utf-8")
    (load_root / "src" / "main.gd").write_text(
        'func go():\n\tvar s = load("helper.gd")\n\treturn s\n',
        encoding="utf-8")
    root_policy = {"modules": [{"path": "src", "depends_on": []},
                               {"path": "helper.gd", "depends_on": []}]}
    problems = gb.check(load_root, root_policy)
    assert any("from module 'helper.gd'" in problem for problem in problems)


def test_godot_escape_forms_decode_to_the_real_file(tmp_path):
    """REQ-REPAIR8-ASTRAL: Godot's escape forms decode to the real file —
    the reviewer's six-digit capital-U escape and UTF-16 surrogate pair
    both resolve an existing astral-named script, a genuinely missing
    astral target still fails naming the decoded path, and the landed BMP
    outcomes keep holding."""
    from scripts import godot_boundaries as gb

    policy = {"modules": [{"path": "src", "depends_on": []}]}

    # Repro — both spellings of the rocket decode to the real file.
    astral = tmp_path / "astral"
    (astral / "src").mkdir(parents=True)
    (astral / "src" / "asset\U0001F680.gd").write_text("extends Node\n",
                                                       encoding="utf-8")
    (astral / "src" / "main.gd").write_text(
        'const a = preload("asset\\U01F680.gd")\n'
        'const b = preload("asset\\uD83D\\uDE80.gd")\n', encoding="utf-8")
    assert gb.check(astral, policy) == []

    # Control — a genuinely missing astral target still fails, naming the
    # DECODED path the loader would look for.
    missing = tmp_path / "missing"
    (missing / "src").mkdir(parents=True)
    (missing / "src" / "main.gd").write_text(
        'const s = preload("asset\\U01F3AF.gd")\n', encoding="utf-8")
    problems = gb.check(missing, policy)
    assert any("imports missing script src/asset🎯.gd" in problem
               for problem in problems)

    # Control — the landed BMP outcome: café.gd resolves clean.
    bmp = tmp_path / "bmp"
    (bmp / "src").mkdir(parents=True)
    (bmp / "src" / "café.gd").write_text("extends Node\n", encoding="utf-8")
    (bmp / "src" / "main.gd").write_text(
        'const s = preload("caf\\u00e9.gd")\n', encoding="utf-8")
    assert gb.check(bmp, policy) == []

    # ...and the landed missing-BMP control keeps failing with the decoded
    # path.
    bmp_missing = tmp_path / "bmp_missing"
    (bmp_missing / "src").mkdir(parents=True)
    (bmp_missing / "src" / "main.gd").write_text(
        'const s = preload("caf\\u00eb.gd")\n', encoding="utf-8")
    problems = gb.check(bmp_missing, policy)
    assert any("imports missing script src/cafë.gd" in problem
               for problem in problems)
