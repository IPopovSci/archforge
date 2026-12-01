"""Acceptance cases for ORCH-6: quarantine namespace and ownership
lifecycle.

Every scenario drives the real CLI in its own process and, where the
past matters, the actual historical driver written from the repository
object database, so historical flat markers, cross-store admission and
inherited ownership are real rather than simulated. Each test owns
isolated throwaway repositories and stores, removes every worktree it
registers, and never invokes a model: the bundled fake adapter stays
the worker seam.

ORCH-QUARANTINE-NAMESPACE:
test_unkeyed_quarantine_preserves_flat_historical_marker.
ORCH-OWNERSHIP-LIFECYCLE:
test_admission_and_ready_abandonment_share_active_ownership.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TICKET = ROOT / "tickets" / "ORCH-5.json"
CLI = [sys.executable, str(ROOT / "orchestrator.py")]
# The actual historical drivers the reproductions upgrade from: 63c5f98
# wrote every artifact under the historical flat scope-generation
# layout, and 8754cae admitted conflicting grants across stores, so
# their state is the real inherited state the candidate must preserve
# and fence without rewriting.
OLD_FLAT_MARKER = "63c5f98"
OLD_CROSS_STORE = "8754cae"


@pytest.fixture
def clean_env(monkeypatch):
    """An environment with no orchestration override or fault injection
    left over."""
    for name in ("ARCHFORGE_ORCH_DIR", "ARCHFORGE_STEP_CRASH",
                 "ARCHFORGE_HOLD_UNTIL", "ARCHFORGE_HOLD_RECOVERY_UNTIL",
                 "ARCHFORGE_CLAIM_LEASE"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def plain_env(**extra):
    env = {key: value for key, value in os.environ.items()
           if key != "ARCHFORGE_ORCH_DIR"}
    env.update(extra)
    return env


def cli(op, *args, cwd, env, expect=0, command=CLI):
    result = subprocess.run([*command, op, *args], cwd=cwd, env=env,
                            capture_output=True, encoding="utf-8",
                            errors="replace", timeout=180)
    allowed = (expect,) if isinstance(expect, int) else expect
    assert result.returncode in allowed, (result.returncode, result.stdout,
                                          result.stderr)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def grant(cwd, env, *, scope, path, ticket, actions=(), cap="6500",
          script="ok", expect=0, command=CLI):
    args = ["--ticket", str(ticket), "--target-ref",
            "refs/archforge/orch-6-acceptance", "--cap-tokens", cap,
            f"--path={path}", "--scope", scope]
    for action in actions:
        args += ["--action", action]
    if script != "ok":
        args += ["--script", script]
    return cli("start", *args, cwd=cwd, env=env, expect=expect,
               command=command)


def repo_fixture(tmp_path, name):
    """One isolated throwaway repository: a committed ticket and a store
    directory that git ignores, so every clean-revision check passes."""
    repo = tmp_path / name
    repo.mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True,
                   capture_output=True)
    shutil.copyfile(TICKET, repo / "ticket.json")
    (repo / ".gitignore").write_text(".harness/\n__pycache__/\n",
                                     encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "file.md").write_text("fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=acceptance",
                    "-c", "user.email=acceptance@localhost", "commit", "-q",
                    "-m", "acceptance base"], check=True, capture_output=True)
    return repo


def worktree_fixture(repo, path):
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach",
                    str(path), "HEAD"], check=True, capture_output=True)
    return path


def worktree_teardown(repo, path):
    subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force",
                    str(path)], capture_output=True)


def past_source(tmp_path, revision, name):
    """The actual historical orchestrator, written from the repository
    object database, so the inherited state is the real old code."""
    file = tmp_path / f"{revision}-{name}.py"
    out = subprocess.run(["git", "-C", str(ROOT), "show",
                          f"{revision}:orchestrator.py"], check=True,
                         capture_output=True)
    file.write_bytes(out.stdout)
    return file


def stamps(store):
    folder = Path(store) / "adapter-fake" / "executions"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def journal_ref(status, transition):
    return next(row["artifact"] for row in status["journal"]
                if row["transition"] == transition)


def block_and_settle(cwd, env, scope):
    """Amend the ticket so the next step refuses and the assignment
    blocks before dispatch, restore the original ticket bytes, then
    abandon the blocked assignment; both steps must succeed."""
    ticket = Path(cwd) / "ticket.json"
    original = ticket.read_bytes()
    updated = json.loads(original)
    updated["intent"] += " Amended for the next operator decision."
    ticket.write_text(json.dumps(updated), encoding="utf-8")
    try:
        refused = cli("step", scope, cwd=cwd, env=env, expect=1)
        assert "Ticket digest changed" in refused["reason"]
        return cli("abandon", scope, cwd=cwd, env=env)
    finally:
        ticket.write_bytes(original)


def uuid_quarantine(store, first, settled, scope):
    """Assert a second settlement in the first marker's directory kept
    that marker byte for byte and quarantined into a distinct
    uuid-suffixed marker naming the new scope, generation 1 and a null
    dispatch key, distinct from the first marker on disk; return the
    new normalized reference."""
    first_ref, first_bytes = first
    second_ref = journal_ref(settled, "quarantined")
    second = second_ref.replace("\\", "/")
    directory = first_ref.replace("\\", "/").rpartition("/")[0]
    assert second != first_ref.replace("\\", "/")
    assert re.fullmatch(rf"{re.escape(directory)}/"
                        rf"quarantined-[0-9a-f]{{32}}\.json", second)
    current = json.loads((store / second_ref).read_bytes())
    assert current["scope"] == scope
    assert current["generation"] == 1
    assert current["dispatch_key"] is None
    assert (store / first_ref).read_bytes() == first_bytes
    assert not (store / first_ref).samefile(store / second_ref)
    return second


def test_unkeyed_quarantine_preserves_flat_historical_marker(tmp_path,
                                                             clean_env):
    # ORCH-QUARANTINE-NAMESPACE: the actual 63c5f98 driver leaves the
    # historical flat marker at attempts/assignment-1/quarantined.json -
    # scope "assignment", generation 1, a real dispatch key, disjoint
    # path old.txt. Moving only the disposable store.db to a backup
    # outside the store starts a fresh database epoch beside the durable
    # attempts tree, so the new unlaunched assignment also takes
    # database id 1: the exact id whose flat name would alias the
    # historical marker. The actual 8754cae cross-store admission then
    # leaves ready first (canonical) and other (checkout-local) owning
    # docs/file.md. Abandoning first through the candidate CLI settles
    # that real cross-store conflict without a worker execution, the
    # historical bytes stay exactly unchanged with their original scope
    # and dispatch key, and the new quarantine reference points to
    # attempts/unlaunched/assignment-1 with scope first, generation 1
    # and a null dispatch key.
    repo = repo_fixture(tmp_path, "quarantine")
    store = repo / ".harness" / "orch"
    flat = past_source(tmp_path, OLD_FLAT_MARKER, "flat-marker")
    old_env = plain_env(PYTHONPATH=str(ROOT))
    flat_command = [sys.executable, str(flat)]
    grant(repo, old_env, scope="assignment", path="old.txt",
          ticket=repo / "ticket.json", script="crash", command=flat_command)
    cli("step", "assignment", cwd=repo, env=old_env, expect=70,
        command=flat_command)
    abandoned = cli("abandon", "assignment", cwd=repo, env=old_env,
                    command=flat_command)
    historical_ref = journal_ref(abandoned, "quarantined")
    assert historical_ref.replace("\\", "/") == \
        "attempts/assignment-1/quarantined.json"
    marker = store / historical_ref
    historical_bytes = marker.read_bytes()
    historical_json = json.loads(historical_bytes)
    assert historical_json["scope"] == "assignment"
    assert historical_json["generation"] == 1
    assert historical_json["dispatch_key"] is not None
    executions = len(stamps(store))
    # Preserve the historical database: only the disposable store.db
    # moves to the backup outside the store, while the durable attempts
    # tree stays exactly where the historical driver left it.
    shutil.move(store / "store.db", tmp_path / "historical-store.db")
    linked = worktree_fixture(repo, tmp_path / "linked")
    try:
        checkout = linked / ".harness" / "orch"
        cross = past_source(tmp_path, OLD_CROSS_STORE, "cross-store")
        cross_command = [sys.executable, str(cross)]
        grant(repo, old_env, scope="first", path="docs/file.md",
              ticket=repo / "ticket.json", command=cross_command)
        override = plain_env(ARCHFORGE_ORCH_DIR=str(checkout),
                             PYTHONPATH=str(ROOT))
        grant(linked, override, scope="other", path="docs/file.md",
              ticket=linked / "ticket.json", command=cross_command)
        settled = cli("abandon", "first", cwd=repo, env=plain_env())
        assert settled["assignment"]["state"] == "abandoned"
        assert len(stamps(store)) == executions
        reread = marker.read_bytes()
        assert reread == historical_bytes
        assert json.loads(reread) == historical_json
        current_ref = journal_ref(settled, "quarantined")
        assert current_ref.replace("\\", "/") == \
            "attempts/unlaunched/assignment-1/quarantined.json"
        current_json = json.loads((store / current_ref).read_bytes())
        assert current_json["scope"] == "first"
        assert current_json["generation"] == 1
        assert current_json["dispatch_key"] is None
        assert current_ref.replace("\\", "/") != \
            historical_ref.replace("\\", "/")
    finally:
        worktree_teardown(repo, linked)

    # Fresh database over retained candidate artifacts - all platforms:
    # only the disposable store.db moves to a backup outside the store,
    # so the durable attempts tree outlives the database and the second
    # epoch assigns its unlaunched assignment id 1 again, occupying the
    # first settlement's prescribed marker name. Exclusive creation
    # keeps the first marker's exact bytes and journals a distinct
    # uuid-suffixed marker for the second settlement.
    repo = repo_fixture(tmp_path, "epochs")
    store = repo / ".harness" / "orch"
    env = plain_env()
    grant(repo, env, scope="first", path="first.txt",
          ticket=repo / "ticket.json")
    first = block_and_settle(repo, env, "first")
    first_ref = journal_ref(first, "quarantined")
    assert first_ref.replace("\\", "/") == \
        "attempts/unlaunched/assignment-1/quarantined.json"
    first_marker = (first_ref, (store / first_ref).read_bytes())
    first_json = json.loads(first_marker[1])
    assert first_json["scope"] == "first"
    assert first_json["generation"] == 1
    assert first_json["dispatch_key"] is None
    shutil.move(store / "store.db", tmp_path / "first-store.db")
    grant(repo, env, scope="second", path="second.txt",
          ticket=repo / "ticket.json")
    uuid_quarantine(store, first_marker,
                    block_and_settle(repo, env, "second"), "second")

    # Continuous database with a historical backslash scope - Windows
    # only, since only there does the historical flat driver's
    # scope-generation name occupy the candidate's nested unlaunched
    # directory through separator interpretation. export takes
    # assignment id 1 first; the raw scope unlaunched\assignment then
    # crashes and its generation-1 marker is written to exactly the
    # nested prescribed path. Upgrading to the candidate, blocking
    # export before dispatch and abandoning it must preserve those
    # bytes and journal a distinct uuid-suffixed marker for export.
    if os.name == "nt":
        repo = repo_fixture(tmp_path, "backslash")
        store = repo / ".harness" / "orch"
        flat = past_source(tmp_path, OLD_FLAT_MARKER, "backslash")
        old_env = plain_env(PYTHONPATH=str(ROOT))
        flat_command = [sys.executable, str(flat)]
        name = r"unlaunched\assignment"
        grant(repo, old_env, scope="export", path="export.md",
              ticket=repo / "ticket.json", command=flat_command)
        grant(repo, old_env, scope=name, path="historical.md",
              ticket=repo / "ticket.json", script="crash",
              command=flat_command)
        cli("step", name, cwd=repo, env=old_env, expect=70,
            command=flat_command)
        historical = cli("abandon", name, cwd=repo, env=old_env,
                         command=flat_command)
        historical_ref = journal_ref(historical, "quarantined")
        assert historical_ref.replace("\\", "/") == \
            "attempts/unlaunched/assignment-1/quarantined.json"
        historical_marker = (historical_ref,
                             (store / historical_ref).read_bytes())
        historical_json = json.loads(historical_marker[1])
        assert historical_json["scope"] == name
        assert historical_json["generation"] == 1
        assert historical_json["dispatch_key"] is not None
        uuid_quarantine(store, historical_marker,
                        block_and_settle(repo, plain_env(), "export"),
                        "export")


def test_admission_and_ready_abandonment_share_active_ownership(tmp_path,
                                                                clean_env):
    # ORCH-OWNERSHIP-LIFECYCLE: both directions of the one shared rule.
    # Regrant: the actual 8754cae driver leaves ready canonical
    # abandoned and checkout-local survivor both owning docs/file.md.
    # Abandoning the canonical owner settles the conflict, the survivor
    # then closes with exactly one execution, and a same-path grant with
    # exactly the step and abandon actions succeeds although the
    # abandoned scope's historical reservation row still exists -
    # lifecycle filtering, never deletion. While that replacement is
    # ready and active it still fences a further same-path grant, and
    # abandoning the unrelated ready replacement keeps the exact
    # existing refusal without adding any event. Stopped-ready reverse:
    # a stopped ready scope whose reservations were released cannot be
    # abandoned merely because another active scope later acquired its
    # former path - the exact existing refusal, no new events, no
    # dispatch key, no execution, and the active owner still fences
    # overlapping grants.
    repo = repo_fixture(tmp_path, "regrant")
    linked = worktree_fixture(repo, tmp_path / "linked")
    try:
        store = repo / ".harness" / "orch"
        checkout = linked / ".harness" / "orch"
        home = plain_env()
        old = past_source(tmp_path, OLD_CROSS_STORE, "regrant")
        old_env = plain_env(PYTHONPATH=str(ROOT))
        old_command = [sys.executable, str(old)]
        grant(repo, old_env, scope="abandoned", path="docs/file.md",
              ticket=repo / "ticket.json", command=old_command)
        override = plain_env(ARCHFORGE_ORCH_DIR=str(checkout),
                             PYTHONPATH=str(ROOT))
        grant(linked, override, scope="survivor", path="docs/file.md",
              ticket=linked / "ticket.json", command=old_command)
        settled = cli("abandon", "abandoned", cwd=repo, env=home)
        assert settled["assignment"]["state"] == "abandoned"
        done = cli("step", "survivor", cwd=linked, env=override)
        assert done["scope"]["state"] == "closed"
        assert len(stamps(checkout)) == 1
        assert stamps(store) == []
        started = grant(repo, home, scope="replacement", path="docs/file.md",
                        ticket=repo / "ticket.json",
                        actions=("step", "abandon"))
        assert started["ok"] is True
        assert started["scope"]["actions"] == ["abandon", "step"]
        assert "stop" not in started["scope"]["actions"]
        # The abandoned scope's reservation row remains audit history:
        # the regrant succeeded through the lifecycle rule, not through
        # any deletion.
        conn = sqlite3.connect(store / "store.db")
        try:
            retained = [row[0] for row in conn.execute(
                "SELECT path FROM reservations WHERE scope_id='abandoned'")]
        finally:
            conn.close()
        assert retained == ["docs/file.md"]
        refused = grant(repo, home, scope="again", path="docs/file.md",
                        ticket=repo / "ticket.json", expect=1)
        assert "Path reserved by active scope replacement" \
            in refused["reason"]
        before = cli("status", "replacement", cwd=repo, env=home)
        unrelated = cli("abandon", "replacement", cwd=repo, env=home,
                        expect=1)
        assert unrelated["reason"] == "Nothing to abandon in state ready"
        after = cli("status", "replacement", cwd=repo, env=home)
        assert after["journal"] == before["journal"]
        assert after["spend"] == before["spend"]
        assert after["spend"]["charged"] == 0
        assert after["assignment"]["state"] == "ready"
    finally:
        worktree_teardown(repo, linked)

    # Stopped-ready reverse direction, in a fresh disposable repo: the
    # stop released the ready reservation, so a later active owner of
    # the same path gives the cancelled scope no abandonment authority.
    repo = repo_fixture(tmp_path, "stopped")
    store = repo / ".harness" / "orch"
    env = plain_env()
    grant(repo, env, scope="stopped", path="docs/file.md",
          ticket=repo / "ticket.json")
    cli("stop", "stopped", cwd=repo, env=env)
    grant(repo, env, scope="owner", path="docs/file.md",
          ticket=repo / "ticket.json")
    saved = cli("status", "stopped", cwd=repo, env=env)
    assert saved["scope"]["state"] == "cancelled"
    assert saved["assignment"]["state"] == "ready"
    assert [row["transition"] for row in saved["journal"]] == \
        ["granted", "cancelled"]
    assert saved["spend"]["charged"] == 0
    refused = cli("abandon", "stopped", cwd=repo, env=env, expect=1)
    assert refused["reason"] == "Nothing to abandon in state ready"
    fresh = cli("status", "stopped", cwd=repo, env=env)
    assert fresh["scope"]["state"] == "cancelled"
    assert fresh["assignment"]["state"] == "ready"
    assert fresh["assignment"]["dispatch_key"] is None
    assert [row["transition"] for row in fresh["journal"]] == \
        ["granted", "cancelled"]
    assert fresh["spend"]["charged"] == 0
    assert stamps(store) == []
    owner = cli("status", "owner", cwd=repo, env=env)
    assert owner["assignment"]["state"] == "ready"
    overlap = grant(repo, env, scope="again", path="docs/file.md",
                    ticket=repo / "ticket.json", expect=1)
    assert "Path reserved by active scope owner" in overlap["reason"]
