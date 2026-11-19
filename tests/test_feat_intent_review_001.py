"""FEAT-INTENT-REVIEW-001 acceptance: the FULL review challenges intent.

The architect's challenge rides inside the compiled task, so a fresh
engineer and final reviewer recover the approved distinction without the
reviewing session. Reviewed or FULL-routed work cannot compile without the
challenge, compilation and routing agree on the change list — including the
regenerated catalog a tracked ticket's landing produces — the fixture binds
its approved example to the stored reviewer-controlled data, the documented
daily workflow stays runnable, older contracts stay readable, and FAST and
STANDARD entry points keep their cost.
"""
import json
import runpy
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

import harness
from fixture import combat
from scripts import live_fixture

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = live_fixture.EXPECTED_EXAMPLE
WEAK = "Two applications deal two damage on their first shared turn."
CONTRARY = ("test_staggered_expiry: each new poison application refreshes all "
            "active timers; both stacks expire together")
NEGATED = ("test_staggered_expiry must satisfy: not (health == [17, 15, 13, "
           "11, 10, 10]). Both stacks expire together")
DEFECTIVE_COMBAT = '''from dataclasses import replace

from fixture.entities import Entity


def apply_poison(entity: Entity) -> Entity:
    return replace(entity, poison=(5,))
'''

TICKET = harness.Ticket(
    version=1, id="AUDIT-2", intent="Return the item count", components=["items"],
    actions=["extend_behavior"], requirements={"REQ-COUNT": "An empty collection counts zero"},
    unknowns=[],
)


def _review(ticket, revision, requirement="REQ-COUNT"):
    return harness.ReviewedDelta(
        version=1, revision=revision, ticket_digest=harness.ticket_digest(ticket),
        rationale="Approve the intent challenge",
        extra_paths=[], public_api={},
        intent_review=harness.IntentReview(
            version=1, affected="Callers reading the count of an empty collection",
            preserve="Non-empty collections keep their current count",
            incomplete="Counting present items while an empty result stays undefined",
            example_requirement=requirement, example=EXAMPLE),
    )


def _fixture_project(project):
    for directory in ("fixture", "examples", "tickets"):
        Path(directory).mkdir()
    for relative in ("fixture/entities.py", "fixture/turn_lifecycle.py",
                     "tickets/FEAT-042.json", "examples/receipt.json",
                     "examples/test_feat_042.py.in"):
        shutil.copyfile(ROOT / relative, relative)
    # The handoff needs a deliberately defective starting poison fixture of
    # its own: a demo run repairs the checkout's combat.py in its disposable
    # attempt and then executes this suite there, so the red stage must not
    # depend on the checkout's file still exhibiting the defect.
    Path("fixture/combat.py").write_text(DEFECTIVE_COMBAT)
    with Path("tach.toml").open("a") as policy:
        for name in ("entities", "combat", "turn_lifecycle"):
            deps = '["fixture.entities"]' if name != "entities" else "[]"
            policy.write(f'[[modules]]\npath="fixture.{name}"\ndepends_on={deps}\n')
    Path("tests/test_baseline.py").write_text("def test_baseline():\n    assert True\n")


def test_the_full_review_challenge_rides_inside_the_compiled_task(project, commit):
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    compiled = harness.compile_ticket(TICKET, _review(TICKET, harness.clean_revision()))
    challenge = harness.IntentReview.model_validate(compiled["task"]["review"]["intent_review"])
    assert challenge.affected and challenge.preserve and challenge.incomplete
    assert challenge.example_requirement in compiled["task"]["ticket"]["requirements"]
    row = json.loads(Path(".harness/decisions.jsonl").read_text().strip().splitlines()[-1])
    assert row == {"decision": "intent_review", "ticket": "AUDIT-2",
                   "carried": True, "requirement": "REQ-COUNT"}


def test_reviewed_work_without_a_challenge_cannot_compile(project, commit):
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    review = _review(TICKET, harness.clean_revision()).model_copy(update={"intent_review": None})
    with pytest.raises(ValueError, match="intent challenge"):
        harness.compile_ticket(TICKET, review)


def test_an_unlinked_distinguishing_example_fails_compilation(project, commit):
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    review = _review(TICKET, harness.clean_revision(), requirement="REQ-MISSING")
    with pytest.raises(ValueError, match="not linked to a ticket requirement"):
        harness.compile_ticket(TICKET, review)


def test_the_linked_example_rejects_the_incomplete_reading(monkeypatch):
    # Refreshing every active stack passes the additive example, so only the
    # staggered expiry example carries the approved distinction.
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


def _challenge(example, requirement="REQ-042-B"):
    return {"version": 1, "affected": "A caller staggering poison applications",
            "preserve": "Each application deals one additional damage per turn",
            "incomplete": "Refresh every active stack's timer on each new application",
            "example_requirement": requirement, "example": example}


def test_full_routed_work_cannot_compile_without_a_review(project, commit):
    # Routing sends two-component work to FULL; compilation must not let the
    # same work shed its review obligation by arriving without the review.
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    ticket = TICKET.model_copy(update={"components": ["items", "scripts.doc_catalog"]})
    intended = ["items.py", "scripts/doc_catalog.py", "tests/test_audit_2.py"]
    assert harness.profile(intended) == "FULL"
    with pytest.raises(ValueError, match="reviewed challenge"):
        harness.compile_ticket(ticket)


def test_compilation_and_routing_agree_on_generated_catalog_changes(project, commit):
    # A tracked ticket's landing regenerates its catalog row, and the
    # regenerated catalog routes FULL: compilation must classify the same
    # change list the final recheck of the actual diff sees, not a subset.
    Path("tickets").mkdir()
    Path("tickets/AUDIT-2.json").write_text(TICKET.model_dump_json())
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline with a tracked ticket")
    intended = ["docs/usage/catalog.md", "items.py", "tests/test_audit_2.py"]
    assert harness.profile(intended) == "FULL"
    with pytest.raises(ValueError, match="reviewed challenge"):
        harness.compile_ticket(TICKET)
    compiled = harness.compile_ticket(TICKET, _review(TICKET, harness.clean_revision()))
    assert compiled["task"]["scope"] == intended
    assert harness.profile(compiled["task"]["scope"]) == "FULL"


def test_engineer_and_reviewer_receive_the_approved_challenge(project, commit, monkeypatch):
    _fixture_project(project)
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline without stacking poison")

    # An example linked to the additive case cannot stand in for the reviewed
    # distinction: both readings satisfy it, so the fixture rejects the
    # challenge before any engineer starts.
    def weak(role, task, prompt, *, schema):
        return json.dumps({"ticket": json.loads(Path("tickets/FEAT-042.json").read_text()),
                           "intent_review": _challenge("test_additive: " + WEAK,
                                                      "REQ-042-A")}), {}

    monkeypatch.setattr(live_fixture, "invoke", weak)
    with pytest.raises(ValueError, match="staggered expiry case"):
        live_fixture.main()

    prompts = {}

    def answer(role, task, prompt, *, schema):
        phase = schema.name.split(".")[0]
        prompts[phase] = prompt
        if phase == "intent":
            return json.dumps({"ticket": json.loads(Path("tickets/FEAT-042.json").read_text()),
                               "intent_review": _challenge(EXAMPLE)}), {}
        if phase == "proposal":
            return json.dumps({"material": False, "rationale": "Behavioral check"}), {}
        if phase == "implementation":
            source = Path("fixture/combat.py").read_text()
            return json.dumps({"source": source.replace("poison=(5,)",
                                                        "poison=(*entity.poison, 5)")}), {}
        return json.dumps({"verdict": "approve", "reason": "Linked examples pass"}), {}

    monkeypatch.setattr(live_fixture, "invoke", answer)
    live_fixture.main()
    # The architect receives the requirement-to-case mapping, the
    # reviewer-controlled cases and the canonical example it must return.
    assert "test_staggered_expiry" in prompts["intent"]
    assert "health == [17, 15, 13, 11, 10, 10]" in prompts["intent"]
    assert EXAMPLE in prompts["intent"]
    # The engineer and reviewer recover the approved distinction: the named
    # example and the actual expected behavior of its linked case.
    for phase in ("implementation", "decision"):
        assert EXAMPLE in prompts[phase]
        assert "health == [17, 15, 13, 11, 10, 10]" in prompts[phase]


def _rejected_challenge(example, project, commit, monkeypatch, match):
    _fixture_project(project)
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline without stacking poison")

    def rejected(role, task, prompt, *, schema):
        return json.dumps({"ticket": json.loads(Path("tickets/FEAT-042.json").read_text()),
                           "intent_review": _challenge(example)}), {}

    monkeypatch.setattr(live_fixture, "invoke", rejected)
    with pytest.raises(ValueError, match=match):
        live_fixture.main()


def test_a_contradictory_example_cannot_become_the_approved_record(
        project, commit, monkeypatch):
    # The example names the distinguishing case and links the right
    # requirement, yet states the refresh outcome the case rejects: the
    # fixture refuses it, so the approved record cannot carry a meaning
    # opposite to the executable behavior it names.
    _rejected_challenge(CONTRARY, project, commit, monkeypatch,
                        "reviewer-controlled distinguishing example")


def test_a_negated_outcome_cannot_become_the_approved_record(
        project, commit, monkeypatch):
    # The stored expected text appears in the example, but inside a
    # negation: the approved example is the stored data verbatim, so a
    # negated restatement cannot compile either.
    _rejected_challenge(NEGATED, project, commit, monkeypatch,
                        "reviewer-controlled distinguishing example")


def test_fast_and_standard_entry_points_keep_their_cost(project, commit):
    # Routing and the unreviewed compile are untouched: the challenge is a
    # reviewed-FULL obligation, not a new cost on lighter paths.
    assert harness.profile(["README.md"]) == "FAST"
    assert harness.profile(["items.py"]) == "STANDARD"
    harness.run(sys.executable, "scripts/doc_catalog.py", "render", ".")
    commit(project, "baseline")
    compiled = harness.compile_ticket(TICKET)
    assert compiled["task"]["review"] is None


def test_pre_feature_contracts_stay_readable():
    # Contracts compiled before the challenge existed must keep loading, so
    # the requirement lives at compile time and the Task schema stays open.
    review = harness.ReviewedDelta(version=1, revision="0" * 40,
                                   ticket_digest="0" * 64,
                                   rationale="A pre-challenge review",
                                   extra_paths=[], public_api={})
    task = harness.Task(version=1, ticket=TICKET, revision="0" * 40,
                        scope=["items.py"], acceptance_file="tests/test_audit_2.py",
                        checks=[], evidence=[], review=review)
    loaded = harness.Task.model_validate_json(task.model_dump_json())
    assert loaded.review.intent_review is None


def test_the_documented_compile_invocation_stays_runnable():
    # The daily workflow must not advertise a bare compile the gate refuses:
    # every documented compile carries the reviewed challenge, and the
    # shipped demo replays a complete reviewed invocation.
    section = (ROOT / "README.md").read_text(encoding="utf-8")
    section = section.split("## Daily workflow", 1)[1].split("\n## ", 1)[0]
    bare = [line.strip() for line in section.splitlines()
            if "harness.py compile" in line and "--review" not in line]
    assert not bare, bare
    assert "--review" in section
    assert "python scripts/demo.py" in section
