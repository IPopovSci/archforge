"""Host-neutral compiler and verification commands. Run from the target repository root."""
import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Annotated, Literal, Protocol
from xml.etree import ElementTree

from pydantic import BaseModel, ConfigDict, Field, ValidationError

INSTALL = Path(__file__).resolve().parent
BIN = Path(sys.executable).parent
Identifier = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]*-[A-Z0-9-]+$")]
# Generated documentation layer path, mirroring scripts/doc_catalog.py so the
# compiler can keep the regenerated catalog inside a tracked ticket's scope.
DOC_CATALOG = "docs/usage/catalog.md"
# Root language-convention policies: a project that carries one declares
# owned native components and gains that language's check rows, without a
# Tach policy or any Python module. The Godot convention is the first.
LANGUAGE_POLICIES = ("godot.toml",)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    version: Literal[1]


class Ticket(Record):
    id: Identifier
    intent: str = Field(min_length=1)
    components: list[str] = Field(min_length=1)
    actions: list[Literal["extend_behavior", "fix_behavior"]] = Field(min_length=1)
    requirements: dict[Identifier, Annotated[str, Field(min_length=1)]] = Field(min_length=1)
    unknowns: list[str]
    checks: list[str] = Field(default_factory=list)


class Catalog(Record):
    revision: str
    modules: dict[str, str]


class IntentReview(Record):
    """The FULL review's challenge of a ticket's intent. The compiler only
    accepts it linked to a ticket requirement, and the compiled task carries
    it, so a fresh engineer or final reviewer recovers the approved
    distinction without the reviewing session."""
    affected: str = Field(min_length=1)
    preserve: str = Field(min_length=1)
    incomplete: str = Field(min_length=1)
    example_requirement: Identifier
    example: str = Field(min_length=1)


class ReviewedDelta(Record):
    """Reviewer-supplied input in the trusted checkout (CLI only)."""
    revision: str
    ticket_digest: str
    rationale: str = Field(min_length=1)
    extra_paths: list[str]
    public_api: dict[str, str]
    file_digests: dict[str, str] = Field(default_factory=dict)
    intent_review: IntentReview | None = None


class Task(Record):
    ticket: Ticket
    revision: str
    scope: list[str]
    acceptance_file: str
    checks: list[str]
    evidence: list[dict]
    review: ReviewedDelta | None = None


class Receipt(Record):
    requirement_test_links: dict[Identifier, list[str]]


def run(*args, cwd=None, check=True, input=None, env=None):
    # The timeout is a hang failsafe, not a performance gate: it must
    # clear the slowest registered row — the full pytest suite a
    # contract's verification runs — with headroom for the suite's
    # growth, or verification starts failing on suite size alone.
    result = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8",
                            errors="replace", timeout=600, input=input, env=env)
    if check and result.returncode:
        raise ValueError((result.stdout + result.stderr)[-4000:])
    return result


def git(*args, cwd=None):
    return run("git", *args, cwd=cwd).stdout.strip()


def clean_revision(cwd=None):
    if git("status", "--porcelain", "--untracked-files=all", cwd=cwd):
        raise ValueError("Commit the attempt in its worktree before requesting "
                         "revision-bound evidence.")
    return git("rev-parse", "HEAD", cwd=cwd)


def trail(*args):
    binary = BIN / ("node.exe" if os.name == "nt" else "node")
    entry = Path("node_modules/@trailhq/trail-code/dist/bin/trail.js")
    location = INSTALL / entry
    if not location.exists():
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=INSTALL)
        location = Path(common).parent / entry
    return run(binary, location, *args).stdout


def _native_components(cwd=None):
    """Convention components a root language policy declares, validated
    exactly as the catalog validates them: an existing file inside a
    declared module path. A malformed policy refuses with ValueError —
    compilation is the gate — instead of crashing on a type it never
    expected."""
    def path_of(name):
        return Path(cwd) / name if cwd else Path(name)

    components = {}
    for name in LANGUAGE_POLICIES:
        if not path_of(name).is_file():
            continue
        policy = tomllib.loads(path_of(name).read_text(encoding="utf-8"))
        owned = []
        for row in policy.get("modules", []):
            if not isinstance(row, dict) or not isinstance(row.get("path"), str):
                raise ValueError(f"{name}: every [[modules]] row needs a string path")
            owned.append(row["path"].rstrip("/"))
        table = policy.get("components", {})
        if not isinstance(table, dict):
            raise ValueError(f"{name}: [components] must be a table")
        for component, source in table.items():
            if not (isinstance(source, str) and path_of(source).is_file()
                    and any(source == base or source.startswith(base + "/")
                            for base in owned)):
                raise ValueError(f"{name}: component '{component}' must name an "
                                 f"existing file inside a declared module path")
            components[component] = source
    return components


def _owned_source_files(cwd=None):
    """Files owned by root policies: Tach module files plus convention
    [components] rows validated exactly as the catalog validates them —
    an existing file inside a declared module path — so routing and the
    catalog agree on ownership. A type-malformed convention policy is
    refused whole: routing contributes nothing from it, exactly as the
    catalog refuses it, and its components route FULL — compilation is
    the gate, and routing never crashes on a policy it cannot read."""
    def path_of(name):
        return Path(cwd) / name if cwd else Path(name)

    owned = set()
    try:
        if path_of("tach.toml").is_file():
            policy = tomllib.loads(path_of("tach.toml").read_text(encoding="utf-8"))
            owned |= {row["path"].replace(".", "/") + ".py"
                      for row in policy.get("modules", []) if isinstance(row, dict)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    for name in LANGUAGE_POLICIES:
        try:
            if not path_of(name).is_file():
                continue
            policy = tomllib.loads(path_of(name).read_text(encoding="utf-8"))
            rows = policy.get("modules", [])
            if any(not isinstance(row, dict) or not isinstance(row.get("path"), str)
                   for row in rows):
                # The catalog refuses this policy outright; routing must
                # not bless a subset of its rows — the whole convention
                # contributes nothing and its components route FULL.
                continue
            bases = [row["path"].rstrip("/") for row in rows]
            component_rows = policy.get("components", {})
            if not isinstance(component_rows, dict) or any(
                    not isinstance(source, str) for source in component_rows.values()):
                # The catalog refuses a type-malformed [components] row
                # exactly as it refuses a malformed [[modules]] row:
                # routing must not bless the surviving rows of a policy the
                # catalog rejects — the whole convention contributes nothing
                # and its components route FULL. A well-typed row whose
                # file is stale still skips individually: existence is
                # per-row data, not a policy type error.
                continue
            for source in component_rows.values():
                if (path_of(source).is_file()
                        and any(source == base or source.startswith(base + "/")
                                for base in bases)):
                    owned.add(source)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return owned


def catalog():
    revision = clean_revision()
    if not Path("tach.toml").is_file() and not any(
            Path(name).is_file() for name in LANGUAGE_POLICIES):
        raise ValueError("No recognized ownership policy at the root: declare "
                         "Tach modules or a language-convention policy.")
    modules = {}
    if Path("tach.toml").is_file():
        policy = tomllib.loads(Path("tach.toml").read_text(encoding="utf-8"))
        modules = {row["path"]: row["path"].replace(".", "/") + ".py"
                   for row in policy["modules"]}
    modules.update(_native_components())
    tracked = git("ls-files", "-z", "--", "*.py").rstrip("\0").split("\0")
    roots = sorted({p.split("/")[0] for p in [*modules.values(), *tracked] if p} | {"tests"})
    flags = [arg for root in roots for arg in ("--only-dir", root)]
    trail("build", "--strict", "--no-gitignore", "--no-ignore", *flags)
    nodes = json.loads(Path("graft/.graph/wiring.json").read_text(encoding="utf-8"))["nodes"]
    observed = {n["path"] for n in nodes if n["kind"] == "file"}
    missing = set(modules.values()) - observed
    unmanaged = {p for p in observed if p.endswith(".py") and not p.startswith("tests/")
                 and not p.endswith("/__init__.py")} - set(modules.values())
    if missing or unmanaged:
        raise ValueError(f"Resolve policy/graph disagreement: missing={missing}, "
                         f"unmanaged={unmanaged}")
    return Catalog(version=1, revision=revision, modules=modules)


def _context(query, cat):
    if not query.strip() or len(query) > 1000 or query.startswith("-"):
        raise ValueError("Provide a short search phrase.")
    hits = json.loads(trail("ask", query, ".", "--json", "--source", "-n", "6"))["hits"]
    return [{"pointer": h["pointer"], "title": h["title"][:120],
             "code": h.get("code", "")[:650], "revision": cat.revision,
             "reason": "Trail query match"} for h in hits if h.get("pointer")]


def get_context(query):
    return _context(query, catalog())


def ticket_digest(ticket):
    return hashlib.sha256(json.dumps(ticket.model_dump(), sort_keys=True).encode()).hexdigest()


def _validate_review(review, ticket, revision, scope):
    if review.revision != revision or review.ticket_digest != ticket_digest(ticket):
        raise ValueError("Review belongs to a different revision or ticket")
    if review.intent_review and review.intent_review.example_requirement not in ticket.requirements:
        raise ValueError("Intent review example is not linked to a ticket requirement")
    for path in review.extra_paths:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", path) or any(
            part in ("", ".", "..", "node_modules", "__pycache__") or part.startswith(".")
            for part in path.split("/")
        ):
            raise ValueError(f"Invalid repository path: {path}")
    if not (set(review.public_api) | set(review.file_digests)) <= (scope | set(review.extra_paths)):
        raise ValueError("Reviewed interface outside approved files")
    protected = {p for p in review.extra_paths if not p.endswith(".py") or p.startswith("tests/")}
    if not protected <= review.file_digests.keys():
        raise ValueError("Policy, configuration and test changes require reviewed file digests")
    if any(not re.fullmatch("[a-f0-9]{64}", digest) for digest in
           [*review.public_api.values(), *review.file_digests.values()]):
        raise ValueError("Expected SHA-256 of approved interface")


STRUCTURAL_CHECKS = ("requirement links", "scope")
DEFAULT_CHECKS = ("tach", "pytest", "requirement links", "scope", "doc_gates", "ruff")


def check_commands(report, cases=None):
    """Named subprocess checks a compiled contract can request, run in the
    candidate worktree. A check is any command that exits nonzero on
    violation, so adapters stay pluggable rows rather than core structure:
    the Python gates and the documentation gate are this repository's
    defaults, and language-specific gates are registered rows that a
    project's tickets declare, such as the Godot boundary adapter under
    the root godot.toml convention. Evidence rows (pytest, godot_cases)
    also write case reports to harness-controlled paths, so verification
    resolves requirement links against observed cases, never claims. Rows
    the ticket itself declares run during verification under the
    ``ARCHFORGE_EXPLICIT_CHECK=1`` environment marker, so a language adapter
    can fail closed when an explicitly required runner is unconfigured
    while unmarked default rows keep the lenient empty-evidence behavior."""
    tach = BIN / ("tach.exe" if os.name == "nt" else "tach")
    ruff = BIN / ("ruff.exe" if os.name == "nt" else "ruff")
    if cases is None:
        cases = report.with_suffix(".cases.json")
    return {
        "tach": [str(tach), "check"],
        "pytest": [sys.executable, "-m", "pytest", "-q", "--junitxml", str(report)],
        # Registered rows resolve their adapter scripts from the Archforge
        # installation, not from the candidate: a verified attempt is never
        # required to vendor this repository's tooling.
        "doc_gates": [sys.executable, str(INSTALL / "scripts/doc_catalog.py"),
                      "check", "."],
        "godot_boundaries": [sys.executable,
                             str(INSTALL / "scripts/godot_boundaries.py"), ".",
                             "--policy", "godot.toml"],
        "ruff": [str(ruff), "check", ".", "--config", "ruff.toml"],
        "gdlint": [sys.executable, str(INSTALL / "scripts/godot_check.py"), "lint", ".",
                   "--policy", "godot.toml"],
        "godot_cases": [sys.executable, str(INSTALL / "scripts/godot_check.py"), "cases", ".",
                        "--policy", "godot.toml", "--report", str(cases)],
    }


def _default_checks():
    """Convention-composed defaults: a Tach policy brings the Python rows and
    a root language convention brings that language's rows, so a project's
    contract carries the gates its own world can actually run. Repositories
    with only tach.toml keep the historical list exactly; the catalog refuses
    a root with no recognized policy at all."""
    rows = []
    if Path("tach.toml").is_file():
        rows.extend(DEFAULT_CHECKS)
    if Path("godot.toml").is_file():
        rows.extend(("gdlint", "godot_cases"))
    return rows


def _acceptance_file(ticket, modules):
    """The acceptance case file follows the ticket's components: a ticket
    whose every component resolves to one non-Python extension gets a native
    case file; Python and mixed tickets keep the pytest file."""
    ext, suffixes = ".py", {Path(modules[c]).suffix for c in ticket.components}
    if len(suffixes) == 1:
        only = suffixes.pop()
        if only.startswith(".") and only != ".py":
            ext = only
    return "tests/test_" + ticket.id.lower().replace("-", "_") + ext


def compile_ticket(ticket, review=None):
    """Compile a revision-bound contract. The check list is frozen at compile
    time: a ticket that changes the compiler itself is therefore verified
    against the pre-change list, and the next compiled contract exercises
    the change. Acceptance tests carry the proof across that boundary."""
    structural = set(ticket.checks) & set(STRUCTURAL_CHECKS)
    if structural:
        raise ValueError(f"Structural checks are not ticket-declarable: {sorted(structural)}")
    commands = check_commands(Path("pytest.xml"))
    unknown = set(ticket.checks) - commands.keys()
    if unknown:
        raise ValueError(f"Unknown check names: {sorted(unknown)}")
    cat = catalog()
    modules = dict(cat.modules)
    if review:
        for component in set(ticket.components) - modules.keys():
            path = component.replace(".", "/") + ".py"
            if (path in review.extra_paths and "tach.toml" in review.extra_paths
                    and not Path(path).exists()):
                modules[component] = path
    if ticket.unknowns or set(ticket.components) - modules.keys():
        raise ValueError("Resolve unknowns and component references "
                         "before compilation.")
    acceptance = _acceptance_file(ticket, modules)
    if Path(acceptance).exists():
        raise ValueError("Ticket needs a fresh acceptance test file.")
    scope = {modules[c] for c in ticket.components} | {acceptance}
    if (Path("tickets") / f"{ticket.id}.json").is_file() and Path(DOC_CATALOG).is_file():
        # Landing a tracked ticket's acceptance file changes its derived
        # documentation row, so the regenerated catalog stays inside approved
        # scope; the doc_gates check still holds it to derived freshness.
        scope.add(DOC_CATALOG)
    if review:
        # A review is the FULL marker, so new reviewed work leaves nothing
        # for a fresh engineer to recover unless the architect's challenge
        # rides with it. Pre-challenge contracts stay readable: the Task
        # schema keeps the field optional and only compile refuses to omit.
        if review.intent_review is None:
            raise ValueError("Reviewed work requires the architect's intent challenge")
        _validate_review(review, ticket, cat.revision, scope)
        scope.update(review.extra_paths)
        # One row per reviewed compile: whether the architect's challenge was
        # carried and to which requirement. Recorded so a later policy can
        # measure whether the intent-challenge band is drawn right before
        # promotion.
        _record({"decision": "intent_review", "ticket": ticket.id,
                 "carried": review.intent_review is not None,
                 "requirement": review.intent_review.example_requirement})
    elif profile(sorted(scope)) == "FULL":
        # Routing already sends multi-component and public-contract work to
        # FULL; compilation must not let the same work shed its review
        # obligation by arriving without the review object. The gate profiles
        # the exact scope the task freezes — including the regenerated
        # catalog a tracked ticket's landing produces — so compilation and
        # the final recheck of the actual diff classify the same change list.
        raise ValueError("FULL-routed work requires the architect's reviewed challenge")
    task = Task(version=1, ticket=ticket, revision=cat.revision,
                scope=sorted(scope), review=review,
                acceptance_file=acceptance,
                checks=list(dict.fromkeys((*_default_checks(), *ticket.checks))),
                evidence=_context(ticket.intent, cat))
    if clean_revision() != cat.revision:
        raise ValueError("Source revision changed during compilation.")
    data = task.model_dump_json(indent=2).encode()
    digest = hashlib.sha256(data).hexdigest()
    path = Path(".harness/compiled") / (digest + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as f:
            f.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError("Compiled artifact digest mismatch.") from None
    return {"contract": digest, "task": task.model_dump()}


def profile(paths):
    if not paths:
        return "FULL"
    if all(p == "README.md" or re.fullmatch(r"docs/usage/[\w-]+\.md", p) for p in paths):
        return "FAST"
    if any(re.search(r"(^|/)conftest\.py$", p) for p in paths):
        # Shared test setup changes how every test in the suite is collected
        # and run; ordinary new test files stay on the lightweight path.
        return "FULL"
    # Test source files of a managed language are routine work;
    # configuration under tests/ steers collection and stays FULL.
    managed = {".py"} | set(_surface_commands())
    components = {p for p in paths
                  if not (p.startswith("tests/") and Path(p).suffix in managed)}
    if (len(components) <= 1 and components <= _owned_source_files()
            and all(p in components or (p.startswith("tests/")
                                        and Path(p).suffix in managed) for p in paths)):
        return "STANDARD"
    return "FULL"


class DecisionProvider(Protocol):
    def decide(self, paths: list[str], allowed_actions: list[str]) -> dict: ...


class RuleProvider:
    def decide(self, paths, allowed_actions):
        action = profile(paths)
        if action not in allowed_actions:
            raise ValueError(f"Mandatory profile {action} is unavailable")
        return {"choice": action, "provider": "rules-v1", "scores": {action: 1},
                "evidence": paths}


class AdvisoryProvider(Protocol):
    def decide(self, request: str, allowed_actions: list[str]) -> dict: ...


def diff_paths(base, cwd=None):
    data = run("git", "diff", "--name-only", "--no-renames", "-z", base, "--", cwd=cwd).stdout
    extra = run("git", "ls-files", "--others", "--exclude-standard", "-z", cwd=cwd).stdout
    return sorted(set(filter(None, (data + extra).split("\0"))))


def public_api_digest(source):
    """Fingerprint public Python definitions, class fields and callable signatures."""
    def surface(body):
        entries = []
        for node in body:
            name = getattr(node, "name", "")
            if name.startswith("_") and name != "__init__":
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node.body = [ast.Pass()]
                entries.append(ast.dump(node))
            elif isinstance(node, ast.ClassDef):
                members = surface(node.body)
                node.body = [ast.Pass()]
                entries.append((ast.dump(node), members))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if not node.target.id.startswith("_"):
                    entries.append(ast.dump(node))
            elif isinstance(node, ast.Assign):
                names = sorted({part.id for target in node.targets for part in ast.walk(target)
                                if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)
                                and not part.id.startswith("_")})
                if names:
                    entries.append(("bindings", names))
                if any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
                    entries.append(ast.dump(node))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                # An explicit re-export (`import m as m`, `from p import n as n`)
                # is public surface; plain internal imports are not.
                reexported = sorted(a.asname for a in node.names if a.asname == a.name)
                if reexported:
                    entries.append(("reexports", getattr(node, "module", None),
                                    getattr(node, "level", 0), reexported))
        return entries
    return hashlib.sha256(json.dumps(surface(ast.parse(source).body)).encode()).hexdigest()


def _surface_commands():
    """Public-surface adapters by file extension: the harness fingerprints
    Python in-core and delegates a language-convention extension to its
    adapter script, which reads the source on stdin and prints the digest."""
    return {".gd": [sys.executable, str(INSTALL / "scripts/godot_check.py"), "surface"]}


def surface_digest(path, source):
    """Fingerprint a source file's public surface, dispatching by extension:
    Python through public_api_digest, a language-convention extension through
    its adapter row. A review approves a surface change with the same digest
    regardless of language; an extension without an adapter has no surface."""
    if path.endswith(".py"):
        return public_api_digest(source)
    command = _surface_commands().get(Path(path).suffix)
    if command is None:
        return None
    result = run(*command, input=source, check=False)
    if result.returncode:
        raise ValueError((result.stdout + result.stderr)[-4000:])
    return result.stdout.strip()


def _api_changes(task, revision, paths, attempt):
    problems = []
    managed = {".py"} | set(_surface_commands())
    for path in paths:
        if path.startswith("tests/") or Path(path).suffix not in managed:
            continue
        sources = []
        for ref in (task.revision, revision):
            blob = run("git", "show", f"{ref}:{path}", cwd=attempt, check=False)
            sources.append(blob.stdout if blob.returncode == 0 else "")
        try:
            before, after = (surface_digest(path, source) for source in sources)
        except (SyntaxError, ValueError) as exc:
            problems.append(f"Invalid source in {path}: {exc}")
            continue
        if before != after and (task.review is None or task.review.public_api.get(path) != after):
            problems.append(f"Unapproved public interface change in {path}: {after}")
    return problems


def demonstrates_defect(evidence):
    """A baseline observation establishes a requested defect only when every
    receipt-linked acceptance node exists and fails on it. A suite exit caused
    by an unrelated test, a collection failure or a skipped example cannot."""
    linked = [node for nodes in evidence["links"].values() for node in nodes]
    skipped = set(evidence.get("skipped", ()))
    return bool(linked) and all(node not in skipped
                               and evidence["tests"].get(node) is False for node in linked)


def _removed_acceptance(base, paths):
    """Acceptance files of tracked tickets deleted by the actual diff. Removing
    an acceptance case deletes the evidence for a reviewed obligation, so
    routing asks for a FULL review of what that obligation loses."""
    deletions = {p for p in paths if p.startswith("tests/") and not Path(p).exists()
                 and not run("git", "show", f"{base}:{p}", check=False).returncode}
    removed = set()
    if not deletions or not Path("tickets").is_dir():
        return removed
    for ticket_path in sorted(Path("tickets").glob("*.json")):
        try:
            ticket = Ticket.model_validate_json(ticket_path.read_bytes())
        except ValidationError:
            removed |= deletions  # fail closed: an unreadable ticket may own it
            continue
        # Acceptance files exist per language: match every extension the
        # ticket's components could produce, not only the Python one.
        stem = "tests/test_" + ticket.id.lower().replace("-", "_") + "."
        removed.update(deletion for deletion in deletions if deletion.startswith(stem))
    return removed


def recheck(base):
    paths = diff_paths(base)
    result = RuleProvider().decide(paths, ["FAST", "STANDARD", "FULL"])
    removed = _removed_acceptance(base, paths)
    if removed and result["choice"] != "FULL":
        result.update(choice="FULL", scores={"FULL": 1},
                      reason=f"Removed ticket acceptance coverage: {sorted(removed)}")
        return result
    if result["choice"] == "STANDARD":
        for path in paths:
            if path.startswith("tests/"):
                continue
            before = run("git", "show", f"{base}:{path}", check=False)
            try:
                after = Path(path).read_text(encoding="utf-8") if Path(path).exists() else ""
                changed = surface_digest(path, before.stdout) != surface_digest(path, after)
            except (SyntaxError, UnicodeError, ValueError):
                changed = True
            if changed:
                result.update(choice="FULL", scores={"FULL": 1},
                          reason=f"Public interface changed: {path}")
                break
    return result


ADVISORY_PROFILES = ("FAST", "STANDARD", "FULL")


def _observed_impact(base):
    if _removed_acceptance(base, diff_paths(base)):
        return "FULL"
    for path in diff_paths(base):
        if path.startswith("tests/"):
            continue
        before = run("git", "show", f"{base}:{path}", check=False)
        try:
            after = Path(path).read_text(encoding="utf-8") if Path(path).exists() else ""
            changed = surface_digest(path, before.stdout) != surface_digest(path, after)
        except (SyntaxError, UnicodeError, ValueError):
            changed = True
        if changed:
            return "FULL"
    return None


def _predict(request, provider):
    if provider is None:
        return None, None, "model_unavailable"
    try:
        raw = provider.decide(request, list(ADVISORY_PROFILES))
    except Exception as exc:
        return None, None, f"provider_failed ({type(exc).__name__})"
    identity = raw.get("provider") if isinstance(raw, dict) else None
    prediction = raw.get("choice") if isinstance(raw, dict) else None
    if prediction not in ADVISORY_PROFILES:
        return None, identity, "invalid_response"
    return prediction, identity, None


def _record(row):
    path = Path(".harness/decisions.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def assess(request, paths, base=None, provider=None):
    """Advisory assessment of a request against its intended paths: the floor
    is the routing profile promoted by observed interface impact, the advisory
    provider is consulted only for an ambiguous STANDARD on non-test source
    paths, and the recommendation never falls below the floor."""
    paths = list(paths)
    impact = _observed_impact(base) if base is not None else None
    path_rule = profile(paths)
    floor = max(path_rule, impact, key=ADVISORY_PROFILES.index) if impact is not None else path_rule
    tests_only = bool(paths) and all(p.startswith("tests/") for p in paths)
    row = {"request": request, "paths": paths, "observed": impact, "floor": floor,
               "recommendation": floor, "provider": None, "prediction": None,
               "abstained": False, "abstention_reason": None, "disagreement": False}
    if floor == "STANDARD" and not tests_only:
        prediction, identity, reason = _predict(request, provider)
        row.update(provider=identity, prediction=prediction,
                   abstained=prediction is None, abstention_reason=reason,
                   disagreement=prediction is not None and prediction != floor)
        if prediction is not None:
            row["recommendation"] = max(floor, prediction, key=ADVISORY_PROFILES.index)
    _record(row)
    return row


def verify(contract, attempt, receipt):
    if not re.fullmatch("[0-9a-f]{64}", contract):
        raise ValueError("Expected compiler digest.")
    data = (Path(".harness/compiled") / (contract + ".json")).read_bytes()
    if hashlib.sha256(data).hexdigest() != contract:
        raise ValueError("Compiled contract was modified.")
    task = Task.model_validate_json(data)
    revision = clean_revision(attempt)
    run("git", "merge-base", "--is-ancestor", task.revision, revision, cwd=attempt)
    paths = diff_paths(task.revision, attempt)
    problems = []
    if set(paths) - set(task.scope) or task.acceptance_file not in paths:
        problems.append("Scope violation or missing new acceptance file")
    if not problems:
        problems.extend(_api_changes(task, revision, paths, attempt))
        for path, digest in (task.review.file_digests.items() if task.review else ()):
            candidate = Path(attempt) / path
            content = candidate.read_bytes() if candidate.is_file() else b""
            if hashlib.sha256(content).hexdigest() != digest:
                problems.append(f"File differs from reviewed content: {path}")
        if task.review and "tach.toml" in task.review.extra_paths:
            try:
                policy = tomllib.loads((Path(attempt) / "tach.toml").read_text(encoding="utf-8"))
                declared = {m["path"] for m in policy["modules"]}
                present = {name for name in declared if
                           (Path(attempt) / (name.replace(".", "/") + ".py")).is_file()}
                missing = set(task.ticket.components) - present
                if missing:
                    problems.append(f"Candidate policy omits required components: "
                                    f"{sorted(missing)}")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                problems.append(f"Invalid candidate policy: {exc}")
    links = receipt.requirement_test_links
    if set(links) != set(task.ticket.requirements):
        problems.append("Requirement IDs differ from the compiled contract")
    tests, skipped = {}, []
    junit, native = {}, {}
    junit_skipped, native_skipped = [], []
    checks = {}
    if not problems:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "pytest.xml"
            commands = check_commands(report)
            # A row the ticket declares is an assertion about the project,
            # not a convention default: it runs marked, so a language
            # adapter can fail closed when its runner is unconfigured —
            # an explicitly required check must not ride the lenient
            # empty-evidence path a default row takes.
            explicit = set(task.ticket.checks)
            # The reserved marker is set per row from THIS contract alone: a
            # caller that is itself a marked row must not leak the marker
            # into a nested verification's default rows and flip an
            # unmarked contract from pass to fail.
            base_env = {k: v for k, v in os.environ.items()
                       if k != "ARCHFORGE_EXPLICIT_CHECK"}
            marked_env = {**base_env, "ARCHFORGE_EXPLICIT_CHECK": "1"}
            for name in task.checks:
                if name in STRUCTURAL_CHECKS:
                    continue
                if name not in commands:
                    problems.append(f"Unknown contract check: {name}")
                    continue
                result = run(*commands[name], cwd=attempt, check=False,
                             env=marked_env if name in explicit else base_env)
                checks[name] = {"exit": result.returncode,
                                "output": (result.stdout + result.stderr)[-3000:]}
                # Exit 5 is pytest's empty suite: the row had nothing to
                # judge (a mixed project with no Python test files), so it
                # is recorded, never failed. Requirement links still demand
                # the acceptance file's own evidence, so a Python
                # acceptance file that collects no test cannot slip through.
                # The exemption never applies to a row the ticket explicitly
                # declares — a contract that requires pytest asserts Python
                # evidence exists.
                if result.returncode and not (name == "pytest"
                                              and result.returncode == 5
                                              and name not in explicit):
                    problems.append(f"{name} failed")
            if report.exists():
                for case in ElementTree.parse(report).iter("testcase"):
                    # pytest folds class-based nodes into a dotted classname,
                    # so derive every file/node split and keep the ones that
                    # match a collected file: `file.py::Class::test` receipt
                    # nodes then resolve to the exact collected node.
                    segments = (case.get("classname") or "").split(".")
                    name = case.get("name") or ""
                    keys = ["/".join(segments[:i]) + ".py::"
                            + "::".join([*segments[i:], name])
                            for i in range(1, len(segments) + 1)]
                    present = [key for key in keys
                               if (Path(attempt) / key.split("::")[0]).is_file()]
                    is_skipped = case.find("skipped") is not None
                    for key in (present or keys[-1:]):
                        junit[key] = not any(case.find(x) is not None
                                             for x in ("error", "skipped", "failure"))
                        if is_skipped:
                            junit_skipped.append(key)
            cases_report = report.with_suffix(".cases.json")
            if cases_report.exists():
                # A native evidence row wrote its case report. Validate the
                # whole report before admitting anything: a report the
                # adapter rejects can neither satisfy a link nor establish a
                # defect, so one malformed entry cannot smuggle in the
                # observations beside it. The row's own exit code is the
                # malformed-report gate; this harvest only reads valid ones.
                try:
                    rows = json.loads(
                        cases_report.read_text(encoding="utf-8"))["cases"]
                except (OSError, ValueError, TypeError, KeyError):
                    rows = None
                if (isinstance(rows, list) and all(isinstance(row, dict)
                        and isinstance(row.get("id"), str) and row["id"]
                        and row.get("status") in ("passed", "failed", "skipped")
                        for row in rows)
                        and len({row["id"] for row in rows}) == len(rows)):
                    for row in rows:
                        native[row["id"]] = row["status"] == "passed"
                        if row["status"] == "skipped":
                            native_skipped.append(row["id"])
            # Requirement links bind to the evidence producer of the acceptance
            # file: a native case report cannot satisfy a Python acceptance case,
            # and pytest cannot satisfy a native one.
            tests, skipped = ((junit, junit_skipped)
                              if task.acceptance_file.endswith(".py")
                              else (native, native_skipped))
            for req, nodes in links.items():
                if not nodes or not all(n.startswith(task.acceptance_file + "::")
                                       and tests.get(n) for n in nodes):
                    problems.append(f"{req} lacks passing linked acceptance tests")
    if clean_revision(attempt) != revision:
        problems.append("Revision changed during checks")
    return {"contract": contract, "revision": revision, "base": task.revision,
            "intent": task.ticket.intent, "requirements": task.ticket.requirements,
            "intent_review": (task.review.intent_review.model_dump()
                              if task.review and task.review.intent_review else None),
            "links": links, "changed": paths, "checks": checks,
            "tests": tests, "skipped": sorted(set(skipped)),
            "problems": problems, "passed": not problems}


def cli():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="op", required=True)
    for name, args in {"route":["paths"], "recheck":["base"], "assess":["request","paths","--base"],
                       "schema":[], "catalog":[], "context":["query"], "compile":["ticket"],
                       "ticket-digest":["ticket"], "api-digest":["source"],
                       "verify":["contract","attempt","receipt"]}.items():
        p = sub.add_parser(name)
        if name == "compile":
            p.add_argument("--review",
                           help="Reviewer-owned, revision-bound architecture delta JSON")
        for arg in args:
            p.add_argument(arg, nargs="+" if arg == "paths" else None)
    args = parser.parse_args()
    if args.op == "route":
        result = RuleProvider().decide(args.paths, ["FAST","STANDARD","FULL"])
    elif args.op == "recheck":
        result = recheck(args.base)
    elif args.op == "assess":
        result = assess(args.request, args.paths, base=args.base)
    elif args.op == "catalog":
        result = catalog().model_dump()
    elif args.op == "schema":
        models = (Ticket, Catalog, IntentReview, ReviewedDelta, Task, Receipt)
        result = {m.__name__: m.model_json_schema() for m in models}
    elif args.op == "context":
        result = get_context(args.query)
    elif args.op in ("compile", "ticket-digest"):
        ticket = Ticket.model_validate_json(Path(args.ticket).read_bytes())
        if args.op == "ticket-digest":
            result = ticket_digest(ticket)
        else:
            review = (ReviewedDelta.model_validate_json(Path(args.review).read_bytes())
                      if args.review else None)
            result = compile_ticket(ticket, review)
    elif args.op == "api-digest":
        source = Path(args.source).read_text(encoding="utf-8")
        result = surface_digest(args.source, source)
        if result is None:
            raise ValueError(f"No public-surface adapter for {args.source}")
    else:
        receipt = Receipt.model_validate_json(Path(args.receipt).read_bytes())
        result = verify(args.contract, args.attempt, receipt)
    print(json.dumps(result, indent=2))
    return int(result.get("passed") is False) if isinstance(result, dict) else 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
