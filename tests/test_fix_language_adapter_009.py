"""Acceptance tests for FIX-LANGUAGE-ADAPTER-009: the four P1 findings of
the external round-8 review — stacked annotation sequences and
space-separated annotation arguments becoming standalone declaration
blocks whose position sorting loses, so moving the line between members
verifies without approval (REQ-REPAIR9-STACKED), a member written on a
multiline annotation's closing line merging into the private member that
follows so the public rename verifies without approval
(REQ-REPAIR9-CLOSING), the capital-U escape consuming six to eight hex
digits greedily so it authorizes the wrong file and crashes chr() on
out-of-range values (REQ-REPAIR9-SIX), and raw or triple-quoted
preload/load/extends operands never extracted, skipping the dependency
check (REQ-REPAIR9-LITERAL)."""
import harness as h


def test_stacked_and_spaced_annotation_lines_bind_to_their_member():
    """REQ-REPAIR9-STACKED: an annotation-only line binds to the member it
    decorates in every Godot form — stacked annotation sequences and
    space-separated argument lists stay pending, so moving the line
    between members flips the digest; an inline stacked sequence stays
    one declaration block; a stacked @export keeps the private member it
    decorates visible; and every separate-line, inline, comment-separated,
    blank-line, multiline, parenthesized and inner-class binding landed in
    FIX-007 and FIX-008 keeps its outcome."""
    from scripts import godot_check

    # Repro — the reviewer's exact round-8 finding-1 script, verbatim:
    # moving only the stacked annotation line from health to armor flips
    # the digest.
    stacked_first = ("extends Node\n"
                     '@export @warning_ignore("unused_private_class_variable")\n'
                     "var health: int = 1\n"
                     "var armor: int = 2\n")
    stacked_moved = ("extends Node\n"
                     "var health: int = 1\n"
                     '@export @warning_ignore("unused_private_class_variable")\n'
                     "var armor: int = 2\n")
    assert (h.surface_digest("src/x.gd", stacked_first)
            != h.surface_digest("src/x.gd", stacked_moved))
    # Repro — the spaced argument form moves the same way: a space
    # between the annotation token and its argument list still binds.
    spaced_first = ("extends Node\n"
                    "@export_range (0, 10)\n"
                    "var health: int = 1\n"
                    "var armor: int = 2\n")
    spaced_moved = ("extends Node\n"
                    "var health: int = 1\n"
                    "@export_range (0, 10)\n"
                    "var armor: int = 2\n")
    assert (h.surface_digest("src/x.gd", spaced_first)
            != h.surface_digest("src/x.gd", spaced_moved))
    # Repro — block level: the stacked line binds to the member it
    # decorates and never stands alone, so block sorting cannot lose its
    # owner.
    blocks = godot_check._surface_blocks(stacked_first)
    assert ('@export @warning_ignore("unused_private_class_variable")'
            " var health: int = 1") in blocks
    assert ('@export @warning_ignore("unused_private_class_variable")'
            not in blocks)
    # Control — an inline stacked sequence stays ONE declaration block.
    assert (godot_check._surface_blocks("@export @onready var x := 1\n")
            == ["@export @onready var x := 1"])
    # Control — a stacked @export keeps the private member it decorates
    # visible (the Inspector shows an exported private-named property).
    assert (h.surface_digest("src/x.gd",
                             '@export @warning_ignore("x")\n'
                             "var _shield: int = 1\n")
            != h.surface_digest("src/x.gd", "var _shield: int = 1\n"))
    # Regression guards — the landed FIX-008 inline rename (the
    # reviewer's round-7 three-line script) and every separate-line
    # binding landed in FIX-007 keep their outcomes.
    inline = ("extends Node\n"
              "@onready var health: int = 10\n"
              "var _cache: int\n")
    assert (h.surface_digest("src/x.gd", inline)
            != h.surface_digest("src/x.gd", inline.replace("health", "armor")))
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
    adjacent_first = "@export\nvar health := 100\nvar armor := 50\n"
    adjacent_moved = "var health := 100\n@export\nvar armor := 50\n"
    assert (h.surface_digest("src/x.gd", adjacent_first)
            != h.surface_digest("src/x.gd", adjacent_moved))
    reader_annotated = ("class_name Doc\nextends Node\n"
                        "class Reader:\n\t@export\n\tvar value := 1\n"
                        "class Writer:\n\tpass\n")
    writer_annotated = ("class_name Doc\nextends Node\n"
                        "class Reader:\n\tpass\n"
                        "class Writer:\n\t@export\n\tvar value := 1\n")
    assert (h.surface_digest("src/x.gd", reader_annotated)
            != h.surface_digest("src/x.gd", writer_annotated))


def test_closing_line_members_are_their_own_declarations():
    """REQ-REPAIR9-CLOSING: a member written after the closing bracket of
    a multiline annotation is its own declaration carrying the completed
    annotation — the public rename flips with and without a private
    member on the next line, the merged block is gone, the private member
    keeps its own dropped block, an inner-class closing-line member
    carries the class prefix on both fragments, and a closing bracket
    alone on its line keeps binding the annotation to the next member
    exactly as landed."""
    from scripts import godot_check

    # Repro — the reviewer's exact round-8 finding-2 script, verbatim:
    # renaming only `health` to `armor` flips the digest, with and
    # without the following private member.
    reviewer = ("extends Node\n"
                "@warning_ignore(\n"
                '    "unused_private_class_variable"\n'
                ") var health: int = 1\n"
                "var _cache: int\n")
    renamed = reviewer.replace("health", "armor")
    assert (h.surface_digest("src/x.gd", reviewer)
            != h.surface_digest("src/x.gd", renamed))
    no_cache = reviewer.replace("var _cache: int\n", "")
    assert (h.surface_digest("src/x.gd", no_cache)
            != h.surface_digest("src/x.gd", no_cache.replace("health",
                                                             "armor")))
    # Repro — block level: the merged block is gone; the member on the
    # closing line and the private member are their own blocks.
    blocks = godot_check._surface_blocks(reviewer)
    assert ('@warning_ignore( "unused_private_class_variable" )'
            " var health: int = 1") in blocks
    assert "var _cache: int" in blocks
    assert ('@warning_ignore( "unused_private_class_variable" )'
            " var health: int = 1 var _cache: int") not in blocks
    # Control — the same closing-line member shape under @export_range
    # renames too.
    closing_range = "@export_range(\n\t0, 10\n) var health := 1\n"
    assert (h.surface_digest("src/x.gd", closing_range)
            != h.surface_digest("src/x.gd", closing_range.replace("health",
                                                                  "armor")))
    # Control — an inner-class closing-line member carries the class
    # prefix on both fragments and its rename flips.
    inner = ("class_name Doc\nextends Node\n"
             "class Inner:\n"
             "\t@export_range(\n\t\t0, 10\n\t) var health := 1\n")
    assert ("Inner::@export_range( 0, 10 ) Inner::var health := 1"
            in godot_check._surface_blocks(inner))
    assert (h.surface_digest("src/x.gd", inner)
            != h.surface_digest("src/x.gd", inner.replace("health", "armor")))
    # Regression guard — a closing bracket alone on its line keeps the
    # landed bind-to-next-member outcome (the FIX-007 multiline move).
    alone_first = ("@export_range(\n\t1, 10\n)\n"
                   "var health := 100\nvar armor := 50\n")
    alone_moved = ("var health := 100\n"
                   "@export_range(\n\t1, 10\n)\nvar armor := 50\n")
    assert (h.surface_digest("src/x.gd", alone_first)
            != h.surface_digest("src/x.gd", alone_moved))


def test_capital_u_escapes_consume_exactly_six_digits(tmp_path):
    """REQ-REPAIR9-SIX: Godot's capital-U escape consumes exactly six hex
    digits and the rest stays literal — \\U000041b.gd resolves to Ab.gd and
    carries the plain spelling's verdict against a policy allowing only
    the Cyrillic-el row, \\U01F680a.gd resolves to the rocket plus a
    literal a with no crash, a six-digit value beyond the Unicode range
    stays literal and fail-visible instead of raising, and the landed
    six-digit, surrogate-pair, missing-target and BMP outcomes keep
    holding."""
    from scripts import godot_boundaries as gb

    # The reviewer's finding-3 scenario: separate module rows for
    # lib/Ab.gd and lib/Л.gd (Cyrillic capital el), src depending only
    # on the latter.
    def project(root, source, extra_dep=None):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "Ab.gd").write_text("extends Node\n",
                                            encoding="utf-8")
        (root / "lib" / "\u041b.gd").write_text("extends Node\n",
                                                encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        depends = ["lib/\u041b.gd"] + ([extra_dep] if extra_dep else [])
        return {"modules": [
            {"path": "src", "depends_on": depends},
            {"path": "lib/Ab.gd", "depends_on": []},
            {"path": "lib/\u041b.gd", "depends_on": []}]}

    # Repro — the escaped spelling resolves to Ab.gd and reports exactly
    # the plain spelling's undeclared dependency.
    escaped = 'const s = preload("res://lib/\\U000041b.gd")\n'
    plain = 'const s = preload("res://lib/Ab.gd")\n'
    escaped_root = tmp_path / "escaped"
    problems = gb.check(escaped_root, project(escaped_root, escaped))
    assert problems == ["src/main.gd: cannot use 'Ab' from module "
                        "'lib/Ab.gd'; module 'src' does not depend on it"]
    plain_root = tmp_path / "plain"
    assert gb.check(plain_root, project(plain_root, plain)) == problems
    # Control — declaring the Ab.gd edge makes the escaped spelling
    # clean, exactly like the plain spelling.
    declared = tmp_path / "declared"
    assert gb.check(declared, project(declared, escaped,
                                      extra_dep="lib/Ab.gd")) == []
    # Control — the seven-digit form resolves the rocket plus a literal
    # a against a real 🚀a.gd, with no crash.
    rocket = tmp_path / "rocket"
    (rocket / "src").mkdir(parents=True)
    (rocket / "src" / "\U0001F680a.gd").write_text("extends Node\n",
                                                   encoding="utf-8")
    (rocket / "src" / "main.gd").write_text(
        'const a = preload("res://src/\\U01F680a.gd")\n', encoding="utf-8")
    assert gb.check(rocket, {"modules": [{"path": "src", "depends_on": []}]}) == []
    # Control — a six-digit value beyond the Unicode range stays literal
    # and fails visibly, never raising.
    out_of_range = tmp_path / "out_of_range"
    problems = gb.check(out_of_range, project(out_of_range,
                                              'const s = preload('
                                              '"res://lib/\\UFFFFFF.gd")\n'))
    assert problems == ["src/main.gd: imports missing script lib/\\UFFFFFF.gd"]
    # Regression guards — the landed FIX-008 escape outcomes keep
    # holding: the six-digit and surrogate-pair spellings stay clean
    # against the real rocket file, the missing target still names the
    # decoded path, and café stays clean.
    astral = tmp_path / "astral"
    (astral / "src").mkdir(parents=True)
    (astral / "src" / "asset\U0001F680.gd").write_text("extends Node\n",
                                                       encoding="utf-8")
    (astral / "src" / "main.gd").write_text(
        'const a = preload("asset\\U01F680.gd")\n'
        'const b = preload("asset\\uD83D\\uDE80.gd")\n', encoding="utf-8")
    assert gb.check(astral, {"modules": [{"path": "src", "depends_on": []}]}) == []
    missing = tmp_path / "missing"
    (missing / "src").mkdir(parents=True)
    (missing / "src" / "main.gd").write_text(
        'const s = preload("asset\\U01F3AF.gd")\n', encoding="utf-8")
    problems = gb.check(missing, {"modules": [{"path": "src",
                                               "depends_on": []}]})
    assert any("imports missing script src/asset\U0001F3AF.gd" in problem
               for problem in problems)
    cafe = tmp_path / "cafe"
    (cafe / "src").mkdir(parents=True)
    (cafe / "src" / "caf\u00e9.gd").write_text("extends Node\n",
                                              encoding="utf-8")
    (cafe / "src" / "main.gd").write_text(
        'const s = preload("caf\\u00e9.gd")\n', encoding="utf-8")
    assert gb.check(cafe, {"modules": [{"path": "src", "depends_on": []}]}) == []


def test_raw_and_triple_quoted_operands_carry_the_plain_verdict(tmp_path):
    """REQ-REPAIR9-LITERAL: every GDScript literal form extracts its
    preload/load/extends operand — ordinary, raw and triple-quoted
    spellings all carry the plain spelling's verdict, failing undeclared
    and passing declared together, a raw literal keeps every backslash
    literal so its operand names the literal path, and the landed
    non-script and escaped-dot controls keep holding."""
    from scripts import godot_boundaries as gb

    def project(root, source, declared=False):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        return {"modules": [
            {"path": "src", "depends_on": ["lib"] if declared else []},
            {"path": "lib", "depends_on": []}]}

    # Repro — the reviewer's exact finding-4 forms, plus the raw-triple
    # form: every spelling reports the undeclared dependency and every
    # spelling passes when the edge is declared.
    forms = {
        "ordinary": 'const s = preload("res://lib/helper.gd")\n',
        "raw": 'const s = preload(r"res://lib/helper.gd")\n',
        "triple": 'const s = preload("""res://lib/helper.gd""")\n',
        "raw_triple": 'const s = preload(r"""res://lib/helper.gd""")\n',
    }
    for name, source in forms.items():
        undeclared = tmp_path / f"{name}_undeclared"
        problems = gb.check(undeclared, project(undeclared, source))
        assert any("cannot use 'helper' from module 'lib'" in problem
                   for problem in problems), name
        declared = tmp_path / f"{name}_declared"
        assert gb.check(declared, project(declared, source,
                                          declared=True)) == [], name
    # The reviewer's three-preload script, verbatim: all three forms in
    # one file carry the ordinary spelling's verdict together.
    combined = ('preload("res://lib/helper.gd")\n'
                'preload(r"res://lib/helper.gd")\n'
                'preload("""res://lib/helper.gd""")\n')
    combined_root = tmp_path / "combined"
    problems = gb.check(combined_root, project(combined_root, combined))
    assert any("cannot use 'helper' from module 'lib'" in problem
               for problem in problems)
    # Control — a raw extends operand is detected like the ordinary
    # extends form.
    extends_root = tmp_path / "extends_raw"
    problems = gb.check(extends_root,
                        project(extends_root,
                                'extends r"res://lib/helper.gd"\n'))
    assert any("cannot use 'helper' from module 'lib'" in problem
               for problem in problems)
    # Control — a raw literal keeps every backslash literal: its operand
    # names the literal backslash path (no real file carries it, so the
    # check fails visibly) instead of the Ab.gd the same escape would
    # decode to in an ordinary literal.
    raw_root = tmp_path / "raw_escape"
    (raw_root / "src").mkdir(parents=True)
    (raw_root / "lib").mkdir(parents=True)
    (raw_root / "lib" / "Ab.gd").write_text("extends Node\n",
                                            encoding="utf-8")
    (raw_root / "src" / "main.gd").write_text(
        'const s = preload(r"res://lib/\\u0041b.gd")\n', encoding="utf-8")
    problems = gb.check(raw_root, {"modules": [
        {"path": "src", "depends_on": []}, {"path": "lib", "depends_on": []}]})
    assert problems == ["src/main.gd: imports missing script lib/\\u0041b.gd"]
    # Regression guards — the landed non-script control and the FIX-008
    # escaped-dot detection keep holding.
    icon_root = tmp_path / "icon"
    policy = project(icon_root, 'const s = preload("res://lib/icon.png")\n')
    (icon_root / "lib" / "icon.png").write_bytes(b"png")
    assert gb.check(icon_root, policy) == []
    escaped_root = tmp_path / "escaped"
    problems = gb.check(escaped_root,
                        project(escaped_root,
                                'const s = preload("res://lib/helper'
                                '\\u002egd")\n'))
    assert any("cannot use 'helper' from module 'lib'" in problem
               for problem in problems)
