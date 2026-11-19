"""Acceptance tests for FEAT-WORKFLOW-PROOFS-001: Archforge's FULL lifecycle
through its public entry points. Each requirement closes on a disposable
repository: a tracked ticket lands within ordinary approved scope, the public
interface digest guards re-exports, a fresh client recovers durable evidence,
and the shipped demo outcomes replay end to end."""
import json
import sys
from pathlib import Path

import harness

CATALOG = Path("docs/usage/catalog.md")


def _ticket(id, requirement):
    return harness.Ticket(
        version=1, id=id, intent="Return the item count", components=["items"],
        actions=["fix_behavior"], requirements={f"REQ-{id}": requirement}, unknowns=[],
    )


def _attempt(project, revision, name="attempt"):
    attempt = project.parent / name
    harness.git("worktree", "add", "--detach", str(attempt), revision)
    return attempt


def _write_acceptance(attempt, acceptance, body="def test_empty():\n    assert count([]) == 0\n"):
    path = attempt / acceptance
    path.parent.mkdir(exist_ok=True)
    path.write_text("from items import count\n\n\n" + body)
    return f"{acceptance}::test_empty"


def _review(ticket, revision):
    # A tracked ticket's landing regenerates its catalog row, which routes
    # FULL, so its compile carries the architect's reviewed challenge.
    return harness.ReviewedDelta(
        version=1, revision=revision, ticket_digest=harness.ticket_digest(ticket),
        rationale="Approve the tracked ticket's reviewed landing",
        extra_paths=[], public_api={},
        intent_review=harness.IntentReview(
            version=1, affected="Callers reading the item count",
            preserve="A non-empty collection still counts its items",
            incomplete="A count that also changes what an empty collection returns",
            example_requirement=f"REQ-{ticket.id}",
            example="An empty collection counts zero through the approved change"))


def test_tracked_ticket_closes_within_ordinary_scope(project, commit):
    # REQ-FLOW-TRACKED
    ticket = _ticket("PROOF-9", "An empty collection counts zero")
    Path("tickets").mkdir()
    Path("tickets/PROOF-9.json").write_text(ticket.model_dump_json())
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline with a tracked ticket")
    compiled = harness.compile_ticket(ticket, _review(ticket, harness.clean_revision()))
    assert CATALOG.as_posix() in compiled["task"]["scope"]
    attempt = _attempt(project, compiled["task"]["revision"])
    acceptance = compiled["task"]["acceptance_file"]
    node = _write_acceptance(attempt, acceptance)
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".", cwd=attempt)
    commit(attempt, "link the acceptance coverage")
    receipt = harness.Receipt(version=1, requirement_test_links={
        f"REQ-{ticket.id}": [node]})
    result = harness.verify(compiled["contract"], attempt, receipt)
    assert result["passed"], result["problems"]
    # A test file alone cannot establish verified status: the catalog row
    # reports acceptance coverage, not executed verification.
    row = next(line for line in (attempt / CATALOG).read_text(encoding="utf-8").splitlines()
               if line.startswith(f"| {ticket.id} |"))
    assert "covered" in row and "verified" not in row, row


def test_interface_changes_promote_and_require_approval(project, commit):
    # REQ-FLOW-API
    reexport = ("from collections import Counter as Counter\n\n"
                "def count(items): return len(items)\n")
    Path("items.py").write_text(reexport)
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline with an explicit re-export")
    base = harness.clean_revision()
    Path("items.py").write_text("def count(items): return len(items)\n")
    result = harness.recheck(base)
    assert result["choice"] == "FULL", result
    commit(project, "compile baseline after removing the re-export")

    ticket = _ticket("APIPROOF-9", "Counting accepts an empty default")
    compiled = harness.compile_ticket(ticket)
    attempt = _attempt(project, compiled["task"]["revision"])
    acceptance = compiled["task"]["acceptance_file"]
    node = _write_acceptance(
        attempt, acceptance, "def test_empty():\n    assert count([]) == 0\n")
    changed = "def count(items, default=0):\n    return len(items) or default\n"
    (attempt / "items.py").write_text(changed)
    commit(attempt, "candidate signature change")
    receipt = harness.Receipt(version=1, requirement_test_links={f"REQ-{ticket.id}": [node]})
    plain = harness.verify(compiled["contract"], attempt, receipt)
    assert not plain["passed"]
    assert any("Unapproved public interface change" in problem
               for problem in plain["problems"])
    review = harness.ReviewedDelta(
        version=1, revision=compiled["task"]["revision"],
        ticket_digest=harness.ticket_digest(ticket),
        rationale="Approve the optional default on the public count signature",
        extra_paths=[], public_api={"items.py": harness.public_api_digest(changed)},
        file_digests={},
        intent_review=harness.IntentReview(
            version=1, affected="Callers counting a possibly empty collection",
            preserve="A non-empty collection still counts its items",
            incomplete="A default that also changes what an empty collection counts",
            example_requirement=f"REQ-{ticket.id}",
            example="An empty collection counts zero through the approved default"))
    approved = harness.compile_ticket(ticket, review)
    verified = harness.verify(approved["contract"], attempt, receipt)
    assert verified["passed"], verified["problems"]


def test_a_fresh_client_recovers_evidence_and_cannot_reuse_a_stale_verdict(
        project, commit):
    # REQ-FLOW-RESUME
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    ticket = _ticket("RESUME-9", "An empty collection counts zero")
    compiled = harness.compile_ticket(ticket)
    contract = compiled["contract"]
    attempt = _attempt(project, compiled["task"]["revision"])
    acceptance = compiled["task"]["acceptance_file"]
    node = _write_acceptance(attempt, acceptance)
    commit(attempt, "candidate with acceptance coverage")
    receipt = harness.Receipt(version=1, requirement_test_links={f"REQ-{ticket.id}": [node]})
    verdict = harness.verify(contract, attempt, receipt)
    assert verdict["passed"], verdict["problems"]
    Path(".harness/receipt.json").write_text(receipt.model_dump_json())
    # A fresh interpreter recovers the contract digest, baseline and verdict
    # from the durable compiled contract and the receipt alone.
    root = Path(__file__).resolve().parents[1]
    fresh = harness.run(sys.executable, str(root / "harness.py"), "verify",
                        contract, str(attempt), ".harness/receipt.json", check=False)
    recovered = json.loads(fresh.stdout)
    assert recovered["passed"] and recovered["base"] == compiled["task"]["revision"]
    assert recovered["revision"] == verdict["revision"]
    # A verdict for a previous candidate cannot close the current one.
    (attempt / "notes.md").write_text("A later candidate change.\n")
    commit(attempt, "a later candidate change")
    assert verdict["revision"] != harness.clean_revision(attempt)
    stale = harness.run(sys.executable, str(root / "harness.py"), "verify",
                       contract, str(attempt), ".harness/receipt.json", check=False)
    assert json.loads(stale.stdout)["passed"] is False


def test_demo_outcomes_replay_in_a_disposable_repository(project, commit):
    # REQ-FLOW-DEMO: red case, green case, forbidden dependency and scope
    # rejection under the current default checks, without the shipped script.
    Path("items.py").write_text("def count(items): return 1\n")
    ticket = _ticket("DEMO-9", "An empty collection counts zero")
    Path("tickets").mkdir()
    Path("tickets/DEMO-9.json").write_text(ticket.model_dump_json())
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "defective baseline with a tracked ticket")
    compiled = harness.compile_ticket(ticket, _review(ticket, harness.clean_revision()))
    contract = compiled["contract"]
    receipt = harness.Receipt(version=1, requirement_test_links={
        f"REQ-{ticket.id}": [f"{compiled['task']['acceptance_file']}::test_empty"]})
    attempt = _attempt(project, compiled["task"]["revision"])
    _write_acceptance(attempt, compiled["task"]["acceptance_file"])
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".", cwd=attempt)
    commit(attempt, "demonstrate failing acceptance examples")
    red = harness.verify(contract, attempt, receipt)
    assert red["checks"]["pytest"]["exit"] == 1
    assert harness.demonstrates_defect(red), red["tests"]

    (attempt / "items.py").write_text("def count(items): return len(items)\n")
    commit(attempt, "repair the count")
    green = harness.verify(contract, attempt, receipt)
    assert green["passed"], green["problems"]

    source = (attempt / "items.py").read_text(encoding="utf-8")
    (attempt / "items.py").write_text(source + "\nimport scripts.doc_catalog\n")
    tach = harness.run(*harness.check_commands(Path("report.xml"))["tach"],
                       cwd=attempt, check=False)
    assert tach.returncode, tach.stdout + tach.stderr
    commit(attempt, "exercise the forbidden dependency")
    forbidden = harness.verify(contract, attempt, receipt)
    assert not forbidden["passed"] and "tach failed" in forbidden["problems"]

    (attempt / "items.py").write_text(source)
    (attempt / "notes.md").write_text("Out-of-scope note.\n")
    commit(attempt, "exercise the out-of-scope change")
    scoped = harness.verify(contract, attempt, receipt)
    assert not scoped["passed"]
    assert any("Scope violation" in problem for problem in scoped["problems"])
