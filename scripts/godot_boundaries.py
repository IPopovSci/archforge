"""Enforce GDScript module boundaries the way Tach enforces Python imports.

Cross-file coupling in GDScript happens through global ``class_name``
references and ``preload``/``load``/``extends`` of ``res://`` scripts. Script
import extraction matches Godot's own string semantics: preload/load/extends
paths are read in both quote styles, backslash escapes inside the quoted path
resolve the way a GDScript string literal does, extraction runs on
comment-free source so a preload mentioned only in a comment is never an
import, and a relative path resolves by operation: ``load()`` resolves
against the project root (an implicit ``res://``) while ``preload()`` and
``extends`` resolve against the importing script's directory. This
checker maps ``.gd`` files onto modules declared in a tach-shaped policy
(``[[modules]]`` with ``path`` and ``depends_on``) and rejects undeclared
cross-module references with exit code 1, mirroring ``tach check``.

Module paths are files or directory prefixes relative to the project root; a
file belongs to the module with the longest matching prefix, and a file
matching no module is unmanaged. Files under ``tests/`` are exempt from the
boundary rows: the harness itself derives acceptance case files there, so
they are evidence rather than project source — yet they stay resolvable
targets, so a production reference to a class a test declares still fails.
Identifier references
over-approximate on purpose: any mention of another module's ``class_name``
outside comments is treated as a dependency, so the gate can never miss a
real reference at the cost of occasional false edges from string literals.
"""
import argparse
import posixpath
import re
import sys
import tomllib
from pathlib import Path

CLASS_NAME = re.compile(r"^\s*class_name\s+([^\W\d]\w*)", re.MULTILINE)
IDENTIFIER = re.compile(r"[^\W\d]\w*")
# Every quoted form is extracted for preload/load and extends —
# ordinary, raw-prefixed and triple-quoted, in both quote styles —
# and the inheritance clause matches wherever Godot permits it: on
# its own line, or same-line after a named or inner class head,
# never only at a physical line start. Backslash escapes are
# allowed inside non-raw operands, so a
# GDScript string like 'captain\'s_log.gd' names a real file — and
# extraction runs on
# comment-free source, so a preload mentioned only in a comment is
# speech about a dependency, never the dependency itself. Relative
# paths resolve by operation: load() resolves against the project root
# (an implicit res://) while preload() and extends resolve against the
# importing script's directory, exactly like Godot's runtime loader and
# preload. The operand is classified AFTER decoding: Godot accepts
# escaped spellings of every character, including the dot, so the
# literal `.gd` suffix cannot appear in the pattern and the `.gd`
# suffix is checked case-sensitively on the decoded path (Godot style
# is lowercase).
_TRIPLE_DOUBLE = '"""'
_TRIPLE_SINGLE = "'''"
_QUOTED = ("r?(?:"
           + _TRIPLE_DOUBLE + r'(?:[^"\\]|\\.|"(?!""))*' + _TRIPLE_DOUBLE
           + "|" + _TRIPLE_SINGLE + r"(?:[^'\\]|\\.|'(?!''))*" + _TRIPLE_SINGLE
           + r'|"(?:[^"\\]|\\.)+"'
           + r"|'(?:[^'\\]|\\.)+')")
SCRIPT_URL = re.compile(
    r'(?:(?P<verb>preload|load)\s*\(\s*(?P<url>' + _QUOTED + r'))'
    r'|(?P<extends_line>\bextends\s+(?P<epath>' + _QUOTED + r'))',
    re.MULTILINE)
COMMENT_LINE = re.compile(r"^\s*#", re.MULTILINE)
AUTOLOAD_SECTION = re.compile(r"^\[autoload\]\s*$([\s\S]*?)(?=^\[|\Z)", re.MULTILINE)
AUTOLOAD_ROW = re.compile(r"""^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"(\*?)(res://[^"]+)\"""",
                         re.MULTILINE)
ABSOLUTE_PATH = re.compile(r"""["']([A-Za-z]:[\\/][^"']*)["']""")


def _unescape_path(text):
    """Resolve the escapes a quoted GDScript path can carry — quote and
    backslash escapes, \\uXXXX, Godot's six-digit capital-U escape
    (exactly six digits: the character after six hex digits is literal
    text, so \\U000041b.gd names Ab.gd, and a six-digit value beyond
    the Unicode range stays literal because no real file can carry
    it), and UTF-16 surrogate pairs — so the decoded string names the
    file Godot actually loads. Decoding is a single left-to-right pass
    over the source escapes: an escape produces a literal character —
    a decoded backslash is path text, never a new escape — so a
    spelling like \\u005cU000041.gd names U000041.gd, not A.gd. Every
    other escape stays literal, and none of those can form a script
    path."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        rest = text[i + 1:]
        m = re.match(r"u([0-9a-fA-F]{4})", rest)
        if m:
            out.append(chr(int(m.group(1), 16)))
            i += 6
            continue
        m = re.match(r"U([0-9a-fA-F]{6})", rest)
        if m:
            value = int(m.group(1), 16)
            if value <= 0x10FFFF:
                out.append(chr(value))
                i += 8
                continue
            # Beyond the Unicode range: no real file can carry it; the
            # escape stays literal so the miss stays visible.
            out.append(ch)
            i += 1
            continue
        m = re.match(r"['\"\\]", rest)
        if m:
            out.append(m.group(0))
            i += 2
            continue
        out.append(ch)
        i += 1
    # Surrogate pairs: two separately decoded UTF-16 units combine
    # into one astral character, exactly as Godot's loader does.
    return re.sub("[\ud800-\udbff][\udc00-\udfff]",
                  lambda m: m.group(0).encode("utf-16", "surrogatepass")
                  .decode("utf-16"), "".join(out))


def _strip_comments(source):
    """Source with every comment removed: a '#' outside a string
    literal starts a comment, so a preload mentioned only in a
    comment is speech about a dependency, never the dependency
    itself. The string state carries across physical lines, so a
    multiline string's continuation lines are string content: a '#'
    inside them never truncates the line — a real preload after the
    closer survives — and text inside them is never re-cut as a
    comment. Comment-free source still carries string contents
    verbatim: extraction over-approximates on purpose, so a preload
    spelled inside a multiline string's content can surface as a
    false edge — fail-visible, never a silent miss."""
    stripped = []
    state = None
    for line in source.splitlines():
        out = []
        pos = 0
        n = len(line)
        while pos < n:
            if state:
                found = line.find(state, pos)
                if found < 0:
                    out.append(line[pos:])
                    break
                out.append(line[pos:found + 3])
                pos = found + 3
                state = None
                continue
            ch = line[pos]
            if ch == "#":
                break
            if ch in "\"'":
                if line.startswith(ch * 3, pos):
                    state = ch * 3
                    out.append(ch * 3)
                    pos += 3
                    continue
                quote = ch
                escaped = False
                out.append(ch)
                pos += 1
                while pos < n:
                    c2 = line[pos]
                    out.append(c2)
                    pos += 1
                    if escaped:
                        escaped = False
                    elif c2 == "\\":
                        escaped = True
                    elif c2 == quote:
                        break
                continue
            out.append(ch)
            pos += 1
        stripped.append("".join(out))
    return "\n".join(stripped)


def scan(root):
    """Return {relative path: {classes, references, script_imports}} for every .gd file."""
    root = Path(root)
    files = {}
    for path in sorted(root.rglob("*.gd")):
        source = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(root).as_posix()
        folder = posixpath.dirname(rel)
        imports = []
        for match in SCRIPT_URL.finditer(_strip_comments(source)):
            verb = match.group("verb") or "preload"  # extends resolves like preload
            literal = match.group("url") or match.group("epath")
            # A GDScript literal knows its own quoting: a raw literal
            # keeps every backslash literal — its escapes never decode —
            # and the operand is the content between the literal's own
            # delimiters, single or triple, before any decoding runs.
            raw = literal.startswith("r")
            body = literal[1:] if raw else literal
            if body[:3] == _TRIPLE_DOUBLE or body[:3] == _TRIPLE_SINGLE:
                inner = body[3:-3]
            else:
                inner = body[1:-1]
            url = inner if raw else _unescape_path(inner)
            # Godot's resource paths are forward-slash paths on every
            # platform: a raw or a decoded backslash is a separator,
            # and redundant separators collapse — applied after the
            # literal's own rules, so a backslash spelling names the
            # same file as its forward-slash spelling and a declared
            # dependency on it passes exactly like the control. An
            # escape the decoder left literal (an out-of-range \U)
            # never reaches Godot's loader, so its miss names the
            # normalized text and stays fail-visible.
            if url.startswith("res://"):
                url = "res://" + re.sub(r"[/\\]+", "/", url[len("res://"):])
            else:
                url = re.sub(r"[/\\]+", "/", url)
            if not url.endswith(".gd"):
                # preload() and load() also accept scenes and resources;
                # only a decoded script path is boundary evidence. The
                # suffix is classified AFTER decoding: Godot accepts
                # escaped spellings of every character, including the dot.
                continue
            if url.startswith("res://"):
                imports.append(url.removeprefix("res://"))
            elif posixpath.isabs(url) or re.match(r"[A-Za-z]:", url):
                # Absolute paths are the hygiene row's own failure; keep
                # them unmodified so its report names the offender.
                imports.append(url)
            elif verb == "load":
                # load() resolves a relative path against the project root —
                # an implicit res:// — exactly like Godot's runtime loader.
                imports.append(posixpath.normpath(url))
            else:
                # preload() and extends resolve against the importing
                # script's directory, exactly like Godot's preload.
                imports.append(posixpath.normpath(posixpath.join(folder, url)))
        files[rel] = {
            "classes": CLASS_NAME.findall(source),
            "references": set(IDENTIFIER.findall(_strip_comments(source))),
            "script_imports": imports,
        }
    return files


def module_of(path, modules):
    """Index of the module owning path (longest prefix), or None when unmanaged."""
    best, best_len = None, -1
    for index, module in enumerate(modules):
        base = module["path"].rstrip("/")
        if (path == base or path.startswith(base + "/")) and len(base) > best_len:
            best, best_len = index, len(base)
    return best


def registered_autoloads(root):
    """Names registered in project.godot's [autoload] section."""
    project = Path(root) / "project.godot"
    if not project.is_file():
        return []
    source = project.read_text(encoding="utf-8", errors="replace")
    section = AUTOLOAD_SECTION.search(source)
    if not section:
        return []
    return [name for name, _, _ in AUTOLOAD_ROW.findall(section.group(1))]


def _hygiene_problems(root, files, policy):
    """Autoload allowlist and absolute-path problems; both are gate-style rules."""
    allowed = policy.get("autoloads", {}).get("allowed", [])
    problems = [f"project.godot: autoload {name} registered without a policy row "
                f"([autoloads] allowed={sorted(allowed)})"
                for name in registered_autoloads(root) if name not in allowed]
    for rel in files:
        if rel.startswith("tests/"):
            continue
        source = COMMENT_LINE.sub("", Path(root, rel).read_text(encoding="utf-8",
                                                                errors="replace"))
        match = ABSOLUTE_PATH.search(source)
        if match:
            problems.append(f"{rel}: absolute filesystem path '{match.group(1)}' "
                            f"(use res:// or user://)")
    return problems


def check(root, policy):
    """Return tach-style boundary problems for the .gd files under root."""
    modules = policy["modules"]
    if len({m["path"] for m in modules}) != len(modules):
        return ["Duplicate module declaration in policy"]
    files = scan(root)
    # Acceptance case files live under tests/ by the harness's own
    # derivation; they are evidence, not project source. The boundary
    # rows exempt tests/, so a project's first verified ticket does not
    # make every later routine edit fail its own boundary check — but
    # evidence files are still resolvable targets: a production
    # reference to a class a test declares is a real coupling and must
    # fail exactly like loading the same class by its res://tests/ path.
    # Godot rejects duplicate class_name declarations project-wide, so
    # the duplicate check also stays global over every scanned file.
    sources = {rel: info for rel, info in files.items()
               if not rel.startswith("tests/")}
    class_map = {}
    problems = []
    for rel, info in files.items():
        for cls in info["classes"]:
            if cls in class_map:
                problems.append(f"{rel}: class_name {cls} is already declared in {class_map[cls]}")
            class_map[cls] = rel
    for rel, info in sources.items():
        index = module_of(rel, modules)
        if index is None:
            problems.append(f"{rel}: not covered by any declared module")
            continue
        declared = set(modules[index]["depends_on"])
        edges = {target: Path(target).stem for target in info["script_imports"]
                 if target in files}
        for target in info["script_imports"]:
            if target not in files:
                problems.append(f"{rel}: imports missing script {target}")
        for identifier in sorted(info["references"]):
            target = class_map.get(identifier)
            if target is not None and target != rel:
                edges[target] = identifier
        for target, label in sorted(edges.items()):
            other = module_of(target, modules)
            if other is None:
                problems.append(f"{rel}: references script {target} outside any declared module")
            elif other != index and modules[other]["path"] not in declared:
                problems.append(
                    f"{rel}: cannot use '{label}' from module '{modules[other]['path']}'; "
                    f"module '{modules[index]['path']}' does not depend on it")
    problems.extend(_hygiene_problems(root, files, policy))
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", help="Godot project root to check")
    parser.add_argument("--policy", default="godot.toml", help="boundary policy file (TOML)")
    args = parser.parse_args(argv)
    # The boundary report is evidence: a problem line naming a Unicode
    # path must survive any console code page, so the CLI writes UTF-8
    # with replacement — a legacy encoding can mojibake a diagnostic's
    # display but can never crash the report mid-line and lose the
    # offending dependency.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    policy_path = Path(args.policy)
    if not policy_path.is_absolute():
        policy_path = Path(args.root) / policy_path
    problems = check(args.root, tomllib.loads(policy_path.read_text(encoding="utf-8")))
    if problems:
        print("GDScript Internal Dependencies")
        for problem in problems:
            print(f"[FAIL] {problem}")
        print("\nTo allow a new dependency, add it to depends_on in the boundary policy.")
        return 1
    print("[OK] All GDScript modules validated!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
