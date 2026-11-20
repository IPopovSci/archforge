"""Acceptance tests for FIX-LANGUAGE-ADAPTER-010: the eight findings of
the external round-9 review — a dedented multiline-annotation closing
line popping the owning class so an exported private member's rename
verifies without approval (REQ-REPAIR10-SCOPECARRY), sequential escape
passes re-decoding a decoded backslash so the boundary check authorizes
the wrong file (REQ-REPAIR10-ONCEPASS), same-line extends clauses
skipping the dependency check (REQ-REPAIR10-EXTENDS), both adapters
restarting string state per physical line so a multiline string erases
interface and import evidence (REQ-REPAIR10-MLSTRING), an
inline-annotated class opening no scope so members lose their owner
(REQ-REPAIR10-CLASSHEAD), private-looking text in a member's string
hiding a public rename (REQ-REPAIR10-DECLNAME), a raw backslash path
failing though declared (REQ-REPAIR10-SLASH), and a CP1251 console
losing the Unicode dependency diagnostic mid-report
(REQ-REPAIR10-REPORT)."""
import harness as h


def test_dedented_closing_lines_carry_the_opening_scope():
    """REQ-REPAIR10-SCOPECARRY: a multiline annotation's closing line
    carries the scope it opened in — the member written after the
    closing bracket binds in that class regardless of the line's
    physical indentation, so a dedented closing line keeps an exported
    private member visible and its rename flips the digest, a
    more-dedented inner-class closing line does the same, the aligned
    form keeps the FIX-009 block text (both spellings produce the same
    block now: Godot reports the same owner), a stacked standalone
    annotation before a multiline annotation still joins the
    closing-line member, and every FIX-009 closing-line outcome keeps
    its exact block."""
    from scripts import godot_check

    # Repro — the reviewer's exact round-9 finding-1 script, verbatim:
    # the closing line is DEDENTED below class A; renaming `_shield` to
    # `_cache` flips the digest (the baseline took indentation from the
    # physical closing line, popped A, flushed the annotation as its
    # own block and bound the member unqualified, detaching the export
    # from the private member it decorates).
    dedented = ("extends Node\n"
                "class A:\n"
                "    @export_range(\n"
                "        0, 10\n"
                ") var _shield: int = 1\n")
    assert (h.surface_digest("src/x.gd", dedented)
            != h.surface_digest("src/x.gd", dedented.replace("_shield",
                                                              "_cache")))
    # Block level — the export stays bound in A and the member keeps A's
    # owner prefix.
    assert ("A::@export_range( 0, 10 ) A::var _shield: int = 1"
            in godot_check._surface_blocks(dedented))
    # CASE-19 control — the dedent taken further: the annotation opens
    # inside an inner class (indent 8) and the closing line sits at
    # column 0 with the member named differently; the scope it opened
    # in still owns the binding and its rename still flips.
    deep = ("class Outer:\n"
            "\tclass Inner:\n"
            "\t\t@export_range(\n"
            "\t\t\t0, 10\n"
            ") var _guard: int = 1\n")
    assert ("Outer.Inner::@export_range( 0, 10 ) Outer.Inner::var _guard: int = 1"
            in godot_check._surface_blocks(deep))
    assert (h.surface_digest("src/x.gd", deep)
            != h.surface_digest("src/x.gd", deep.replace("_guard", "_armor")))
    # Control — the aligned closing line keeps the landed FIX-009 block
    # text, and both spellings produce the SAME blocks now.
    aligned = ("extends Node\n"
               "class A:\n"
               "    @export_range(\n"
               "        0, 10\n"
               "    ) var _shield: int = 1\n")
    assert (godot_check._surface_blocks(aligned)
            == godot_check._surface_blocks(dedented))
    assert (h.surface_digest("src/x.gd", aligned)
            != h.surface_digest("src/x.gd", aligned.replace("_shield", "_cache")))
    # Control — a member following at A's indent keeps A's owner prefix.
    following = dedented + "    var next := 2\n"
    assert "A::var next := 2" in godot_check._surface_blocks(following)
    # Regression guard — a stacked standalone annotation before a
    # multiline annotation joins the closing-line member it decorates,
    # never the member that follows (the baseline binds both).
    stacked = ("@export\n"
               "@warning_ignore(\n"
               '\t"x"\n'
               ") var _shield := 1\n"
               "var next := 2\n")
    assert (godot_check._surface_blocks(stacked)
            == ['@export @warning_ignore( "x" ) var _shield := 1',
                "var next := 2"])
    assert (h.surface_digest("src/x.gd", stacked)
            != h.surface_digest("src/x.gd", stacked.replace("_shield", "_cache")))
    # Regression guards — the FIX-009 closing-line battery keeps its
    # outcomes: the public rename flips with and without the private
    # follower, the exact block texts hold, the inner-class prefix
    # holds, and a closing bracket alone on its line binds the
    # annotation to the next member.
    reviewer = ("extends Node\n"
                "@warning_ignore(\n"
                '    "unused_private_class_variable"\n'
                ") var health: int = 1\n"
                "var _cache: int\n")
    assert (h.surface_digest("src/x.gd", reviewer)
            != h.surface_digest("src/x.gd", reviewer.replace("health", "armor")))
    no_cache = reviewer.replace("var _cache: int\n", "")
    assert (h.surface_digest("src/x.gd", no_cache)
            != h.surface_digest("src/x.gd", no_cache.replace("health", "armor")))
    blocks = godot_check._surface_blocks(reviewer)
    assert ('@warning_ignore( "unused_private_class_variable" )'
            " var health: int = 1") in blocks
    assert "var _cache: int" in blocks
    inner = ("class_name Doc\nextends Node\n"
             "class Inner:\n"
             "\t@export_range(\n\t\t0, 10\n\t) var health := 1\n")
    assert ("Inner::@export_range( 0, 10 ) Inner::var health := 1"
            in godot_check._surface_blocks(inner))
    alone_first = ("@export_range(\n\t1, 10\n)\n"
                   "var health := 100\nvar armor := 50\n")
    alone_moved = ("var health := 100\n"
                   "@export_range(\n\t1, 10\n)\nvar armor := 50\n")
    assert (h.surface_digest("src/x.gd", alone_first)
            != h.surface_digest("src/x.gd", alone_moved))


def test_escapes_decode_in_a_single_pass(tmp_path):
    """REQ-REPAIR10-ONCEPASS: escape decoding is one left-to-right pass —
    a decoded backslash is path text, never a new escape — so
    res://lib\\u005cU000041.gd resolves to lib/U000041.gd and carries
    the plain spelling's exact verdict, failing undeclared and passing
    declared together, an escaped quote resolves once to the real file,
    and every landed six-digit, surrogate-pair, missing-target, BMP and
    out-of-range outcome keeps a fail-visible form, with the
    out-of-range and raw spellings naming their normalized text."""
    from scripts import godot_boundaries as gb

    # Repro — the reviewer's exact round-9 finding-2 scenario: separate
    # module rows for lib/U000041.gd and libA.gd, src depending only on
    # the latter. The baseline's sequential substitution re-decoded the
    # backslash that \\u005c produced, assembled libA.gd from it and
    # authorized the wrong file while rejecting the plain spelling.
    def project(root, source, extra_dep=None):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "U000041.gd").write_text("extends Node\n",
                                                 encoding="utf-8")
        (root / "libA.gd").write_text("extends Node\n", encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        depends = ["libA.gd"] + ([extra_dep] if extra_dep else [])
        return {"modules": [
            {"path": "src", "depends_on": depends},
            {"path": "lib/U000041.gd", "depends_on": []},
            {"path": "libA.gd", "depends_on": []}]}

    plain = 'const s = preload("res://lib/U000041.gd")\n'
    escaped = 'const s = preload("res://lib\\u005cU000041.gd")\n'
    plain_root = tmp_path / "plain"
    problems = gb.check(plain_root, project(plain_root, plain))
    assert problems == ["src/main.gd: cannot use 'U000041' from module "
                        "'lib/U000041.gd'; module 'src' does not depend on it"]
    escaped_root = tmp_path / "escaped"
    assert gb.check(escaped_root, project(escaped_root, escaped)) == problems
    # Control — declaring the U000041 edge makes the escaped spelling
    # clean exactly like the plain spelling.
    declared = tmp_path / "declared"
    assert gb.check(declared, project(declared, escaped,
                                      extra_dep="lib/U000041.gd")) == []
    # Control — an escaped quote resolves once: the operand names the
    # real file, so the declared dependency passes through it.
    captain_root = tmp_path / "captain"
    (captain_root / "src").mkdir(parents=True)
    (captain_root / "lib").mkdir(parents=True)
    (captain_root / "lib" / "captain's_log.gd").write_text("extends Node\n",
                                                          encoding="utf-8")
    (captain_root / "src" / "main.gd").write_text(
        'const s = preload("res://lib/captain\\\'s_log.gd")\n',
        encoding="utf-8")
    assert gb.check(captain_root, {"modules": [
        {"path": "src", "depends_on": ["lib"]},
        {"path": "lib", "depends_on": []}]}) == []
    # Regression guards — the landed FIX-008/009 escape outcomes keep
    # holding under the single-pass walk: six digits then a literal b,
    # the seven-digit rocket plus a literal a, the surrogate pair, the
    # missing target, the BMP café and the out-of-range six-digit
    # escape, whose literal backslash now normalizes to a separator in
    # the missing-script text.
    ab_root = tmp_path / "ab"
    (ab_root / "src").mkdir(parents=True)
    (ab_root / "lib").mkdir(parents=True)
    (ab_root / "lib" / "Ab.gd").write_text("extends Node\n", encoding="utf-8")
    (ab_root / "lib" / "\u041b.gd").write_text("extends Node\n",
                                              encoding="utf-8")
    (ab_root / "src" / "main.gd").write_text(
        'const s = preload("res://lib/\\U000041b.gd")\n', encoding="utf-8")
    problems = gb.check(ab_root, {"modules": [
        {"path": "src", "depends_on": ["lib/\u041b.gd"]},
        {"path": "lib/Ab.gd", "depends_on": []},
        {"path": "lib/\u041b.gd", "depends_on": []}]})
    assert problems == ["src/main.gd: cannot use 'Ab' from module 'lib/Ab.gd'; "
                        "module 'src' does not depend on it"]
    rocket = tmp_path / "rocket"
    (rocket / "src").mkdir(parents=True)
    (rocket / "src" / "\U0001F680a.gd").write_text("extends Node\n",
                                                  encoding="utf-8")
    (rocket / "src" / "main.gd").write_text(
        'const a = preload("res://src/\\U01F680a.gd")\n', encoding="utf-8")
    assert gb.check(rocket, {"modules": [{"path": "src",
                                          "depends_on": []}]}) == []
    astral = tmp_path / "astral"
    (astral / "src").mkdir(parents=True)
    (astral / "src" / "asset\U0001F680.gd").write_text("extends Node\n",
                                                       encoding="utf-8")
    (astral / "src" / "main.gd").write_text(
        'const a = preload("asset\\U01F680.gd")\n'
        'const b = preload("asset\\uD83D\\uDE80.gd")\n', encoding="utf-8")
    assert gb.check(astral, {"modules": [{"path": "src",
                                          "depends_on": []}]}) == []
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
    out_of_range = tmp_path / "out_of_range"
    (out_of_range / "src").mkdir(parents=True)
    (out_of_range / "src" / "main.gd").write_text(
        'const s = preload("res://lib/\\UFFFFFF.gd")\n', encoding="utf-8")
    assert gb.check(out_of_range, {"modules": [{"path": "src",
                                                "depends_on": []}]}) == [
        "src/main.gd: imports missing script lib/UFFFFFF.gd"]
    raw_b = tmp_path / "raw_b"
    (raw_b / "src").mkdir(parents=True)
    (raw_b / "src" / "main.gd").write_text(
        'const s = preload(r"res://lib/\\u0041b.gd")\n', encoding="utf-8")
    assert gb.check(raw_b, {"modules": [{"path": "src", "depends_on": []}]}) == [
        "src/main.gd: imports missing script lib/u0041b.gd"]


def test_same_line_extends_carries_the_line_start_verdict(tmp_path):
    """REQ-REPAIR10-EXTENDS: the inheritance clause matches wherever Godot
    permits it — extends after a named or inner class head on the same
    line reports exactly the line-start form's undeclared dependency and
    passes declared with it, while an identifier containing extends
    never matches."""
    from scripts import godot_boundaries as gb

    def project(root, source, depends):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        return {"modules": [{"path": "src", "depends_on": depends},
                            {"path": "lib", "depends_on": []}]}

    # Repro — the reviewer's exact round-9 finding-3 forms, verbatim:
    # both same-line extends spellings carry the line-start form's
    # verdict, failing undeclared and passing declared together.
    forms = {
        "reviewer_triple": 'class_name Main extends """res://lib/helper.gd"""\n',
        "reviewer_inner_raw": ('class_name Main\n'
                               'extends Node\n'
                               'class Impl extends r"res://lib/helper.gd":\n'
                               '\tpass\n'),
        "line_start": 'extends "res://lib/helper.gd"\n',
    }
    undeclared = ["src/main.gd: cannot use 'helper' from module 'lib'; "
                  "module 'src' does not depend on it"]
    for name, source in forms.items():
        root = tmp_path / f"undeclared_{name}"
        assert gb.check(root, project(root, source, [])) == undeclared, name
        declared = tmp_path / f"declared_{name}"
        assert gb.check(declared, project(declared, source, ["lib"])) == [], name
    # Control — an identifier containing `extends` never matches.
    ident = tmp_path / "identifier"
    assert gb.check(ident, project(ident, "var my_extends = 1\n", [])) == []


def test_multiline_strings_carry_across_lines(tmp_path):
    """REQ-REPAIR10-MLSTRING: multiline strings carry their state across
    physical lines in both adapters — an Inspector enum label and a
    multiline default's later lines change the surface digest, a preload
    after a multiline string's closing quotes reports its dependency,
    and a '#' inside a multiline string is content, never a truncation,
    in the surface fingerprint and the boundary extraction alike."""
    from scripts import godot_boundaries as gb
    from scripts import godot_check

    # Repro — the reviewer's exact round-9 finding-4 first script,
    # verbatim: the baseline truncated the closing line at the hash, so
    # the enum-label change was invisible.
    enum_old = ('@export_enum("""First\n'
                '#Old""", "Second") var v: int = 0\n')
    assert (h.surface_digest("src/x.gd", enum_old)
            != h.surface_digest("src/x.gd", enum_old.replace("#Old", "#New")))
    # Block level — the closing line joins the annotation's block
    # instead of being truncated at the hash.
    assert ('@export_enum("""First #Old""", "Second") var v: int = 0'
            in godot_check._surface_blocks(enum_old))
    # Repro — a multiline default's second line is fingerprinted: the
    # baseline kept only the first line.
    caption = '@export_multiline var caption = """old\nnew"""\n'
    assert (h.surface_digest("src/x.gd", caption)
            != h.surface_digest("src/x.gd", caption.replace("new", "day")))
    assert (godot_check._surface_blocks(caption)
            == ['@export_multiline var caption = """old new"""'])

    # Repro — the reviewer's exact round-9 finding-4 second script,
    # verbatim: the real preload after the in-string hash reports its
    # undeclared dependency instead of being discarded with the line.
    def project(root, source):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        return {"modules": [{"path": "src", "depends_on": []},
                            {"path": "lib", "depends_on": []}]}

    const_values = ('const Values = ["""line one\n'
                    '#""", preload(r"res://lib/helper.gd")]\n')
    root = tmp_path / "const_values"
    assert gb.check(root, project(root, const_values)) == [
        "src/main.gd: cannot use 'helper' from module 'lib'; "
        "module 'src' does not depend on it"]
    # Surface control — a '#' inside a multiline string is content: a
    # change inside it flips the digest.
    hashed = 'var s = """line one\n#not a comment\n"""\n'
    assert (h.surface_digest("src/x.gd", hashed)
            != h.surface_digest("src/x.gd", hashed.replace("#not", "#yes")))
    # Boundary control — an ordinary single-line in-string hash is
    # unchanged: the real preload after it still reports.
    ordinary = ('var s = "a#b"\n'
                'const s2 = preload(r"res://lib/helper.gd")\n')
    control = tmp_path / "ordinary"
    assert gb.check(control, project(control, ordinary)) == [
        "src/main.gd: cannot use 'helper' from module 'lib'; "
        "module 'src' does not depend on it"]


def test_inline_annotated_classes_own_their_members():
    """REQ-REPAIR10-CLASSHEAD: a class declared behind inline annotations
    opens and names its scope exactly like a bare class line — moving a
    member between two identically-annotated classes flips the digest
    and records the owner prefix — while bare-class ownership and the
    FIX-007 between-classes move keep their landed outcomes."""
    from scripts import godot_check

    # Repro — the reviewer's exact round-9 finding-5 scenario, verbatim:
    # both class heads carry the same inline annotation; moving
    # `var v := 1` from A to B flips the digest (the baseline matched no
    # scope push because kind detection anchored at position 0).
    in_a = ('@warning_ignore("unused_private_class_variable") class A:\n'
            '\tvar v := 1\n'
            '\tpass\n'
            '@warning_ignore("unused_private_class_variable") class B:\n'
            '\tpass\n')
    in_b = ('@warning_ignore("unused_private_class_variable") class A:\n'
            '\tpass\n'
            '@warning_ignore("unused_private_class_variable") class B:\n'
            '\tvar v := 1\n'
            '\tpass\n')
    assert (h.surface_digest("src/x.gd", in_a)
            != h.surface_digest("src/x.gd", in_b))
    assert "A::var v := 1" in godot_check._surface_blocks(in_a)
    # Regression guards — bare-class ownership is unchanged and the
    # FIX-007 between-classes move of an annotated member keeps its
    # outcome.
    bare = "class A:\n\tvar v := 1\n"
    assert "A::var v := 1" in godot_check._surface_blocks(bare)
    reader = ("class_name Doc\nextends Node\n"
              "class Reader:\n\t@export\n\tvar value := 1\n"
              "class Writer:\n\tpass\n")
    writer = ("class_name Doc\nextends Node\n"
              "class Reader:\n\tpass\n"
              "class Writer:\n\t@export\n\tvar value := 1\n")
    assert (h.surface_digest("src/x.gd", reader)
            != h.surface_digest("src/x.gd", writer))


def test_visibility_follows_the_declared_name():
    """REQ-REPAIR10-DECLNAME: visibility comes from the member's declared
    name, scanned string-aware past owner prefixes and annotation
    arguments — a public rename inside a string-carrying default flips
    the digest, an annotation argument naming private-looking text
    cannot hide its member (a disclosed change: such blocks become
    visible where the baseline wrongly dropped them), real private
    members stay invisible, an exported private member stays visible,
    and a flushed annotation-only block keeps its visibility."""
    # Repro — the reviewer's exact round-9 finding-6 script, verbatim:
    # the baseline's whole-block private search matched the STRING
    # content and dropped the declaration, hiding the public rename.
    onready = '@onready var health = "var _private"\n'
    assert (h.surface_digest("src/x.gd", onready)
            != h.surface_digest("src/x.gd", onready.replace("health", "armor")))
    # Controls — the declared name decides, never the strings around it.
    assert (h.surface_digest("src/x.gd", "var _speed: int = 1\n")
            == h.surface_digest("src/x.gd", ""))
    assert (h.surface_digest("src/x.gd", "@export var _shield: int = 1\n")
            != h.surface_digest("src/x.gd", "var _shield: int = 1\n"))
    assert (h.surface_digest("src/x.gd",
                             '@warning_ignore("var _hidden") var v := 1\n')
            != h.surface_digest("src/x.gd", ""))
    # Regression guard — a flushed annotation-only block stays visible.
    assert (h.surface_digest("src/x.gd", "@export_range(\n\t0, 10\n)\n")
            != h.surface_digest("src/x.gd", ""))


def test_backslash_operands_normalize_to_forward_slashes(tmp_path):
    """REQ-REPAIR10-SLASH: after the literal's own rules a raw or decoded
    backslash is a separator and redundant separators collapse — a
    declared raw backslash path passes exactly like its forward-slash
    control and its undeclared spelling fails naming the normalized
    text, the out-of-range \\UFFFFFF and raw \\u0041b spellings name
    their normalized text exactly as the two amended FIX-009 assertions
    record, and the raw escaped-dot operand keeps its round-9
    classification as a non-script resource with no boundary
    evidence."""
    from scripts import godot_boundaries as gb

    # Repro — the reviewer's exact round-9 finding-7 scenario: the file
    # exists and the dependency is declared, but the baseline compared
    # the raw backslash operand to slash-normalized file keys and failed
    # with `imports missing script lib\U000041.gd`.
    def project(root, source, depends):
        (root / "src").mkdir(parents=True)
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "U000041.gd").write_text("extends Node\n",
                                                 encoding="utf-8")
        (root / "src" / "main.gd").write_text(source, encoding="utf-8")
        return {"modules": [
            {"path": "src", "depends_on": depends},
            {"path": "lib/U000041.gd", "depends_on": []}]}

    raw = 'const s = preload(r"res://lib\\U000041.gd")\n'
    declared = tmp_path / "declared"
    assert gb.check(declared, project(declared, raw, ["lib/U000041.gd"])) == []
    undeclared = tmp_path / "undeclared"
    problems = gb.check(undeclared, project(undeclared, raw, []))
    assert problems == ["src/main.gd: cannot use 'U000041' from module "
                        "'lib/U000041.gd'; module 'src' does not depend on it"]
    # Control — the forward-slash spelling passes declared exactly like
    # the raw backslash spelling.
    forward = 'const s = preload(r"res://lib/U000041.gd")\n'
    control = tmp_path / "control"
    assert gb.check(control, project(control, forward,
                                      ["lib/U000041.gd"])) == []
    # The two amended landed FIX-009 assertions' new values: an escape
    # the decoder left literal normalizes its backslash into a
    # separator the miss names, and a raw operand's redundant separator
    # collapses.
    out_of_range = tmp_path / "out_of_range"
    (out_of_range / "src").mkdir(parents=True)
    (out_of_range / "src" / "main.gd").write_text(
        'const s = preload("res://lib/\\UFFFFFF.gd")\n', encoding="utf-8")
    assert gb.check(out_of_range, {"modules": [{"path": "src",
                                                "depends_on": []}]}) == [
        "src/main.gd: imports missing script lib/UFFFFFF.gd"]
    raw_b = tmp_path / "raw_b"
    (raw_b / "src").mkdir(parents=True)
    (raw_b / "src" / "main.gd").write_text(
        'const s = preload(r"res://lib/\\u0041b.gd")\n', encoding="utf-8")
    assert gb.check(raw_b, {"modules": [{"path": "src", "depends_on": []}]}) == [
        "src/main.gd: imports missing script lib/u0041b.gd"]
    # Judgment-call control — round 9 confirmed the raw escaped-dot
    # operand stays a non-script resource: its normalized operand
    # `helper/u002egd` carries no .gd suffix, so the check produces no
    # boundary evidence for it either way.
    dot_root = tmp_path / "escaped_dot"
    (dot_root / "src").mkdir(parents=True)
    (dot_root / "lib").mkdir(parents=True)
    (dot_root / "lib" / "helper.gd").write_text("extends Node\n",
                                                encoding="utf-8")
    (dot_root / "src" / "main.gd").write_text(
        'const s = preload(r"res://lib/helper\\u002egd")\n', encoding="utf-8")
    assert gb.check(dot_root, {"modules": [
        {"path": "src", "depends_on": ["lib/helper.gd"]},
        {"path": "lib/helper.gd", "depends_on": []}]}) == []


def test_the_report_survives_a_legacy_console_encoding(tmp_path):
    """REQ-REPAIR10-REPORT: the boundary CLI writes UTF-8 with
    replacement — under PYTHONIOENCODING=cp1251 a Unicode-named
    dependency still exits 1 with the full report on stdout and no
    UnicodeEncodeError, and the default-encoding path reports the same
    dependency unchanged."""
    import os
    import subprocess
    import sys

    # Repro — the reviewer's exact round-9 finding-8 scenario: with the
    # console forced to cp1251 the baseline printed only the heading on
    # stdout and lost the diagnostic to a UnicodeEncodeError traceback.
    root = tmp_path / "report"
    (root / "lib").mkdir(parents=True)
    (root / "src").mkdir(parents=True)
    (root / "lib" / "\U0001F680a.gd").write_text("extends Node\n",
                                                 encoding="utf-8")
    (root / "src" / "main.gd").write_text(
        'const a = preload("res://lib/\\U01F680a.gd")\n', encoding="utf-8")
    (root / "godot.toml").write_text(
        "[[modules]]\npath = 'src'\ndepends_on = []\n\n"
        "[[modules]]\npath = 'lib/\U0001F680a.gd'\ndepends_on = []\n",
        encoding="utf-8")
    cli = [sys.executable, str(h.INSTALL / "scripts" / "godot_boundaries.py"),
           str(root), "--policy", "godot.toml"]
    legacy = dict(os.environ)
    legacy["PYTHONIOENCODING"] = "cp1251"
    result = subprocess.run(cli, capture_output=True, env=legacy)
    assert result.returncode == 1
    report = result.stdout.decode("utf-8", "replace")
    assert "GDScript Internal Dependencies" in report
    assert ("[FAIL] src/main.gd: cannot use '\U0001F680a' from module "
            "'lib/\U0001F680a.gd'; module 'src' does not depend on it"
            in report)
    assert b"UnicodeEncodeError" not in result.stderr
    # Control — the default-encoding path reports the same dependency
    # unchanged, with no override in the child environment.
    default = dict(os.environ)
    default.pop("PYTHONIOENCODING", None)
    plain = subprocess.run(cli, capture_output=True, env=default)
    assert plain.returncode == 1
    plain_report = plain.stdout.decode("utf-8", "replace")
    assert ("[FAIL] src/main.gd: cannot use '\U0001F680a' from module "
            "'lib/\U0001F680a.gd'; module 'src' does not depend on it"
            in plain_report)
