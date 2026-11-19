"""Acceptance tests for FEAT-BEHAVIOR-EVIDENCE-001: a reviewer can tell a
demonstrated defect repair from preserved behavior using the same approved
observation on baseline and candidate, with receipt nodes resolving to the
exact collected cases."""
import sys
from pathlib import Path

import harness


def _ticket(id, requirement):
    return harness.Ticket(
        version=1, id=id, intent="Return the item count", components=["items"],
        actions=["fix_behavior"], requirements={f"REQ-{id}": requirement}, unknowns=[],
    )


def _attempt(project, revision):
    attempt = project.parent / "attempt"
    harness.git("worktree", "add", "--detach", str(attempt), revision)
    return attempt


def _link(attempt, acceptance, node):
    path = attempt / acceptance
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"from items import count\n\n\n{node[1]}")
    return f"{acceptance}::{node[0]}"


def test_repair_evidence_records_both_sides_of_the_same_observation(
        project, commit):
    # REQ-EVIDENCE-REPAIR
    Path("items.py").write_text("def count(items): return 1\n")
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "defective baseline")
    ticket = _ticket("REPAIR-9", "An empty collection counts zero")
    compiled = harness.compile_ticket(ticket)
    acceptance = compiled["task"]["acceptance_file"]
    node = _link(attempt := _attempt(project, compiled["task"]["revision"]),
                 acceptance, ("test_empty", "def test_empty():\n    assert count([]) == 0\n"))
    commit(attempt, "link the approved observation")
    receipt = harness.Receipt(version=1, requirement_test_links={f"REQ-{ticket.id}": [node]})
    red = harness.verify(compiled["contract"], attempt, receipt)
    assert red["checks"]["pytest"]["exit"] == 1
    assert harness.demonstrates_defect(red), red["tests"]
    (attempt / "items.py").write_text("def count(items): return len(items)\n")
    commit(attempt, "repair the count")
    green = harness.verify(compiled["contract"], attempt, receipt)
    assert green["passed"], green["problems"]
    # One approved observation: same requirement, same stable node identity,
    # recorded on both the baseline and the candidate revision.
    assert red["base"] == green["base"] == compiled["task"]["revision"]
    assert red["revision"] != green["revision"]
    assert red["links"] == green["links"] == {f"REQ-{ticket.id}": [node]}
    assert red["tests"][node] is False and green["tests"][node] is True


def test_unrelated_causes_cannot_establish_the_defect():
    # REQ-EVIDENCE-CAUSE
    def evidence(links, tests, skipped=()):
        return {"links": links, "tests": tests, "skipped": list(skipped)}

    assert harness.demonstrates_defect(evidence({"REQ": ["t.py::a"]}, {"t.py::a": False}))
    unrelated = evidence({"REQ": ["t.py::a"]}, {"t.py::a": True, "t.py::b": False})
    assert not harness.demonstrates_defect(unrelated)
    assert not harness.demonstrates_defect(evidence({"REQ": ["t.py::a"]}, {}))
    skipped = evidence({"REQ": ["t.py::a"]}, {"t.py::a": False}, skipped=["t.py::a"])
    assert not harness.demonstrates_defect(skipped)
    assert not harness.demonstrates_defect(evidence({}, {}))


def test_behavior_preserving_change_is_distinguishable_from_a_repair(
        project, commit):
    # REQ-EVIDENCE-INVARIANT
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "working baseline")
    ticket = _ticket("INVARIANT-9", "An empty collection counts zero")
    compiled = harness.compile_ticket(ticket)
    acceptance = compiled["task"]["acceptance_file"]
    node = _link(attempt := _attempt(project, compiled["task"]["revision"]),
                 acceptance, ("test_empty", "def test_empty():\n    assert count([]) == 0\n"))
    commit(attempt, "observe the invariant on the baseline")
    receipt = harness.Receipt(version=1, requirement_test_links={f"REQ-{ticket.id}": [node]})
    baseline = harness.verify(compiled["contract"], attempt, receipt)
    assert baseline["passed"] and baseline["tests"][node] is True
    # The invariant never demonstrates a defect, so the reviewer can separate
    # this claim from a reproduced fix.
    assert not harness.demonstrates_defect(baseline)
    source = (attempt / "items.py").read_text(encoding="utf-8")
    (attempt / "items.py").write_text("# preserve the documented behavior\n" + source)
    commit(attempt, "behavior-preserving comment")
    preserved = harness.verify(compiled["contract"], attempt, receipt)
    assert preserved["passed"] and preserved["tests"][node] is True


def test_receipts_resolve_to_exact_collected_nodes(project, commit):
    # REQ-EVIDENCE-IDENTITY
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    ticket = _ticket("IDENTITY-9", "An empty collection counts zero")
    compiled = harness.compile_ticket(ticket)
    acceptance = compiled["task"]["acceptance_file"]
    attempt = _attempt(project, compiled["task"]["revision"])
    node = f"{acceptance}::TestCount::test_empty"
    path = attempt / acceptance
    path.parent.mkdir(exist_ok=True)
    path.write_text("from items import count\n\n\n"
                    "class TestCount:\n    def test_empty(self):\n        assert count([]) == 0\n")
    commit(attempt, "class-based acceptance case")
    receipt = harness.Receipt(version=1, requirement_test_links={f"REQ-{ticket.id}": [node]})
    resolved = harness.verify(compiled["contract"], attempt, receipt)
    assert resolved["passed"], (resolved["problems"], resolved["tests"])
    assert resolved["tests"][node] is True
    # A failing linked node stays a visible verification failure.
    broken = attempt / acceptance
    broken.write_text("from items import count\n\n\n"
                      "class TestCount:\n    def test_empty(self):\n        assert False\n")
    commit(attempt, "the linked case fails")
    failed = harness.verify(compiled["contract"], attempt, receipt)
    assert not failed["passed"]
    assert f"REQ-{ticket.id} lacks passing linked acceptance tests" in failed["problems"]
