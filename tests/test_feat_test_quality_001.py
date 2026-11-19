"""Acceptance tests for FEAT-TEST-QUALITY-001: the test suite is maintained
software with reviewable obligations. Routing weighs test changes by the
obligation they touch, acceptance examples must distinguish a plausible wrong
implementation, and the ordinary harness capabilities cover suite changes."""
import runpy
import sys
from dataclasses import replace
from pathlib import Path

import pytest

import harness
from fixture import combat

ROOT = Path(__file__).resolve().parents[1]
TICKET = harness.Ticket(
    version=1, id="QUALITY-9", intent="Return the item count", components=["items"],
    actions=["fix_behavior"], requirements={"REQ-QUALITY": "An empty collection counts zero"},
    unknowns=[],
)


@pytest.mark.parametrize("change", ["remove-ticket-acceptance", "add-local-regression"])
def test_routing_weighs_test_changes_by_obligation(project, commit, change):
    # REQ-QUALITY-IMPACT
    Path("tickets").mkdir()
    Path("tickets/QUALITY-9.json").write_text(TICKET.model_dump_json())
    acceptance = Path("tests/test_quality_9.py")
    acceptance.write_text("from items import count\n\ndef test_empty(): assert count([]) == 0\n")
    commit(project, "versioned ticket with acceptance coverage")
    base = harness.clean_revision()
    if change == "remove-ticket-acceptance":
        acceptance.unlink()
        expected = "FULL"
    else:
        Path("tests/test_items.py").write_text(
            "from items import count\n\ndef test_one(): assert count([1]) == 1\n")
        expected = "STANDARD"
    result = harness.recheck(base)
    assert result["choice"] == expected, result


def test_acceptance_strength_distinguishes_a_plausible_wrong_implementation(monkeypatch):
    # REQ-QUALITY-STRENGTH: the same linked example, run in an isolated
    # fixture against a known good case and a plausible wrong implementation.
    # The wrong implementation refreshes every active poison stack; the
    # known good one expires each application independently.
    template = ROOT / "examples/test_feat_042.py.in"
    wrong = lambda entity: replace(  # noqa: E731
        entity, poison=(5,) * (len(entity.poison) + 1))
    right = lambda entity: replace(  # noqa: E731
        entity, poison=(*entity.poison, 5))
    monkeypatch.setattr(combat, "apply_poison", wrong)
    examples = runpy.run_path(str(template))
    examples["test_additive"]()  # the wrong implementation passes this example
    with pytest.raises(AssertionError):
        examples["test_staggered_expiry"]()  # REQ-042-B distinguishes the two
    monkeypatch.setattr(combat, "apply_poison", right)
    runpy.run_path(str(template))["test_staggered_expiry"]()


def test_a_disappeared_required_case_is_a_visible_failure(project, commit):
    # REQ-QUALITY-SHARED: the test process can succeed while a shared change
    # removed a required case; verification names the missing obligation.
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    compiled = harness.compile_ticket(TICKET)
    attempt = project.parent / "attempt"
    harness.git("worktree", "add", "--detach", str(attempt), compiled["task"]["revision"])
    acceptance = compiled["task"]["acceptance_file"]
    path = attempt / acceptance
    path.parent.mkdir(exist_ok=True)
    path.write_text("from items import count\n\n\ndef test_renamed(): assert count([]) == 0\n")
    commit(attempt, "the required case disappeared")
    receipt = harness.Receipt(version=1, requirement_test_links={
        "REQ-QUALITY": [f"{acceptance}::test_empty"]})
    result = harness.verify(compiled["contract"], attempt, receipt)
    assert not result["passed"], result["problems"]
    assert result["checks"]["pytest"]["exit"] == 0, result["checks"]["pytest"]["output"]
    assert "REQ-QUALITY lacks passing linked acceptance tests" in result["problems"]


def test_suite_changes_go_through_the_ordinary_harness_workflow():
    # REQ-QUALITY-REUSE: routing, lint and the maintenance policy already
    # cover suite changes; no parallel machinery exists for tests.
    assert harness.profile(["tests/test_new.py"]) == "STANDARD"
    assert harness.profile(["tests/conftest.py"]) == "FULL"
    assert harness.profile(["pytest.ini"]) == "FULL"
    assert "tests/*.py" in (ROOT / "ruff.toml").read_text(encoding="utf-8")
    page = (ROOT / "docs/usage/test-suite.md").read_text(encoding="utf-8")
    assert "maintained software" in page
    assert "conftest.py" in page
