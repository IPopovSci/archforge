"""Cross-stage regressions from the Archforge design review."""
import contextlib
import hashlib
import json
import runpy
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

import harness
from fixture import combat
from scripts import doc_catalog, live_fixture

ROOT = Path(__file__).resolve().parents[1]
CATALOG = Path("docs/usage/catalog.md")
TICKET = harness.Ticket(
    version=1, id="AUDIT-1", intent="Return the item count", components=["items"],
    actions=["fix_behavior"], requirements={"REQ-COUNT": "An empty collection counts zero"},
    unknowns=[],
)


def test_versioned_tickets_match_their_schema_and_filename():
    paths = sorted((ROOT / "tickets").glob("*.json"))
    assert paths
    for path in paths:
        ticket = harness.Ticket.model_validate_json(path.read_bytes())
        assert ticket.id == path.stem, path


@pytest.mark.parametrize("versioned_ticket", [True, False],
                         ids=["tracked-ticket-catalog", "pytest-class-receipt"])
def test_full_contract_can_verify_passing_acceptance(project, commit, versioned_ticket):
    # External intent keeps the class-node case independent of catalog status changes.
    review = None
    if versioned_ticket:
        Path("tickets").mkdir()
        Path("tickets/AUDIT-1.json").write_text(TICKET.model_dump_json())
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    if versioned_ticket:
        # The tracked ticket's landing regenerates its catalog row, which
        # routes FULL, so the compile carries the architect's challenge.
        review = harness.ReviewedDelta(
            version=1, revision=harness.clean_revision(),
            ticket_digest=harness.ticket_digest(TICKET),
            rationale="Approve the tracked ticket's reviewed landing",
            extra_paths=[], public_api={},
            intent_review=harness.IntentReview(
                version=1, affected="Callers reading the item count",
                preserve="A non-empty collection still counts its items",
                incomplete="A count that also changes what an empty collection returns",
                example_requirement="REQ-COUNT",
                example="An empty collection counts zero through the approved change"))
    compiled = harness.compile_ticket(TICKET, review)
    attempt = project.parent / "attempt"
    harness.git("worktree", "add", "--detach", str(attempt), compiled["task"]["revision"])
    acceptance = compiled["task"]["acceptance_file"]
    if versioned_ticket:
        body = "def test_empty():\n    assert count([]) == 0\n"
        node = "test_empty"
    else:
        body = "class TestCount:\n    def test_empty(self):\n        assert count([]) == 0\n"
        node = "TestCount::test_empty"
    (attempt / acceptance).parent.mkdir(exist_ok=True)
    (attempt / acceptance).write_text("from items import count\n\n\n" + body)
    if CATALOG.as_posix() in compiled["task"]["scope"]:
        harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".", cwd=attempt)
    commit(attempt, "exercise empty collection")
    receipt = harness.Receipt(version=1, requirement_test_links={
        "REQ-COUNT": [f"{acceptance}::{node}"],
    })
    result = harness.verify(compiled["contract"], attempt, receipt)
    assert result["passed"], (result["problems"], result["tests"])


def test_catalog_requires_evidence_to_label_ticket_verified(project):
    Path("tickets").mkdir()
    Path("tickets/AUDIT-1.json").write_text(TICKET.model_dump_json())
    Path("tests/test_audit_1.py").write_text("def test_empty():\n    assert False\n")
    catalog = doc_catalog.render(doc_catalog.build(project), "0" * 40)
    ticket_row = next(line for line in catalog.splitlines() if line.startswith("| AUDIT-1 |"))
    assert "verified" not in [cell.strip().lower() for cell in ticket_row.split("|")], ticket_row


def test_removing_explicit_python_reexport_changes_public_interface():
    before = "from pathlib import Path as Path\n"
    assert harness.public_api_digest(before) != harness.public_api_digest("")


def test_approved_new_module_is_introduced_after_the_contract_baseline(project, commit):
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline without inventory")
    base = harness.clean_revision()
    attempt = project.parent / "proposal"
    harness.git("worktree", "add", "--detach", str(attempt), base)
    ticket = TICKET.model_copy(update={"components": ["inventory"]})
    source = "def count(items): return len(items)\n"
    (attempt / "inventory.py").write_text(source)
    with (attempt / "tach.toml").open("a") as policy:
        policy.write('[[modules]]\npath="inventory"\ndepends_on=[]\n')
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".", cwd=attempt)
    policy_paths = ["tach.toml", CATALOG.as_posix()]
    review = harness.ReviewedDelta(
        version=1, revision=base, ticket_digest=harness.ticket_digest(ticket),
        rationale="Approve the inventory component and its public count function",
        extra_paths=["inventory.py", *policy_paths],
        public_api={"inventory.py": harness.public_api_digest(source)},
        file_digests={p: hashlib.sha256((attempt / p).read_bytes()).hexdigest()
                      for p in policy_paths},
        intent_review=harness.IntentReview(
            version=1, affected="Callers importing the new inventory module",
            preserve="The existing items count keeps its current signature",
            incomplete="A module that counts without its own reviewed policy row",
            example_requirement="REQ-COUNT",
            example="An empty collection counts zero through the reviewed module"),
    )
    compiled = harness.compile_ticket(ticket, review)
    acceptance = compiled["task"]["acceptance_file"]
    (attempt / acceptance).parent.mkdir(exist_ok=True)
    (attempt / acceptance).write_text(
        "from inventory import count\n\n\ndef test_count():\n    assert count([]) == 0\n"
    )
    commit(attempt, "introduce reviewed module and its acceptance test")
    receipt = harness.Receipt(version=1, requirement_test_links={
        "REQ-COUNT": [f"{acceptance}::test_count"],
    })
    result = harness.verify(compiled["contract"], attempt, receipt)
    assert result["passed"], result["problems"]
    assert result["base"] == base and "inventory.py" in result["changed"]


def test_staggered_example_distinguishes_refresh_from_independent_expiry(monkeypatch):
    # Both designs stack damage. Refreshing every timer changes a later turn.
    template = ROOT / "examples/test_feat_042.py.in"
    monkeypatch.setattr(combat, "apply_poison",
                        lambda entity: replace(entity, poison=(5,) * (len(entity.poison) + 1)))
    examples = runpy.run_path(str(template))
    examples["test_additive"]()
    with pytest.raises(AssertionError):
        examples["test_staggered_expiry"]()

    monkeypatch.setattr(combat, "apply_poison",
                        lambda entity: replace(entity, poison=(*entity.poison, 5)))
    runpy.run_path(str(template))["test_staggered_expiry"]()


def test_unrelated_baseline_failure_cannot_start_a_repair(project, commit, monkeypatch):
    # Exercise the live fixture and real verifier with local answers for the roles.
    for directory in ("fixture", "examples", "tickets"):
        Path(directory).mkdir()
    for relative in ("fixture/entities.py", "fixture/turn_lifecycle.py", "fixture/combat.py",
                     "tickets/FEAT-042.json", "examples/receipt.json",
                     "examples/test_feat_042.py.in"):
        shutil.copyfile(ROOT / relative, relative)
    source = Path("fixture/combat.py")
    source.write_text(source.read_text().replace("poison=(5,)", "poison=(*entity.poison, 5)"))
    Path("tests/test_unrelated.py").write_text("def test_unrelated():\n    assert False\n")
    with Path("tach.toml").open("a") as policy:
        for name in ("entities", "combat", "turn_lifecycle"):
            deps = '["fixture.entities"]' if name != "entities" else "[]"
            policy.write(f'[[modules]]\npath="fixture.{name}"\ndepends_on={deps}\n')
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "working poison behavior and unrelated failing test")

    requested = []

    def answer(role, task, prompt, *, schema):
        phase = schema.name.split(".")[0]
        requested.append(phase)
        if phase == "intent":
            return json.dumps({"ticket": json.loads(Path("tickets/FEAT-042.json").read_text()),
                "intent_review": {"version": 1,
                    "affected": "A caller staggering poison applications",
                    "preserve": "Each application deals one additional damage per turn",
                    "incomplete": "Refresh every active stack's timer on each new application",
                    "example_requirement": "REQ-042-B",
                    "example": "test_staggered_expiry: a stack applied after one turn "
                               "expires independently, five turns after its own "
                               "application; health == [17, 15, 13, 11, 10, 10]"}}), {}
        if phase == "proposal":
            return json.dumps({"material": False, "rationale": "Behavioral check"}), {}
        raise ValueError("Fixture stops at the first unexpected role request")

    monkeypatch.setattr(live_fixture, "invoke", answer)
    with contextlib.suppress(ValueError):
        live_fixture.main()
    (baseline,) = Path(".harness/live").glob("*/red.json")
    evidence = json.loads(baseline.read_text())
    assert evidence["checks"]["pytest"]["exit"] == 1
    assert all(evidence["tests"][node] for nodes in evidence["links"].values() for node in nodes)
    assert evidence["tests"]["tests/test_unrelated.py::test_unrelated"] is False
    assert "implementation" not in requested, "An unrelated failure started a repair"


@pytest.mark.parametrize("change", ["remove-ticket-acceptance", "add-local-regression",
                                     "remove-ordinary-test"])
def test_recheck_weighs_test_changes_by_obligation(project, commit, change):
    Path("tickets").mkdir()
    Path("tickets/AUDIT-1.json").write_text(TICKET.model_dump_json())
    acceptance = Path("tests/test_audit_1.py")
    acceptance.write_text("from items import count\n\ndef test_empty(): assert count([]) == 0\n")
    ordinary = Path("tests/test_items.py")
    if change == "remove-ordinary-test":
        ordinary.write_text("from items import count\n\ndef test_one(): assert count([1]) == 1\n")
    commit(project, "versioned ticket with acceptance coverage")
    base = harness.clean_revision()
    if change == "remove-ticket-acceptance":
        acceptance.unlink()
        expected = "FULL"
    elif change == "add-local-regression":
        ordinary.write_text("from items import count\n\ndef test_one(): assert count([1]) == 1\n")
        expected = "STANDARD"
    else:
        ordinary.unlink()
        expected = "STANDARD"
    result = harness.recheck(base)
    assert result["choice"] == expected, result


def test_plain_imports_are_not_public_interface_changes():
    base = "def count(items): return len(items)\n"
    plain = base + "import os\nfrom pathlib import Path\n"
    assert harness.public_api_digest(base) == harness.public_api_digest(plain)
    reexport = base + "import os as os\nfrom pathlib import Path as Path\n"
    assert harness.public_api_digest(base) != harness.public_api_digest(reexport)


def test_demonstrates_defect_distinguishes_the_failure_cause():
    def evidence(links, tests, skipped=()):
        return {"links": links, "tests": tests, "skipped": list(skipped)}

    assert harness.demonstrates_defect(evidence({"REQ": ["t.py::a"]}, {"t.py::a": False}))
    unrelated = evidence({"REQ": ["t.py::a"]}, {"t.py::a": True, "t.py::b": False})
    assert not harness.demonstrates_defect(unrelated)
    assert not harness.demonstrates_defect(evidence({"REQ": ["t.py::a"]}, {}))
    skipped = evidence({"REQ": ["t.py::a"]}, {"t.py::a": False}, skipped=["t.py::a"])
    assert not harness.demonstrates_defect(skipped)
    assert not harness.demonstrates_defect(evidence({}, {}))


def test_suite_exit_hides_a_disappeared_required_case(project, commit):
    # REQ-QUALITY-SHARED: the process can succeed while an obligation's
    # evidence vanished; verification must still name the missing case.
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    compiled = harness.compile_ticket(TICKET)
    attempt = project.parent / "attempt"
    harness.git("worktree", "add", "--detach", str(attempt), compiled["task"]["revision"])
    acceptance = compiled["task"]["acceptance_file"]
    (attempt / acceptance).parent.mkdir(exist_ok=True)
    (attempt / acceptance).write_text(
        "from items import count\n\n\ndef test_empty_list(): assert count([]) == 0\n"
    )
    commit(attempt, "rename the required acceptance case")
    receipt = harness.Receipt(version=1, requirement_test_links={
        "REQ-COUNT": [f"{acceptance}::test_empty"],
    })
    result = harness.verify(compiled["contract"], attempt, receipt)
    assert not result["passed"], result["problems"]
    assert result["checks"]["pytest"]["exit"] == 0, result["checks"]["pytest"]["output"]
    assert "REQ-COUNT lacks passing linked acceptance tests" in result["problems"]


def test_shared_test_infrastructure_routes_full():
    # Routine test additions stay lightweight; collection-wide setup does not.
    assert harness.profile(["tests/test_new.py"]) == "STANDARD"
    assert harness.profile(["tests/conftest.py"]) == "FULL"
    assert harness.profile(["tests/conftest.py", "tests/test_new.py"]) == "FULL"
    assert harness.profile(["pytest.ini"]) == "FULL"
