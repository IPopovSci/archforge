"""Run a headless Godot command as a harness check.

``run_check`` returns the same ``{"exit", "output"}`` shape the verifier
records for Tach and pytest, so a future compiled-check integration can
consume it unchanged. The ``selftest`` convenience composes the canonical
headless run used by game projects:

    python scripts/godot_check.py selftest <project> --godot <binary>

Generic commands run through ``run`` with a timeout; the command's exit code
and output are reported as data and the adapter itself exits 0 once the
command ran:

    python scripts/godot_check.py run --timeout 60 -- godot --headless ...

The ``lint`` subcommand is the registered gdlint check row (LINT-GD-1): it
scopes GDScript files through the root ``godot.toml`` boundary policy, fails
closed when gdlint is not on PATH, and propagates gdlint's exit code:

    python scripts/godot_check.py lint <project> --policy godot.toml

The ``surface`` subcommand is the adapter's public-surface fingerprint for
FEAT-LANGUAGE-ADAPTER-001: it reads a GDScript file (or stdin) and prints the
SHA-256 of its public surface as complete class-scope declarations, each
qualified by its owning class — so moving a member between classes flips the
digest — including the members of inner classes, enums, static members and
multiline signatures, with comments stripped only outside string literals, so
a review approves a native
interface change with the same digest flow Python uses (``harness.py
api-digest`` dispatches here for ``.gd`` files):

    python scripts/godot_check.py surface <file>

The ``cases`` subcommand is the native evidence row: the project's policy
declares its own case command in ``[cases]`` with a ``{report}`` placeholder;
the adapter substitutes the harness-controlled report path, runs the command,
validates the shared case report (``{"cases": [{"id", "status"}]}``), and
exits nonzero when the runner fails, a case fails, or the report is missing
or malformed. Skipped cases are counted in the success line, never failed:

    python scripts/godot_check.py cases <project> --policy godot.toml --report <path>
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

TAIL = 3000

GD_DECLARATION = re.compile(r"(?:class_name|extends|class|(?:static\s+)?(?:func|var)"
                            r"|enum|signal|@[A-Za-z_]\w*|const)\b")
GD_BRACKET = {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}
GD_CLASS = re.compile(r"\bclass\b")
GD_CLASS_NAME = re.compile(r"\bclass\s+([^\W\d]\w*)")
GD_FUNC = re.compile(r"\b(?:static\s+)?func\b")
GD_ANNOTATION_START = re.compile(r"^@[A-Za-z_]\w*")
GD_ANNOTATION_TOKEN = re.compile(r"@[A-Za-z_]\w*")
GD_EXPORTED = re.compile(r"@export")
GD_MEMBER_NAME = re.compile(r"(?:static\s+)?(?:func|var|const|signal|enum)\s+"
                            r"([^\W\d]\w*)")
GD_OWNER = re.compile(r"[^\W\d]\w*(?::[^\W\d]\w*)*::")


def _scan_line(line, state, close_from=None):
    """Scan one physical line carrying a multiline-string state across
    lines ('\"\"\"', "'''" or None). Returns (text, delta, end_state,
    close): text is the line with a comment removed — a '#' outside
    every string ends it — and string contents preserved, since the
    digest fingerprints declaration text including string defaults;
    delta is the line's net bracket change outside string literals;
    end_state is the multiline-string carry; and close is the index
    just past the bracket that brought the running depth (starting at
    close_from) back to zero, or None. A multiline string's content
    lines are string content, never comments or structure, so a '#' or
    a bracket inside them can neither truncate a declaration nor close
    an annotation's arguments."""
    out = []
    delta = 0
    pos = 0
    n = len(line)
    while pos < n:
        if state:
            found = line.find(state, pos)
            if found < 0:
                out.append(line[pos:])
                return "".join(out), delta, state, None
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
        if ch in GD_BRACKET:
            if close_from is not None:
                close_from += GD_BRACKET[ch]
                if close_from == 0:
                    out.append(ch)
                    return "".join(out), delta, None, pos + 1
            delta += GD_BRACKET[ch]
        out.append(ch)
        pos += 1
    return "".join(out), delta, state, None


def _declaration_head(stripped):
    """Index where a line's declaration keyword begins — past any
    inline annotation sequence with balanced single-line arguments —
    so a class declared behind its annotations
    (`@warning_ignore("...") class A:`) opens and names its scope
    exactly like a bare `class A:` line and the members inside keep
    their owning class in the digest. Returns 0 when the line begins
    with no annotation."""
    pos = 0
    while pos < len(stripped):
        while pos < len(stripped) and stripped[pos].isspace():
            pos += 1
        if pos == len(stripped):
            return pos
        head = GD_ANNOTATION_TOKEN.match(stripped, pos)
        if head is None:
            return pos
        pos = head.end()
        while pos < len(stripped) and stripped[pos].isspace():
            pos += 1
        if pos < len(stripped) and stripped[pos] == "(":
            quote = escaped = None
            depth = 0
            while pos < len(stripped):
                ch = stripped[pos]
                if quote:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == quote:
                        quote = None
                elif ch in "\"'":
                    quote = ch
                elif ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                pos += 1
                if depth == 0:
                    break
            if depth:
                return pos
    return pos


def run_check(command, cwd=None, timeout=120):
    """Execute one command and report its exit code, captured output and timeouts."""
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"exit": 124, "output": f"command timed out after {timeout}s"}
    except OSError as exc:
        return {"exit": 126, "output": f"command failed to start: {exc}"}
    return {"exit": result.returncode, "output": (result.stdout + result.stderr)[-TAIL:]}


def lint_scope(root, policy_path):
    """Policy-covered GDScript files: the boundary convention sets lint scope."""
    policy = tomllib.loads(Path(policy_path).read_text(encoding="utf-8"))
    bases = [str(module["path"]).rstrip("/") for module in policy["modules"]]
    root = Path(root)
    scoped = []
    for path in sorted(root.rglob("*.gd")):
        rel = path.relative_to(root).as_posix()
        if any(rel == base or rel.startswith(base + "/") for base in bases):
            scoped.append(rel)
    return scoped


def lint(project, policy="godot.toml"):
    """Run gdlint over the convention-scoped GDScript files, fail-closed."""
    policy_path = Path(policy)
    if not policy_path.is_absolute():
        policy_path = Path(project) / policy_path
    if not policy_path.is_file():
        print(f"[FAIL] policy file {policy} is missing; the root godot.toml "
              "convention governs the gdlint gate")
        return 1
    files = lint_scope(project, policy_path)
    if not files:
        print("[OK] no policy-covered GDScript files to lint")
        return 0
    binary = shutil.which("gdlint")
    if binary is None:
        print("[FAIL] gdlint is unavailable in this environment (gdtoolkit is "
              "deliberately absent from the locked harness environment); the "
              "check fails closed rather than passing silently")
        return 1
    result = run_check([binary, *files], cwd=project)
    print(result["output"])
    return result["exit"]


def _annotation_only(stripped):
    """True when a line carries only annotations — tokens with
    optional balanced single-line arguments, stacked tokens and
    space-separated argument lists included — and no declaration.
    An inline-decorated member (`@onready var health := 1`) is its
    own declaration block, never a pending annotation: consuming
    the member that follows would let a private name discard a
    public declaration and hide its rename from review."""
    pos = 0
    while pos < len(stripped):
        while pos < len(stripped) and stripped[pos].isspace():
            pos += 1
        if pos == len(stripped):
            return True
        head = GD_ANNOTATION_TOKEN.match(stripped, pos)
        if head is None:
            return False
        pos = head.end()
        while pos < len(stripped) and stripped[pos].isspace():
            pos += 1
        if pos < len(stripped) and stripped[pos] == "(":
            quote = escaped = None
            depth = 0
            while pos < len(stripped):
                ch = stripped[pos]
                if quote:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == quote:
                        quote = None
                elif ch in "\"'":
                    quote = ch
                elif ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                pos += 1
                if depth == 0:
                    break
            if depth:
                # Arguments continue on later lines: the line is
                # annotation-only and the pending buffer collects.
                return True
    return True


def _surface_blocks(source):
    """Complete class-scope declaration blocks — the file's top level and
    the members of inner classes — each qualified by its owning class
    path, so moving a member between classes changes the payload even
    when the declaration text is identical. A declaration opens a scope;
    a later line at or below its indentation closes it. Declarations
    inside a class scope are members (surface); lines inside a func
    scope are its body (never surface, so a function-local variable is
    invisible to review). A standalone annotation line binds to the next
    declaration it decorates: stashed with its owner prefix, it joins
    that declaration's block when one follows in the same scope and
    becomes its own block otherwise, so moving an annotation between
    members changes the payload even though its text is identical.
    An inline-decorated declaration — annotations and the member on
    one line, stacked tokens included — is its own declaration block,
    never a pending annotation. Whitespace and comments between an
    annotation and its member do not break the run — Godot binds the
    decorator across them — and a multiline annotation's arguments
    collect until its brackets close, carrying any open multiline
    string: a member sharing the closing line binds with the scope the
    annotation OPENED in, never the physical closing line's
    indentation, so a dedented closing bracket cannot pop the owning
    class and detach an export from the member it decorates. A
    declaration's own multiline strings are part of its block: their
    content lines are string content — a '#' inside them is a
    default's text, not a comment — and an inline-annotated class
    (`@warning_ignore("...") class A:`) opens its scope and names its
    members exactly like a bare class line. Skipping a member an inner
    class declared would let a public change pass unreviewed; capturing
    one no class ever declared merely asks for review, which is the
    deliberate bias."""
    blocks, block, depth = [], [], 0
    scopes = []  # (indent, kind, class name); name only for class scopes
    pending = []  # completed standalone annotations awaiting their member
    pending_buffer, pending_depth, pending_prefix = [], 0, []
    pending_scopes, pending_indent, pending_state = [], 0, None
    state = None  # multiline-string carry for the open declaration block
    for raw in source.splitlines():
        if depth > 0 or state:
            # A declaration's continuation: open brackets or an open
            # multiline string — its content lines are part of the
            # declaration the digest fingerprints.
            text, delta, state, _ = _scan_line(raw, state)
            block.append(text.strip())
            depth = max(0, depth + delta)
            if depth == 0 and not state:
                blocks.append(" ".join(block))
                block = []
            continue
        if pending_depth or pending_state:
            # A multiline annotation's arguments continue across lines,
            # carrying any open multiline string, and the run stays open
            # so the completed annotation still binds to the member that
            # follows it. When the brackets close mid-line, only the
            # closing fragment joins the annotation: a member sharing the
            # closing line is its own declaration, bound with the scope
            # the annotation OPENED in — never the physical closing
            # line's indentation — so a private member that follows can
            # never merge with, and discard, the member that closed the
            # annotation.
            head, delta, pending_state, close = _scan_line(raw, pending_state,
                                                           pending_depth)
            if close is None:
                pending_buffer.append(head.strip())
                pending_depth = max(0, pending_depth + delta)
                continue
            pending_buffer.append(head.strip())
            completed = " ".join([*pending_prefix, *pending_buffer])
            pending_buffer, pending_prefix = [], []
            pending_depth, pending_state = 0, None
            tail, tail_delta, tail_state, _ = _scan_line(raw[close:], None)
            if not tail.strip() or not GD_DECLARATION.match(tail.strip()):
                # Nothing declarative shares the closing line: the
                # completed annotation waits for the next member exactly
                # like a standalone line.
                pending.append(completed)
                continue
            scopes[:] = pending_scopes
            owner = ".".join(name for _, _, name in scopes if name)
            prefix = owner + "::" if owner else ""
            stripped_tail = tail.strip()
            # Annotations already stashed in this run decorate the
            # closing-line member too: they join its block exactly like
            # the completed one, never the member that follows.
            block = [" ".join([*pending, completed, prefix + stripped_tail])]
            pending = []
            depth = tail_delta
            state = tail_state
            if depth == 0 and not state:
                blocks.append(" ".join(block))
                block = []
            head_at = _declaration_head(stripped_tail)
            kind = ("class" if GD_CLASS.match(stripped_tail[head_at:])
                    else "func" if GD_FUNC.match(stripped_tail[head_at:])
                    else "other")
            if kind == "class":
                named = GD_CLASS_NAME.search(stripped_tail[head_at:])
                if named is None:
                    # A parse seam refuses cleanly on a shape it did not
                    # expect (a class scope this parser cannot name)
                    # instead of raising a bare AttributeError.
                    raise ValueError(f"a class declaration needs a name: "
                                     f"{stripped_tail!r}")
                scopes.append((pending_indent, kind, named.group(1)))
            elif kind == "func":
                scopes.append((pending_indent, kind, None))
            continue
        line, delta, state, _ = _scan_line(raw, None)
        if not raw.strip() or not line.strip():
            # Blank lines and comment-only lines are invisible to
            # binding: Godot decorates across both, so the run stays
            # open instead of flushing each stashed annotation.
            continue
        expanded = raw.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if scopes and indent <= scopes[-1][0]:
            # Leaving the scope the annotations were stashed in breaks
            # the run.
            blocks.extend(pending)
            pending = []
        while scopes and indent <= scopes[-1][0]:
            scopes.pop()
        stripped = line.strip()
        if not GD_DECLARATION.match(stripped):
            blocks.extend(pending)
            pending = []
            continue
        owner = ".".join(name for _, _, name in scopes if name)
        if not scopes or scopes[-1][1] == "class":
            prefix = owner + "::" if owner else ""
            if (GD_ANNOTATION_START.match(stripped)
                    and _annotation_only(stripped)):
                # Any standalone annotation line — simple, parenthesized
                # or spanning lines — decorates the next member of this
                # class scope; it opens no block and pushes no scope.
                if delta > 0 or state:
                    pending_prefix, pending_buffer = [prefix + stripped], []
                    pending_depth, pending_state = delta, state
                    pending_scopes, pending_indent = list(scopes), indent
                    # The string carry now belongs to the pending run,
                    # not to an open declaration block.
                    state = None
                else:
                    pending.append(prefix + stripped)
                continue
            block = [" ".join([*pending, prefix + stripped])]
            pending = []
            depth = delta
            if depth == 0 and not state:
                blocks.append(" ".join(block))
                block = []
        head_at = _declaration_head(stripped)
        kind = ("class" if GD_CLASS.match(stripped[head_at:])
                else "func" if GD_FUNC.match(stripped[head_at:]) else "other")
        if kind == "class":
            named = GD_CLASS_NAME.search(stripped[head_at:])
            if named is None:
                # A parse seam refuses cleanly on a shape it did not expect
                # (a class scope this parser cannot name) instead of raising
                # a bare AttributeError.
                raise ValueError(f"a class declaration needs a name: {stripped!r}")
            scopes.append((indent, kind, named.group(1)))
        elif kind == "func":
            scopes.append((indent, kind, None))
    if block:
        blocks.append(" ".join(block))
    # Source end flushes any unterminated decorator run, one block per
    # completed annotation, biased toward review.
    blocks.extend(pending)
    if pending_buffer:
        blocks.append(" ".join([*pending_prefix, *pending_buffer]))
    return blocks


def _member_is_private(block):
    """True when the member a surface block declares is itself private:
    an underscore-prefixed name after the declaration keyword. The
    block is scanned string-aware past its owner prefixes and annotation
    arguments, so neither an annotation's argument nor a member's
    default value can decide visibility — Godot reports the declared
    name, and the digest must too, so a public rename inside
    `var health = "var _private"` stays a visible public change."""
    pos = 0
    while pos < len(block):
        while pos < len(block) and block[pos].isspace():
            pos += 1
        owner = GD_OWNER.match(block, pos)
        if owner is not None:
            pos = owner.end()
            continue
        head = GD_ANNOTATION_TOKEN.match(block, pos)
        if head is None:
            break
        pos = head.end()
        if pos < len(block) and block[pos] == "(":
            quote = escaped = None
            depth = 0
            while pos < len(block):
                ch = block[pos]
                if quote:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == quote:
                        quote = None
                elif ch in "\"'":
                    quote = ch
                elif ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                pos += 1
                if depth == 0:
                    break
    named = GD_MEMBER_NAME.match(block, pos)
    return named is not None and named.group(1).startswith("_")


def surface(source):
    """SHA-256 over a GDScript file's public surface: complete class-scope
    declarations, each qualified by its owning class — so moving a member
    between classes flips the digest — including the members of inner
    classes, enums, static members and multiline signatures: class_name,
    extends, class, func signatures, signals and public var/const lines,
    with comments stripped only
    outside string literals, and member bodies and _-prefixed members
    ignored. Mirrors public_api_digest: a stable fingerprint for review
    approval, biased toward review on unusual text rather than toward
    silence."""
    # An explicitly exported property is public in Godot even under a
    # private name — the Inspector shows it — so its annotated declaration
    # stays in the surface; any @export* annotation keeps the member it
    # decorates, over-inclusion biasing toward review. Every other
    # member's visibility is decided by its own declared name, never by
    # string contents: a default or an annotation argument naming
    # private-looking text cannot hide a public member, and a private
    # member whose default carries public-looking text stays private.
    payload = json.dumps(sorted(
        block for block in _surface_blocks(source)
        if not _member_is_private(block) or GD_EXPORTED.search(block)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cases(project, policy="godot.toml", report=None):
    """Run the project's declared native case command and collect its shared
    case report (FEAT-LANGUAGE-ADAPTER-001). The policy's ``[cases]`` table
    declares the command with a ``{report}`` placeholder; the adapter
    substitutes the harness-controlled report path, runs the command in the
    project, validates the report shape, and exits nonzero when the runner
    fails, a case fails, or the report is missing or malformed — fail
    closed, exactly like a pytest run that wrote no report. Skipped cases
    are counted, never failed: like pytest, a skip alone is not a contract
    failure, and requirement-link validation refuses a skip a receipt
    actually depends on."""
    policy_path = Path(policy)
    if not policy_path.is_absolute():
        policy_path = Path(project) / policy_path
    if not policy_path.is_file():
        print(f"[FAIL] policy file {policy} is missing; the root godot.toml "
              "convention governs the native case gate")
        return 1
    if not report:
        print("[FAIL] the cases gate requires the harness-controlled "
              "--report path")
        return 1
    loaded = tomllib.loads(policy_path.read_text(encoding="utf-8"))
    cases_table = loaded.get("cases")
    if cases_table is None or cases_table == {}:
        if os.environ.get("ARCHFORGE_EXPLICIT_CHECK"):
            print("[FAIL] this contract explicitly requires the native case "
                  "row, but the policy declares no [cases] runner; configure "
                  "the runner or drop the check from the ticket")
            return 1
        # Empty evidence state, like gdlint's no-covered-files OK: a project
        # carrying the convention for boundaries/lint without a native case
        # runner yet fails nothing — the evidence row rides only when a
        # runner exists.
        print("[OK] no native case command declared; the native evidence "
              "row rides only when a runner exists")
        return 0
    if not isinstance(cases_table, dict):
        print("[FAIL] the policy's [cases] table must be a table")
        return 1
    declared = cases_table.get("command")
    if (not isinstance(declared, list) or not declared
            or not all(isinstance(part, str) for part in declared)
            or not any("{report}" in part for part in declared)):
        print("[FAIL] the policy's [cases] table must declare a command list "
              "carrying a {report} placeholder")
        return 1
    command = [part.replace("{report}", str(report)) for part in declared]
    resolved = shutil.which(command[0])
    if resolved:
        command[0] = resolved
    result = run_check(command, cwd=project)
    if result["output"]:
        print(result["output"])
    path = Path(report)
    if not path.is_file():
        print(f"[FAIL] case report {report} was not written; the declared "
              "command must write the report at the {report} placeholder")
        return 1
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))["cases"]
    except (OSError, ValueError, TypeError, KeyError):
        print(f"[FAIL] case report {report} is not valid JSON with a "
              "cases list")
        return 1
    if not isinstance(rows, list):
        print(f"[FAIL] case report {report}: 'cases' must be a list")
        return 1
    seen, failed, skipped = set(), 0, 0
    for row in rows:
        if not isinstance(row, dict):
            print(f"[FAIL] case report {report}: entry {row!r} is not an object")
            return 1
        node, status = row.get("id"), row.get("status")
        if (not isinstance(node, str) or not node
                or status not in ("passed", "failed", "skipped")):
            print(f"[FAIL] case report {report}: every entry needs a stable "
                  f"id and a passed/failed/skipped status, got {row!r}")
            return 1
        if node in seen:
            print(f"[FAIL] case report {report}: duplicate case id {node}")
            return 1
        seen.add(node)
        failed += status == "failed"
        skipped += status == "skipped"
    if result["exit"] != 0:
        print(f"[FAIL] the declared case command exited {result['exit']}")
        return 1
    if failed:
        print(f"[FAIL] {failed} native case(s) failed")
        return 1
    note = f", {skipped} skipped" if skipped else ""
    print(f"[OK] {len(rows)} native case(s) observed, all ran{note}")
    return 0


def compose_selftest(project, godot=None):
    """Build the headless selftest command for a Godot project."""
    binary = godot or os.environ.get("GODOT_BIN") or "godot"
    return [binary, "--headless", "--path", str(project), "-s", "res://tests/selftest.gd"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="op", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--timeout", type=int, default=120)
    run_p.add_argument("--cwd")
    run_p.add_argument("command", nargs=argparse.REMAINDER)
    self_p = sub.add_parser("selftest")
    self_p.add_argument("project")
    self_p.add_argument("--godot")
    self_p.add_argument("--timeout", type=int, default=120)
    self_p.add_argument("--cwd")
    lint_p = sub.add_parser("lint")
    lint_p.add_argument("project")
    lint_p.add_argument("--policy", default="godot.toml")
    case_p = sub.add_parser("cases")
    case_p.add_argument("project")
    case_p.add_argument("--policy", default="godot.toml")
    case_p.add_argument("--report", required=True)
    surf_p = sub.add_parser("surface")
    surf_p.add_argument("file", nargs="?")
    args = parser.parse_args(argv)
    if args.op == "selftest":
        command = compose_selftest(args.project, args.godot)
    elif args.op == "lint":
        return lint(args.project, args.policy)
    elif args.op == "cases":
        return cases(args.project, args.policy, args.report)
    elif args.op == "surface":
        if args.file:
            source = Path(args.file).read_text(encoding="utf-8")
        else:
            # The harness pipes UTF-8 regardless of the host's console
            # encoding; decode stdin explicitly so a non-UTF-8 Windows
            # default cannot mojibake Unicode class names into shared
            # owners with identical digests.
            sys.stdin.reconfigure(encoding="utf-8")
            source = sys.stdin.read()
        print(surface(source))
        return 0
    else:
        command = list(args.command)
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            parser.error("run requires a command")
        print(json.dumps(run_check(command, cwd=args.cwd, timeout=args.timeout), indent=2))
        return 0
    print(json.dumps(run_check(command, cwd=args.cwd, timeout=args.timeout), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
