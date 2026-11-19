"""Exercise the architect, engineer and reviewer roles using the approved FEAT-042 fixture."""
import json
import shutil
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness as h
from scripts.codex_role import invoke
from scripts.demo import commit

# The distinguishing case for staggered applications is fixed by the
# demonstrated ticket: the additive case passes both an independent-expiry
# and a timer-refresh reading, so only the staggered expiry case carries the
# approved distinction. The case ID and its expected health sequence are
# reviewer-controlled data: the compiled example states them, the executable
# case asserts them, and the fixture checks the two agree.
DISTINGUISHING_CASE = "test_staggered_expiry"
EXPECTED_HEALTH = [17, 15, 13, 11, 10, 10]
EXPECTED_OUTCOME = f"health == {EXPECTED_HEALTH}"
EXPECTED_EXAMPLE = (f"{DISTINGUISHING_CASE}: a stack applied after one turn expires "
                    f"independently, five turns after its own application; "
                    f"expected {EXPECTED_OUTCOME}")


def _case_body(cases):
    """The distinguishing case's own body, scoped so the stored expected
    outcome cannot bleed into whichever case follows it."""
    try:
        body = cases.split(f"def {DISTINGUISHING_CASE}", 1)[1]
    except IndexError:
        raise ValueError(
            f"Reviewer-controlled cases lack the {DISTINGUISHING_CASE} case") from None
    return body.split("\ndef ", 1)[0]


def _expected_outcome(cases):
    """Bind the stored reviewer-controlled outcome to the executable case:
    the distinguishing case must assert exactly the stored health sequence."""
    body = _case_body(cases)
    if EXPECTED_OUTCOME not in body:
        raise ValueError(f"The {DISTINGUISHING_CASE} case does not assert the stored "
                         f"expected outcome {EXPECTED_OUTCOME}")
    return EXPECTED_OUTCOME


def main():
    base = h.clean_revision()
    folder = Path(".harness/live").resolve() / uuid.uuid4().hex
    folder.mkdir(parents=True)
    print(f"Run {folder}", flush=True)

    def ask(phase, role, prompt, properties):
        out = folder / (phase + ".txt")
        schema = folder / (phase + ".schema.json")
        schema.write_text(json.dumps({"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}))
        answer, record = invoke(role, "FEAT-042", prompt, schema=schema)
        out.write_text(answer, encoding="utf-8")
        (folder / (phase + ".metrics.json")).write_text(json.dumps(record, indent=2))
        print(f"{phase} finished", flush=True)
        return answer

    expected = h.Ticket.model_validate_json(Path("tickets/FEAT-042.json").read_bytes())
    receipt = h.Receipt.model_validate_json(Path("examples/receipt.json").read_bytes())
    cases = Path("examples/test_feat_042.py.in").read_text(encoding="utf-8")
    # Bind the stored reviewer-controlled outcome to the executable case
    # before any role runs, so the data the compiled example carries is the
    # data the distinguishing case asserts.
    _expected_outcome(cases)
    text = {"type": "string"}
    ticket_fields = h.Ticket.model_json_schema()["properties"]
    ticket_fields["requirements"] = {"type": "object", "additionalProperties": False,
        "required": list(expected.requirements),
        "properties": dict.fromkeys(expected.requirements, text)}
    challenge_fields = h.IntentReview.model_json_schema()["properties"]
    fields = {"ticket": {"type": "object", "properties": ticket_fields,
                         "required": list(ticket_fields), "additionalProperties": False},
              "intent_review": {"type": "object", "properties": challenge_fields,
                                "required": list(challenge_fields),
                                "additionalProperties": False}}
    answer = ask("intent", "architect", "Use only supplied context. Return one JSON object "
        "without markdown holding a ticket and an intent_review. Preserve the given ticket "
        "IDs, requirements and scope exactly; write the objective concisely. The intent_review "
        "challenges that ticket before an engineer starts: identify the affected caller or "
        "user, one existing behavior to preserve, one plausible implementation that would "
        "satisfy an incomplete reading of the request, and the distinguishing example, which "
        "must be returned verbatim as given below so the approved record carries the stored "
        "case ID and expected health sequence exactly. "
        "Requirement-to-case mapping: " + json.dumps(receipt.requirement_test_links)
        + "\nReviewer-controlled acceptance cases:\n" + cases
        + "\nDistinguishing example to return verbatim:\n" + EXPECTED_EXAMPLE
        + "\n" + expected.model_dump_json() + "\nCatalog: " + h.catalog().model_dump_json(),
        fields)
    intent = json.loads(answer)
    ticket = h.Ticket.model_validate(intent["ticket"])
    if ticket.model_copy(update={"intent": expected.intent}) != expected:
        raise ValueError("Architect changed approved fixture obligations")
    challenge = h.IntentReview.model_validate(intent["intent_review"])
    if challenge.example_requirement not in expected.requirements:
        raise ValueError("Architect linked the distinguishing example to an unknown requirement")
    # The approved example is bound to the distinguishing case: the challenge
    # must target the requirement whose staggered expiry case rejects the
    # incomplete reading, and link the stored case ID.
    linked = receipt.requirement_test_links.get(challenge.example_requirement, [])
    if not any(node.rsplit("::", 1)[-1] == DISTINGUISHING_CASE for node in linked):
        raise ValueError("The approved challenge must link the staggered expiry case")
    # The approved record is the stored reviewer-controlled example itself:
    # case ID and expected health sequence as data, so no prose reading —
    # negated, reordered or otherwise — can state the opposite of what the
    # executable case asserts and still compile.
    if challenge.example != EXPECTED_EXAMPLE:
        raise ValueError("The approved example must be the reviewer-controlled "
                         "distinguishing example: " + EXPECTED_EXAMPLE)
    review = h.ReviewedDelta(version=1, revision=base, ticket_digest=h.ticket_digest(ticket),
                             rationale="Approved fixture intent carries the architect's challenge",
                             extra_paths=[], public_api={}, intent_review=challenge)
    compiled = h.compile_ticket(ticket, review)
    task = compiled["task"]
    if h.IntentReview.model_validate(task["review"]["intent_review"]) != challenge:
        raise ValueError("Compiled task lost the approved intent challenge")
    contract = compiled["contract"]
    source = Path("fixture/combat.py").read_text()
    proposal = json.loads(ask("proposal", "engineer",
        "Return only JSON with two fields: material (boolean) and rationale (string). "
        "Determine whether this fixture needs a public interface, dependency or scope change. "
        "Use only supplied evidence. " + json.dumps(compiled["task"]),
        {"material": {"type": "boolean"}, "rationale": text}))
    if proposal.get("material") is not False:
        raise ValueError("Material proposal requires a revised contract and architect approval")
    tree = folder / "attempt"
    h.git("worktree", "add", "--detach", str(tree), base)
    shutil.copyfile("examples/test_feat_042.py.in", tree / compiled["task"]["acceptance_file"])
    h.run(sys.executable, "scripts/doc_catalog.py", "render", ".", cwd=tree)
    commit(tree, "Add reviewer-controlled fixture acceptance examples")
    red = h.verify(contract, tree, receipt)
    (folder / "red.json").write_text(json.dumps(red, indent=2))
    if red["checks"]["pytest"]["exit"] != 1:
        raise ValueError("Expected failing baseline")
    if not h.demonstrates_defect(red):
        linked = sorted({node for nodes in red["links"].values() for node in nodes})
        raise ValueError("Baseline exit does not demonstrate the linked defect: "
                         + json.dumps({node: red["tests"].get(node) for node in linked}))
    answer = ask("implementation", "engineer",
        "Return only JSON with a single string field named source containing the complete updated "
        "fixture/combat.py. Keep the public API and imports. Use only supplied input and no tools. "
        + json.dumps(compiled["task"]) + "\nCurrent file:\n" + source
        + "\nReviewer-controlled acceptance cases:\n" + cases, {"source": text})
    candidate = json.loads(answer)["source"]
    (tree / "fixture/combat.py").write_text(candidate, encoding="utf-8")
    commit(tree, "Implement the approved poison fixture intent")
    result = h.verify(contract, tree, receipt)
    (folder / "review.json").write_text(json.dumps(result, indent=2))
    if not result["passed"]:
        raise ValueError(result["problems"])
    diff = h.git("diff", base, result["revision"], "--", cwd=tree)
    answer = ask("decision", "reviewer", "Review the supplied intent, passing evidence, "
        "proposal, diff and the reviewer-controlled acceptance cases. Use only supplied input, "
        "no tools. Return only JSON with verdict (approve or revise) and reason. "
        + json.dumps([result, proposal, diff])
        + "\nReviewer-controlled acceptance cases:\n" + cases,
        {"verdict": {"type": "string", "enum": ["approve", "revise"]}, "reason": text})
    if json.loads(answer).get("verdict") != "approve":
        raise ValueError("Reviewer requested revision")
    print(f"Approved {result['revision']}", flush=True)


if __name__ == "__main__":
    main()
