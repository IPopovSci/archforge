"""Acceptance cases for ORCH-4: transactional adoption and admission.

Every scenario drives the real CLI in its own process and, where the
past matters, the actual historical driver written from the repository
object database, so grant drift, recovery races and upgrade residues are
real rather than simulated. Scheduling-sensitive intervals are narrowed
exactly as the operator probe narrows them: unittest.mock.patch moves
only the scheduling around the real lookup or check implementation,
which always runs. Each test owns an isolated throwaway repository and
store, removes every worktree it registers, and never invokes a model:
the bundled fake adapter stays the worker seam.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import orchestrator as orch

ROOT = Path(__file__).resolve().parents[1]
TICKET = ROOT / "tickets" / "ORCH-4.json"
CLI = [sys.executable, str(ROOT / "orchestrator.py")]
# The actual pre-alias-rule release: 1488a3f admitted a first Windows
# alias grant, so its reservation is the real pre-upgrade state the
# candidate must fence without rewriting.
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


def grant(cwd, env, *, scope, path, ticket, cap="6500", script="ok",
          expect=0, command=CLI):
    args = ["--ticket", str(ticket), "--target-ref",
            "refs/archforge/orch-4-acceptance", "--cap-tokens", cap,
            f"--path={path}", "--scope", scope]
    if script != "ok":
        args += ["--script", script]
    return cli("start", *args, cwd=cwd, env=env, expect=expect,
               command=command)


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
    object database, so the old state is the real old code."""
    file = tmp_path / f"{revision}-{name}.py"
    out = subprocess.run(["git", "-C", str(ROOT), "show",
                          f"{revision}:orchestrator.py"], check=True,
                         capture_output=True)
    file.write_bytes(out.stdout)
    return file


def commit(repo, message):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=acceptance",
                    "-c", "user.email=acceptance@localhost", "commit", "-q",
                    "--allow-empty", "-m", message], check=True,
                   capture_output=True)


def advance_checkout(checkout, name):
    (checkout / name).write_text(f"{name} advanced\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(checkout), "add", "-A"], check=True,
                   capture_output=True)
    commit(checkout, f"advance {name}")


def stamps(store):
    folder = Path(store) / "adapter-fake" / "executions"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def records(store):
    folder = Path(store) / "adapter-fake"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def transitions(status):
    return [row["transition"] for row in status["journal"]]


def crashed_step(repo, env, scope):
    """A real crash after the worker records its answer: the launch began
    and died unobserved, leaving the recorded answer awaiting adoption."""
    death = subprocess.run([*CLI, "step", scope], cwd=repo, env=env,
                           capture_output=True, encoding="utf-8",
                           errors="replace", timeout=120)
    assert death.returncode == 70, (death.returncode, death.stdout,
                                    death.stderr)


def stored_generations(repo):
    conn = sqlite3.connect(repo / ".harness" / "orch" / "store.db")
    try:
        return [row[0] for row in conn.execute(
            "SELECT generation FROM assignments ORDER BY generation")]
    finally:
        conn.close()


def answer_cost(store):
    record = json.loads(records(store)[0].read_text(encoding="utf-8"))
    return record["usage"]["input"] + record["usage"]["output"]


def test_baseline_move_during_adoption_preserves_answer_and_budget(
        tmp_path, clean_env):
    # ORCH-ADOPTION-LINEARITY: checkout B starts adopting a recorded
    # answer and its HEAD advances in the interval between the grant gate
    # and the worker-answer content check. The final grant observation
    # inside the acceptance transaction refuses without journaling,
    # charging, failing or replacing the answer, and checkout A at the
    # granted baseline then adopts that exact answer once.
    repo = repo_fixture(tmp_path)
    other = worktree_fixture(repo, tmp_path / "other")
    store = repo / ".harness" / "orch"
    env = plain_env()
    try:
        grant(repo, env, scope="adopt", path="item",
              ticket=repo / "ticket.json", script="crash")
        crashed_step(repo, env, "adopt")
        before = cli("status", "adopt", cwd=repo, env=env)
        assert before["assignment"]["state"] == "launched"
        real_check = orch.Driver._check

        def advance_then_check(driver, *args):
            # Real content validation; only its scheduling moves HEAD.
            advance_checkout(other, "drift.txt")
            return real_check(driver, *args)

        clean_env.chdir(other)
        with patch.object(orch.Driver, "_check", advance_then_check), \
                pytest.raises(ValueError, match="granted baseline"):
            orch.Driver().step("adopt")
        after = cli("status", "adopt", cwd=repo, env=env)
        assert [row["transition"]
                for row in after["journal"][len(before["journal"]):]] == []
        assert after["assignment"] == before["assignment"]
        assert after["spend"] == before["spend"]
        home = cli("step", "adopt", cwd=repo, env=env)
        assert home["scope"]["state"] == "closed"
        assert home["assignment"]["generation"] == 1
        assert home["spend"]["charged"] == answer_cost(store)
        assert len(records(store)) == 1 and len(stamps(store)) == 1
    finally:
        worktree_teardown(repo, other)


def test_ticket_move_during_adoption_blocks_without_charge(tmp_path,
                                                           clean_env):
    # ORCH-ADOPTION-LINEARITY: the ticket is amended in the interval
    # between the grant gate and the worker-answer content check. The
    # final grant observation durably blocks generation 1 with zero
    # charge, creates no replacement generation, and appends no
    # recovered, settled, repair or completed event.
    repo = repo_fixture(tmp_path)
    other = worktree_fixture(repo, tmp_path / "other")
    env = plain_env()
    try:
        grant(repo, env, scope="adopt", path="item",
              ticket=repo / "ticket.json", script="crash")
        crashed_step(repo, env, "adopt")
        assert cli("status", "adopt", cwd=repo, env=env)[
            "assignment"]["state"] == "launched"
        real_check = orch.Driver._check

        def amend_then_check(driver, *args):
            # Real content validation; only its scheduling amends the
            # ticket the grant was recorded against.
            ticket_path = repo / "ticket.json"
            ticket = json.loads(ticket_path.read_text(encoding="utf-8"))
            ticket["intent"] += " Amended by operator."
            ticket_path.write_text(json.dumps(ticket), encoding="utf-8")
            return real_check(driver, *args)

        clean_env.chdir(other)
        with patch.object(orch.Driver, "_check", amend_then_check), \
                pytest.raises(ValueError, match="Ticket digest changed"):
            orch.Driver().step("adopt")
        after = cli("status", "adopt", cwd=repo, env=env)
        assert after["assignment"]["state"] == "blocked"
        assert after["assignment"]["generation"] == 1
        assert after["spend"]["charged"] == 0
        assert not {"recovered", "settled", "repair", "completed"} \
            & set(transitions(after))
        assert stored_generations(repo) == [1]
    finally:
        worktree_teardown(repo, other)


def test_refused_recovery_adds_no_adoption_journal(tmp_path, clean_env):
    # ORCH-RECOVERY-JOURNAL: checkout B looks up a recorded answer and its
    # HEAD advances before acceptance can decide. The eligibility refusal
    # appends no adoption journal at all - no recovered event - and
    # checkout A at the granted baseline still adopts the answer once.
    repo = repo_fixture(tmp_path)
    other = worktree_fixture(repo, tmp_path / "other")
    store = repo / ".harness" / "orch"
    env = plain_env()
    try:
        grant(repo, env, scope="adopt", path="item",
              ticket=repo / "ticket.json", script="crash")
        crashed_step(repo, env, "adopt")
        before = cli("status", "adopt", cwd=repo, env=env)
        real_lookup = orch.FakeAdapter.lookup

        def lookup_then_advance(adapter, key):
            # Real dispatch-key lookup; only its scheduling moves HEAD.
            record = real_lookup(adapter, key)
            assert record is not None
            advance_checkout(other, "drift.txt")
            return record

        clean_env.chdir(other)
        with patch.object(orch.FakeAdapter, "lookup", lookup_then_advance), \
                pytest.raises(ValueError, match="granted baseline"):
            orch.Driver().step("adopt")
        after = cli("status", "adopt", cwd=repo, env=env)
        assert [row["transition"]
                for row in after["journal"][len(before["journal"]):]] == []
        assert "recovered" not in transitions(after)
        assert after["assignment"] == before["assignment"]
        assert after["spend"] == before["spend"]
        home = cli("step", "adopt", cwd=repo, env=env)
        assert home["scope"]["state"] == "closed"
        assert "recovered" in transitions(home)
        assert len(records(store)) == 1 and len(stamps(store)) == 1
    finally:
        worktree_teardown(repo, other)


def test_concurrent_adoption_journals_one_successful_recovery(
        tmp_path, clean_env):
    # ORCH-RECOVERY-JOURNAL: two eligible adopters look up the same
    # recorded answer and the second finishes acceptance first. The loser
    # appends nothing: exactly one recovered event is journaled, before
    # completed and scope closed, and no event follows the closure.
    repo = repo_fixture(tmp_path)
    store = repo / ".harness" / "orch"
    env = plain_env()
    grant(repo, env, scope="adopt", path="item",
          ticket=repo / "ticket.json", script="crash")
    crashed_step(repo, env, "adopt")
    real_lookup = orch.FakeAdapter.lookup

    def lookup_then_lose(adapter, key):
        # Real dispatch-key lookup; only its scheduling runs the second
        # adopter, a whole separate CLI process, to completion first.
        record = real_lookup(adapter, key)
        assert record is not None
        assert cli("step", "adopt", cwd=repo, env=env)["ok"]
        return record

    clean_env.chdir(repo)
    with patch.object(orch.FakeAdapter, "lookup", lookup_then_lose), \
            pytest.raises(ValueError, match="no longer owns its lease"):
        orch.Driver().step("adopt")
    status = cli("status", "adopt", cwd=repo, env=env)
    notes = transitions(status)
    assert notes.count("recovered") == 1
    assert notes[-1] == "scope closed"
    assert notes.index("recovered") < notes.index("completed")
    assert status["spend"]["charged"] == answer_cost(store)
    assert len(records(store)) == 1 and len(stamps(store)) == 1


def test_fresh_checkout_override_cannot_admit_new_scope(tmp_path, clean_env):
    # ORCH-CANONICAL-STORE: a registered checkout's own .harness/orch is
    # recognized by location on its first open - the constructor has just
    # created the empty database - and on every later open. Neither an
    # overlapping nor a disjoint start is admitted, no scope is recorded
    # in the override, and the canonical grant keeps its ownership.
    repo = repo_fixture(tmp_path)
    other = worktree_fixture(repo, tmp_path / "other")
    override = other / ".harness" / "orch"
    env = plain_env()
    try:
        assert grant(repo, env, scope="canonical", path="shared.txt",
                     ticket=repo / "ticket.json")["ok"] is True
        assert not (override / "store.db").is_file()
        override_env = plain_env(ARCHFORGE_ORCH_DIR=str(override))
        overlapping = grant(other, override_env, scope="first",
                            path="shared.txt", ticket=other / "ticket.json",
                            expect=1)
        assert str(override) in overlapping["reason"]
        assert "cannot admit new" in overlapping["reason"]
        disjoint = grant(other, override_env, scope="second",
                         path="fresh.txt", ticket=other / "ticket.json",
                         expect=1)
        assert str(override) in disjoint["reason"]
        assert "cannot admit new" in disjoint["reason"]
        assert cli("scopes", cwd=other, env=override_env)["scopes"] == []
        canonical = cli("status", "canonical", cwd=repo, env=env)
        assert canonical["scope"]["state"] == "running"
        assert canonical["scope"]["paths"] == ["shared.txt"]
    finally:
        worktree_teardown(repo, other)


def test_windows_aliases_rejected_on_first_grant(tmp_path, clean_env):
    # ORCH-PATH-IDENTITY: on Windows every incoming path is validated
    # before a scope or reservation can be inserted, including the first
    # grant in an empty store: docs., a trailing-space component and
    # docs./nested.md are refused immediately, each store then admits the
    # disjoint portable path, and no alias is ever recorded as a grant.
    if os.name != "nt":
        pytest.skip("Windows path identity: the alias rule is Windows-only")
    for number, spelling in enumerate(("docs.", "docs ", "docs./nested.md")):
        repo = repo_fixture(tmp_path / f"alias-{number}")
        env = plain_env()
        alias = grant(repo, env, scope="alias", path=spelling,
                      ticket=repo / "ticket.json", expect=1)
        assert "Ambiguous Windows path alias" in alias["reason"]
        portable = grant(repo, env, scope="portable",
                         path="elsewhere/file.md",
                         ticket=repo / "ticket.json")
        assert portable["ok"] is True
        assert [row["scope_id"]
                for row in cli("scopes", cwd=repo, env=env)["scopes"]] \
            == ["portable"]


def test_preupgrade_alias_reservation_retains_ownership(tmp_path, clean_env):
    # ORCH-PATH-IDENTITY: a reservation the actual 1488a3f driver wrote
    # before the alias rule keeps owning docs and its subtree through the
    # legacy filesystem identity it folds to, is never rewritten, and no
    # longer blocks the disjoint portable path.
    if os.name != "nt":
        pytest.skip("Windows path identity: the alias rule is Windows-only")
    repo = repo_fixture(tmp_path)
    env = plain_env()
    old = past_source(tmp_path, OLD_ALIAS_RULE, "before-alias-rule")
    granted = grant(repo, plain_env(PYTHONPATH=str(ROOT)), scope="existing",
                    path="docs.", ticket=repo / "ticket.json",
                    command=[sys.executable, str(old)])
    assert granted["ok"] is True
    conn = sqlite3.connect(repo / ".harness" / "orch" / "store.db")
    try:
        stored, = [row[0] for row in conn.execute(
            "SELECT path FROM reservations")]
    finally:
        conn.close()
    assert stored == "docs."
    portable = grant(repo, env, scope="portable", path="elsewhere/file.md",
                     ticket=repo / "ticket.json")
    assert portable["ok"] is True
    conflict = grant(repo, env, scope="conflict", path="docs/file.md",
                     ticket=repo / "ticket.json", expect=1)
    assert "Path reserved by active scope existing" in conflict["reason"]
    assert "(overlaps docs.)" in conflict["reason"]
