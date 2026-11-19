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


def commit(root, message):
    harness.git("add", "-A", cwd=root)
    harness.git("-c", "user.name=Fixture", "-c", "user.email=fixture@localhost",
                "commit", "-qm", message, cwd=root)


def test_versioned_tickets_match_their_schema_and_filename():
    paths = sorted((ROOT / "tickets").glob("*.json"))
    assert paths
    for path in paths:
        ticket = harness.Ticket.model_validate_json(path.read_bytes())
        assert ticket.id == path.stem, path


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    harness.git("init", "-q")
    Path(".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n.pytest_cache/\n.ruff_cache/\n")
    Path("tests").mkdir()
    Path("scripts").mkdir()
    Path("items.py").write_text("def count(items): return len(items)\n")
    Path("tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n'
        '[[modules]]\npath="scripts.doc_catalog"\ndepends_on=[]\n'
    )
    shutil.copyfile(ROOT / "scripts/doc_catalog.py", "scripts/doc_catalog.py")
    shutil.copyfile(ROOT / "ruff.toml", "ruff.toml")
    return root


@pytest.mark.parametrize("versioned_ticket", [True, False],
                         ids=["tracked-ticket-catalog", "pytest-class-receipt"])
def test_full_contract_can_verify_passing_acceptance(project, versioned_ticket):
    # External intent keeps the class-node case independent of catalog status changes.
    if versioned_ticket:
        Path("tickets").mkdir()
        Path("tickets/AUDIT-1.json").write_text(TICKET.model_dump_json())
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    compiled = harness.compile_ticket(TICKET)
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


def test_approved_new_module_is_introduced_after_the_contract_baseline(project):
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


def test_unrelated_baseline_failure_cannot_start_a_repair(project, monkeypatch):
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
            return Path("tickets/FEAT-042.json").read_text(), {}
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


@pytest.mark.parametrize("remove_obligation", [True, False],
                         ids=["remove-ticket-acceptance", "add-local-regression"])
def test_recheck_weighs_test_changes_by_obligation(project, remove_obligation):
    Path("tickets").mkdir()
    Path("tickets/AUDIT-1.json").write_text(TICKET.model_dump_json())
    acceptance = Path("tests/test_audit_1.py")
    acceptance.write_text("from items import count\n\ndef test_empty(): assert count([]) == 0\n")
    commit(project, "versioned ticket with acceptance coverage")
    base = harness.clean_revision()
    if remove_obligation:
        acceptance.unlink()
        expected = "FULL"
    else:
        Path("tests/test_items.py").write_text(
            "from items import count\n\ndef test_one(): assert count([1]) == 1\n"
        )
        expected = "STANDARD"
    result = harness.recheck(base)
    assert result["choice"] == expected, result
