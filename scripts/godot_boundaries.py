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
# with backslash escapes allowed inside non-raw operands, so a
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
    r'|(?P<extends_line>^\s*extends\s+(?P<epath>' + _QUOTED + r'))',
    re.MULTILINE)
COMMENT_LINE = re.compile(r"^\s*#", re.MULTILINE)
AUTOLOAD_SECTION = re.compile(r"^\[autoload\]\s*$([\s\S]*?)(?=^\[|\Z)", re.MULTILINE)
AUTOLOAD_ROW = re.compile(r"""^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"(\*?)(res://[^"]+)\"""",
                         re.MULTILINE)
ABSOLUTE_PATH = re.compile(r"""["']([A-Za-z]:[\\/][^"']*)["']""")


def _unescape_path(text):
    """Resolve the escapes a quoted GDScript path can carry — quote
    and backslash escapes, \\uXXXX, Godot's six-digit capital-U escape
    (exactly six digits: the character after six hex digits is literal
    text, so \\U000041b.gd names Ab.gd, and a six-digit value beyond
    the Unicode range stays literal because no real file can carry
    it), and UTF-16 surrogate pairs, which Godot accepts for astral
    characters — so the decoded string names the
    file Godot actually loads; every other escape stays literal, and
    none of those can form a script path."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\U([0-9a-fA-F]{6})",
                  lambda m: chr(int(m.group(1), 16))
                  if int(m.group(1), 16) <= 0x10FFFF else m.group(0),
                  text)
    text = re.sub(
        "[\ud800-\udbff][\udc00-\udfff]",
        lambda m: m.group(0).encode("utf-16", "surrogatepass").decode("utf-16"),
        text)
    return re.sub(r"\\(['\"\\])", r"\1", text)


def _strip_comments(source):
    """Source with every comment removed: a '#' outside a string
    literal starts a comment, so a preload mentioned only in a
    comment is speech about a dependency, never the dependency
    itself."""
    stripped = []
    for line in source.splitlines():
        quote = None
        escaped = False
        for i, ch in enumerate(line):
            if quote:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#":
                stripped.append(line[:i])
                break
        else:
            stripped.append(line)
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
