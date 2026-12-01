"""Acceptance cases for ORCH-5: evidence identity and inherited ownership.

Every scenario drives the real CLI in its own process and, where the past
matters, the actual historical driver written from the repository object
database, so historical layouts, case-folded volumes and grandfathered
grants are real rather than simulated. Each test owns an isolated
throwaway repository and store, removes every worktree it registers, and
never invokes a model: the bundled fake adapter stays the worker seam.

ORCH-EVIDENCE-IDENTITY:
test_case_distinct_scopes_keep_dispatch_bound_evidence,
test_historical_evidence_digest_mismatch_is_reported.
ORCH-INHERITED-OWNERSHIP:
test_cross_store_inherited_conflict_blocks_until_settled,
test_windows_alias_inherited_conflict_blocks_until_settled.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import orchestrator as orch

ROOT = Path(__file__).resolve().parents[1]
TICKET = ROOT / "tickets" / "ORCH-5.json"
CLI = [sys.executable, str(ROOT / "orchestrator.py")]
# The actual historical drivers the reproductions upgrade from: 8754cae
# wrote every artifact under the scope-generation layout and admitted
# conflicting grants across stores, and 1488a3f admitted a first Windows
# alias reservation, so their state is the real inherited state the
# candidate must fence without rewriting.
OLD_LAUNCH = "8754cae"
OLD_ALIAS_RULE = "1488a3f"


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


def grant(cwd, env, *, scope, path, ticket, cap="6500", expect=0,
          command=CLI):
    return cli("start", "--ticket", str(ticket), "--target-ref",
               "refs/archforge/orch-5-acceptance", "--cap-tokens", cap,
               f"--path={path}", "--scope", scope, cwd=cwd, env=env,
               expect=expect, command=command)


def repo_fixture(tmp_path):
    """One isolated throwaway repository: a committed ticket and a store
    directory that git ignores, so every clean-revision check passes."""
    repo = tmp_path / "repo"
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


def test_case_distinct_scopes_keep_dispatch_bound_evidence(tmp_path,
                                                           clean_env):
    # ORCH-EVIDENCE-IDENTITY: closing case-distinct Export and export
    # scopes with disjoint paths leaves distinct packet and evidence
    # references, each bound to its own dispatch key. Rereading each
    # original reference after both closures still returns its own
    # packet, recorded packet digest and answer, and fresh status reports
    # no evidence error for either.
    if os.name != "nt":
        pytest.skip("Windows evidence identity: the collision needs a"
                    " case-foldable volume")
    repo = repo_fixture(tmp_path)
    store = repo / ".harness" / "orch"
    env = plain_env()
    closed = []
    for name, path in (("Export", "docs/a.md"), ("export", "docs/b.md")):
        grant(repo, env, scope=name, path=path, ticket=repo / "ticket.json")
        status = cli("step", name, cwd=repo, env=env)
        assert status["scope"]["state"] == "closed"
        assert status["assignment"]["state"] == "completed"
        closed.append((name, path, status))
    for _, path, status in closed:
        assignment = status["assignment"]
        key = assignment["dispatch_key"]
        packet_path = store / journal_ref(status, "dispatch intent")
        evidence_path = store / assignment["evidence"]
        assert packet_path.parent == evidence_path.parent
        assert packet_path.parent.name == key
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        assert orch._digest(orch._canon(packet)) == \
            assignment["packet_digest"]
        assert evidence["packet_digest"] == assignment["packet_digest"]
        assert evidence["answer"]["applied"] == [path]
    first, second = closed
    assert first[2]["assignment"]["dispatch_key"] != \
        second[2]["assignment"]["dispatch_key"]
    assert not (store / first[2]["assignment"]["evidence"]).samefile(
        store / second[2]["assignment"]["evidence"])
    for name, _, status in closed:
        fresh = cli("status", name, cwd=repo, env=env)
        assert fresh["ok"] is True
        assert fresh["assignment"]["evidence_error"] is None
        assert (store / fresh["assignment"]["evidence"]).read_bytes() == \
            (store / status["assignment"]["evidence"]).read_bytes()
        assert (store / journal_ref(fresh, "dispatch intent")).read_bytes() \
            == (store / journal_ref(status, "dispatch intent")).read_bytes()


def test_historical_evidence_digest_mismatch_is_reported(tmp_path, clean_env):
    # ORCH-EVIDENCE-IDENTITY: the actual 8754cae driver closes the same
    # case-distinct pair through its historical scope-generation layout,
    # so the second close overwrites the first evidence on a
    # case-foldable volume. Candidate status for Export stays readable
    # and reports the digest mismatch with both digests; status for
    # export matches its own evidence with no error, and the diagnostic
    # changes no assignment state, spend or journal.
    if os.name != "nt":
        pytest.skip("Windows evidence identity: the collision needs a"
                    " case-foldable volume")
    repo = repo_fixture(tmp_path)
    store = repo / ".harness" / "orch"
    env = plain_env()
    old = past_source(tmp_path, OLD_LAUNCH, "scope-generation")
    old_env = plain_env(PYTHONPATH=str(ROOT))
    old_command = [sys.executable, str(old)]
    saved = {}
    for name, path in (("Export", "docs/a.md"), ("export", "docs/b.md")):
        grant(repo, old_env, scope=name, path=path,
              ticket=repo / "ticket.json", command=old_command)
        status = cli("step", name, cwd=repo, env=old_env,
                     command=old_command)
        assert status["scope"]["state"] == "closed"
        saved[name] = status
    exported = store / saved["Export"]["assignment"]["evidence"]
    assert exported.samefile(store / saved["export"]["assignment"]["evidence"])
    recorded = saved["Export"]["assignment"]["packet_digest"]
    actual = saved["export"]["assignment"]["packet_digest"]
    assert recorded != actual
    reported = cli("status", "Export", cwd=repo, env=env)
    assert reported["ok"] is True
    error = reported["assignment"]["evidence_error"]
    assert "Evidence digest mismatch" in error
    assert recorded in error and actual in error
    assert reported["assignment"]["state"] == "completed"
    assert reported["spend"] == saved["Export"]["spend"]
    matched = cli("status", "export", cwd=repo, env=env)
    assert matched["assignment"]["evidence_error"] is None
    reread = cli("status", "Export", cwd=repo, env=env)
    assert reread["assignment"] == reported["assignment"]
    assert reread["spend"] == reported["spend"]
    assert reread["journal"] == reported["journal"]


def test_cross_store_inherited_conflict_blocks_until_settled(tmp_path,
                                                             clean_env):
    # ORCH-INHERITED-OWNERSHIP: the actual 8754cae driver leaves ready
    # owners of docs/file.md in the canonical and a fresh registered
    # checkout-local store. Neither owner may buy a launch, status stays
    # readable, an unrelated ready abandonment keeps its refusal, and the
    # disjoint control really steps and closes while both owners are
    # refused, proving there is no global lock. Abandoning one
    # conflicting ready owner settles it, after which the other
    # dispatches and closes exactly once. The same store pair must also
    # not buy a retry: a current intent-only row whose retry admission
    # meets an overlapping ready owner refuses without an execution, and
    # closes with one bounded retry once that owner is settled. With
    # every prior checkout owner abandoned, a fresh disjoint canonical
    # scope must still fail closed when the disposable checkout database
    # becomes unreadable: the step refuses with the named store instead
    # of launching on an invisible inventory.
    repo = repo_fixture(tmp_path)
    linked = worktree_fixture(repo, tmp_path / "linked")
    try:
        store = repo / ".harness" / "orch"
        checkout = linked / ".harness" / "orch"
        override = plain_env(ARCHFORGE_ORCH_DIR=str(checkout),
                             ARCHFORGE_CLAIM_LEASE="0",
                             PYTHONPATH=str(ROOT))
        home = plain_env(ARCHFORGE_CLAIM_LEASE="0", PYTHONPATH=str(ROOT))
        old = past_source(tmp_path, OLD_LAUNCH, "grandfathered")
        old_env = plain_env(PYTHONPATH=str(ROOT))
        old_command = [sys.executable, str(old)]
        grant(repo, old_env, scope="first", path="docs/file.md",
              ticket=repo / "ticket.json", command=old_command)
        # The disjoint control is seeded while no checkout-local store
        # exists yet: both the old and the current driver pause
        # admissions while a legacy store holds active scopes.
        grant(repo, old_env, scope="control", path="control.txt",
              ticket=repo / "ticket.json", command=old_command)
        grant(linked, override, scope="second", path="docs/file.md",
              ticket=linked / "ticket.json", command=old_command)
        unrelated = cli("abandon", "control", cwd=repo, env=home, expect=1)
        assert unrelated["reason"] == "Nothing to abandon in state ready"
        assert stamps(store) == []
        for cwd, name, env, other in ((repo, "first", home, checkout),
                                      (linked, "second", override, store)):
            refused = cli("step", name, cwd=cwd, env=env, expect=1)
            assert "Active ownership conflict" in refused["reason"]
            assert f"scope {name} granted docs/file.md" in refused["reason"]
            assert "active owner " in refused["reason"]
            assert str(other) in refused["reason"]
            assert "no new launch is admitted until the conflict is" \
                " resolved" in refused["reason"]
            status = cli("status", name, cwd=cwd, env=env)
            assert status["ok"] is True
            assert status["assignment"]["state"] == "ready"
            assert status["assignment"]["generation"] == 1
            assert status["assignment"]["dispatch_key"] is None
            assert status["assignment"]["reservation_tokens"] == 0
            assert status["spend"]["charged"] == 0
            assert [row["transition"] for row in status["journal"]] \
                == ["granted"]
        # The disjoint control steps and closes while both conflicting
        # owners are still refused: the inventory fences only the
        # overlapping path, never the whole store.
        control = cli("step", "control", cwd=repo, env=home)
        assert control["scope"]["state"] == "closed"
        assert len(stamps(store)) == 1
        settled = cli("abandon", "second", cwd=linked, env=override)
        assert settled["assignment"]["state"] == "abandoned"
        assert settled["spend"]["charged"] == 0
        assert [row["transition"] for row in settled["journal"]].count(
            "quarantined") == 1
        marker = checkout / journal_ref(settled, "quarantined")
        assert marker.is_file()
        assert marker.parent.name == "assignment-1"
        done = cli("step", "first", cwd=repo, env=home)
        assert done["scope"]["state"] == "closed"
        assert done["assignment"]["generation"] == 1
        # Two total executions: the control's plus first's own single
        # launch.
        assert len(stamps(store)) == 2
        first_status = cli("status", "first", cwd=repo, env=home)
        assert first_status["assignment"]["evidence_error"] is None

        # Retry admission across the same store pair: a current
        # canonical intent meets an overlapping ready owner introduced
        # through the checkout store. 8754cae pauses admissions into a
        # store that predates it, so the pre-repair driver that still
        # admits anywhere introduces the inherited owner.
        grant(repo, home, scope="mine", path="retry/file.md",
              ticket=repo / "ticket.json")
        cli("step", "mine", cwd=repo,
            env=plain_env(ARCHFORGE_STEP_CRASH="intent"), expect=70)
        intent = cli("status", "mine", cwd=repo, env=home)
        assert intent["assignment"]["state"] == "dispatched"
        key = intent["assignment"]["dispatch_key"]
        assert (store / "attempts" / key / "packet.json").is_file()
        alias_old = past_source(tmp_path, OLD_ALIAS_RULE, "pre-override")
        alias_command = [sys.executable, str(alias_old)]
        alias_override = plain_env(ARCHFORGE_ORCH_DIR=str(checkout),
                                   PYTHONPATH=str(ROOT))
        grant(linked, alias_override, scope="blocker", path="retry/file.md",
              ticket=linked / "ticket.json", command=alias_command)
        before = len(stamps(store))
        refused = cli("step", "mine", cwd=repo, env=home, expect=1)
        assert "Active ownership conflict" in refused["reason"]
        after = cli("status", "mine", cwd=repo, env=home)
        assert after["assignment"]["retry_spent"] == 0
        assert after["assignment"]["state"] == "reconciling"
        assert after["spend"]["charged"] == 0
        assert [row["transition"] for row in after["journal"]].count(
            "retry") == 0
        assert len(stamps(store)) == before
        settled = cli("abandon", "blocker", cwd=linked, env=override)
        assert settled["assignment"]["state"] == "abandoned"
        done = cli("step", "mine", cwd=repo, env=home)
        assert done["scope"]["state"] == "closed"
        assert done["assignment"]["generation"] == 1
        transitions = [row["transition"] for row in done["journal"]]
        assert transitions.count("retry") == 1
        assert len(stamps(store)) == before + 1

        # Unreadable peer fails closed: with both prior checkout owners
        # abandoned, a fresh disjoint canonical scope is granted while
        # the checkout database is still valid. Overwriting the
        # disposable checkout store.db must refuse the step with a
        # named store rather than an empty owner list.
        grant(repo, home, scope="later", path="later/file.md",
              ticket=repo / "ticket.json")
        later = cli("status", "later", cwd=repo, env=home)
        assert later["assignment"]["state"] == "ready"
        (checkout / "store.db").write_bytes(b"this is not a database")
        refused = cli("step", "later", cwd=repo, env=home, expect=1)
        assert "Active ownership store unavailable" in refused["reason"]
        assert str(checkout) in refused["reason"]
        assert "no new launch" in refused["reason"]
        unread = cli("status", "later", cwd=repo, env=home)
        assert unread["assignment"]["state"] == "ready"
        assert unread["assignment"]["generation"] == 1
        assert unread["assignment"]["dispatch_key"] is None
        assert unread["spend"]["charged"] == 0
        assert len(stamps(store)) == before + 1
    finally:
        worktree_teardown(repo, linked)


def test_windows_alias_inherited_conflict_blocks_until_settled(tmp_path,
                                                               clean_env):
    # ORCH-INHERITED-OWNERSHIP: the actual 1488a3f driver leaves ready
    # first owning docs. and second owning docs/file.md in one store,
    # next to a disjoint ready control. Both candidate steps refuse
    # before dispatch with zero charge and no execution, and the legacy
    # alias comparison must not turn the refusal into an alias-validation
    # error. Status stays readable, the disjoint control closes, and
    # abandoning one conflicting ready owner lets the other close with
    # exactly one execution while the stored legacy reservation spelling
    # is never rewritten.
    if os.name != "nt":
        pytest.skip("Windows path identity: the alias rule is Windows-only")
    repo = repo_fixture(tmp_path)
    store = repo / ".harness" / "orch"
    env = plain_env(ARCHFORGE_CLAIM_LEASE="0")
    old = past_source(tmp_path, OLD_ALIAS_RULE, "before-alias-rule")
    old_env = plain_env(PYTHONPATH=str(ROOT))
    old_command = [sys.executable, str(old)]
    grant(repo, old_env, scope="first", path="docs.",
          ticket=repo / "ticket.json", command=old_command)
    grant(repo, old_env, scope="second", path="docs/file.md",
          ticket=repo / "ticket.json", command=old_command)
    grant(repo, env, scope="control", path="control.txt",
          ticket=repo / "ticket.json")
    assert stamps(store) == []
    for name in ("first", "second"):
        refused = cli("step", name, cwd=repo, env=env, expect=1)
        assert "Active ownership conflict" in refused["reason"]
        assert "Ambiguous Windows path alias" not in refused["reason"]
        status = cli("status", name, cwd=repo, env=env)
        assert status["ok"] is True
        assert status["assignment"]["state"] == "ready"
        assert status["assignment"]["generation"] == 1
        assert status["assignment"]["dispatch_key"] is None
        assert status["assignment"]["reservation_tokens"] == 0
        assert status["spend"]["charged"] == 0
        assert [row["transition"] for row in status["journal"]] == ["granted"]
    done = cli("step", "control", cwd=repo, env=env)
    assert done["scope"]["state"] == "closed"
    assert len(stamps(store)) == 1
    abandoned = cli("abandon", "first", cwd=repo, env=env)
    assert abandoned["assignment"]["state"] == "abandoned"
    assert abandoned["spend"]["charged"] == 0
    marker = store / journal_ref(abandoned, "quarantined")
    assert marker.is_file()
    conn = sqlite3.connect(store / "store.db")
    try:
        stored, = [row[0] for row in conn.execute(
            "SELECT path FROM reservations WHERE scope_id='first'")]
    finally:
        conn.close()
    assert stored == "docs."
    done = cli("step", "second", cwd=repo, env=env)
    assert done["scope"]["state"] == "closed"
    assert done["assignment"]["generation"] == 1
    assert done["assignment"]["evidence_error"] is None
    assert len(stamps(store)) == 2
