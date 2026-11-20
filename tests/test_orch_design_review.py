"""Executable Git example for ORCH-1's candidate and publication decisions."""
import re
import subprocess
from pathlib import Path

import harness

ROOT = Path(__file__).resolve().parents[1]


def ref_transaction(commands):
    # Git's line protocol requires literal LF on Windows as well as Unix.
    return subprocess.run(["git", "update-ref", "--stdin"], input=commands.encode("utf-8"),
                          capture_output=True, timeout=30)


def test_replay_changes_candidate_and_late_publication_cannot_replace_winner(project, commit):
    commit(project, "base")
    base = harness.git("rev-parse", "HEAD")
    target = "refs/archforge/integration/export"
    harness.git("update-ref", target, base)

    Path("export.txt").write_text("filtered rows\n", encoding="utf-8")
    commit(project, "export leaf")
    original = harness.git("rev-parse", "HEAD")
    original_blob = harness.git("rev-parse", "HEAD:export.txt")

    harness.git("checkout", "--detach", "-q", base)
    Path("storage.txt").write_text("snapshot\n", encoding="utf-8")
    commit(project, "storage leaf")
    winner = harness.git("rev-parse", "HEAD")
    harness.git("update-ref", target, winner, base)

    marker = "refs/archforge/publications/export-1"
    stale_request = f"update {target} {original} {base}\ncreate {marker} {original}\n"
    stale = ref_transaction(stale_request)
    assert stale.returncode != 0
    assert winner.encode() in stale.stderr and base.encode() in stale.stderr
    assert harness.git("rev-parse", target) == winner
    assert harness.run("git", "show-ref", "--verify", marker, check=False).returncode != 0

    harness.git("-c", "user.name=Fixture", "-c", "user.email=fixture@localhost",
                "cherry-pick", original)
    replayed = harness.git("rev-parse", "HEAD")
    assert replayed != original
    assert harness.git("rev-parse", "HEAD^") == winner
    assert harness.git("rev-parse", "HEAD:export.txt") == original_blob

    transaction = f"update {target} {replayed} {winner}\ncreate {marker} {replayed}\n"
    ref_transaction(transaction).check_returncode()
    assert harness.git("rev-parse", target) == replayed
    Path("later.txt").write_text("another publication\n", encoding="utf-8")
    commit(project, "advance the target before journal recovery")
    harness.git("update-ref", target, harness.git("rev-parse", "HEAD"), replayed)
    assert harness.git("rev-parse", marker) == replayed


def test_ref_only_publication_would_desynchronize_an_occupied_branch(project, commit):
    output = Path("output.txt")
    output.write_text("before\n", encoding="utf-8")
    commit(project, "base on operator branch")
    branch = harness.git("symbolic-ref", "HEAD")
    base = harness.git("rev-parse", "HEAD")
    harness.git("checkout", "--detach", "-q", base)
    output.write_text("after\n", encoding="utf-8")
    commit(project, "candidate")
    candidate = harness.git("rev-parse", "HEAD")
    harness.git("checkout", "-q", branch.removeprefix("refs/heads/"))
    assert harness.git("status", "--porcelain") == ""
    managed = "refs/archforge/integration/snapshot"
    ref_transaction(f"create {managed} {candidate}\n").check_returncode()
    assert harness.git("rev-parse", managed) == candidate
    assert harness.git("rev-parse", branch) == base
    assert harness.git("status", "--porcelain") == ""
    assert output.read_text(encoding="utf-8") == "before\n"

    # Deliberately violate the proposed boundary in this disposable checkout.
    ref_transaction(f"update {branch} {candidate} {base}\n").check_returncode()
    assert harness.git("show", "HEAD:output.txt") == "after"
    assert harness.git("show", ":output.txt") == "before"
    assert output.read_text(encoding="utf-8") == "before\n"
    assert harness.git("diff", "--cached", "--name-only") == "output.txt"


def test_accepted_ancestor_can_lose_the_consumed_interface(project, commit):
    interface = Path("snapshot.txt")
    interface.write_text("filtered snapshot\n", encoding="utf-8")
    commit(project, "accept snapshot interface")
    accepted = harness.git("rev-parse", "HEAD")
    blob = harness.git("rev-parse", "HEAD:snapshot.txt")
    Path("notes.txt").write_text("unrelated\n", encoding="utf-8")
    commit(project, "unrelated change")
    assert harness.git("rev-parse", "HEAD:snapshot.txt") == blob
    interface.unlink()
    commit(project, "withdraw snapshot interface")
    harness.git("merge-base", "--is-ancestor", accepted, "HEAD")
    assert harness.run("git", "cat-file", "-e", "HEAD:snapshot.txt", check=False).returncode != 0


def test_review_examples_resolve_to_owned_requirements():
    document = (ROOT / "docs/usage/orchestration-design.md").read_text(encoding="utf-8")
    cases = document.split("## Adversarial acceptance cases\n", 1)[1].split("\n## ", 1)[0]
    tickets = ("ORCH-1", "FEAT-DAG-001", "DOC-INTAKE-1")
    owned = set()
    for ticket_id in tickets:
        path = ROOT / "tickets" / f"{ticket_id}.json"
        owned.update(harness.Ticket.model_validate_json(path.read_bytes()).requirements)
    rows = [line for line in cases.splitlines() if line.startswith("| `")]
    assert rows
    for row in rows:
        references = re.findall(r"`([A-Z][A-Z0-9-]+)`", row.split("|")[1])
        assert references and set(references) <= owned, row
