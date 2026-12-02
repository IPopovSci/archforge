"""Acceptance cases for ORCH-3: upgrade recovery, adoption grants,
canonical admission and one Windows path identity.

Every scenario drives the real CLI in its own process and, where the
past matters, the actual historical driver imported from the repository
object database, so driver upgrades, process deaths and cross-worktree
contention are real rather than simulated. Each test owns an isolated
throwaway repository and store, removes every worktree it registers, and
never invokes a model: the bundled fake adapter stays the worker seam."""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

ROOT = Path(__file__).resolve().parents[1]
TICKET = ROOT / "tickets" / "ORCH-3.json"
CLI = [sys.executable, str(ROOT / "orchestrator.py")]
sys.path.insert(0, str(ROOT))

# The actual earlier drivers the reproductions upgrade from: 43b3511 is
# the ORCH-2 parent whose recovery read every dispatched row as
# intent-only, and e79c040 is the pre-relocation release whose store
# belonged to the checkout instead of the repository.
OLD_RECOVERY = "43b3511"
OLD_RELOCATION = "e79c040"


@pytest.fixture
def clean_env(monkeypatch):
    """A environment with no orchestration fault injection left over."""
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


def cli(op, *args, cwd, env, expect=0):
    result = subprocess.run([*CLI, op, *args], cwd=cwd, env=env,
                            capture_output=True, encoding="utf-8",
                            errors="replace", timeout=180)
    allowed = (expect,) if isinstance(expect, int) else expect
    assert result.returncode in allowed, (result.returncode, result.stdout,
                                          result.stderr)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def grant(cwd, env, *, scope, path, ticket, cap="6500", script="ok",
          expect=0):
    args = ["--ticket", str(ticket), "--target-ref",
            "refs/archforge/orch-3-acceptance", "--cap-tokens", cap,
            f"--path={path}", "--scope", scope]
    if script != "ok":
        args += ["--script", script]
    return cli("start", *args, cwd=cwd, env=env, expect=expect)


def repo_fixture(tmp_path):
    """One isolated throwaway repository: a committed ticket and a store
    directory that git ignores, so every clean-revision check passes."""
    repo = tmp_path / "repo"
    repo.mkdir()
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


def past_driver(tmp_path, revision, name):
    """The actual historical orchestrator, imported from the repository
    object database, so the old state is the real old code."""
    file = tmp_path / f"{revision}-{name}.py"
    out = subprocess.run(["git", "-C", str(ROOT), "show",
                          f"{revision}:orchestrator.py"], check=True,
                         capture_output=True)
    file.write_bytes(out.stdout)
    spec = importlib.util.spec_from_file_location(
        f"orchestrator_{revision}_{name}", file)
    past = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(past)
    return past


def stamps(store):
    folder = Path(store) / "adapter-fake" / "executions"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def records(store):
    folder = Path(store) / "adapter-fake"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def transitions(status):
    return [row["transition"] for row in status["journal"]]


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


def test_legacy_live_dispatch_never_relaunches_on_upgrade(tmp_path, clean_env):
    # ORCH-UPGRADE-RECOVERY: hold the actual 43b3511 worker inside
    # invocation and step with the new CLI. The old row has no
    # launch-protocol marker, so the new driver refuses to relaunch: no
    # execution stamp, no recovery claim, no retry, no charge and no
    # generation change. The live old worker still closes generation 1
    # with exactly one actual charge.
    repo = repo_fixture(tmp_path)
    past = past_driver(tmp_path, OLD_RECOVERY, "live")
    store = repo / ".harness" / "orch"
    clean_env.chdir(repo)
    env = plain_env()
    past.Driver().start(ticket=repo / "ticket.json",
                        target_ref="refs/archforge/orch-3-acceptance",
                        actions=[], cap_tokens=6500, paths=["mixed.txt"],
                        scope_id="mixed")
    entered, release = Event(), Event()
    measured = []
    original = past.FakeAdapter.invoke

    def held_invoke(adapter, key, packet):
        entered.set()
        assert release.wait(120)
        record = original(adapter, key, packet)
        measured.append(sum(record["usage"].values()))
        return record

    past.FakeAdapter.invoke = held_invoke
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(past.Driver().step, "mixed")
        try:
            assert entered.wait(120)
            before = cli("status", "mixed", cwd=repo, env=env)
            assert before["assignment"]["state"] == "dispatched"
            assert before["assignment"]["generation"] == 1
            # The old store migrates in place without rewriting history:
            # the marker column exists and the legacy row keeps zero.
            conn = sqlite3.connect(store / "store.db")
            try:
                columns = {row[1] for row in conn.execute(
                    "PRAGMA table_info(assignments)")}
                marker = conn.execute("SELECT launch_protocol FROM"
                                      " assignments").fetchone()[0]
            finally:
                conn.close()
            assert "launch_protocol" in columns and marker == 0
            refused = cli("step", "mixed", cwd=repo, env=env, expect=1)
            assert "Ambiguous legacy dispatch" in refused["reason"]
            held = cli("status", "mixed", cwd=repo, env=env)
            assert held["assignment"]["state"] == "dispatched"
            assert held["assignment"]["generation"] == 1
            assert held["assignment"]["charged_tokens"] == 0
            assert held["assignment"]["retry_spent"] == 0
            assert held["spend"] == before["spend"]
            assert held["journal"] == before["journal"]
            assert stamps(store) == [] and records(store) == []
        finally:
            release.set()
    worker.result()
    closed = cli("status", "mixed", cwd=repo, env=env)
    assert closed["scope"]["state"] == "closed"
    assert closed["assignment"]["state"] == "completed"
    assert closed["assignment"]["generation"] == 1
    assert stamps(store) == [] and len(records(store)) == 1
    assert closed["spend"]["charged"] == measured[0]
    assert not {"recovered", "retry", "repair", "unresolved"} \
        & set(transitions(closed))


def test_legacy_exited_dispatch_is_adopt_or_abandon_only(tmp_path, clean_env):
    # ORCH-UPGRADE-RECOVERY: the old lose script leaves an exited worker
    # whose outcome is unobservable. The new step refuses with the
    # ambiguous-legacy refusal and adds nothing; abandoning the
    # assignment settles the original reservation exactly once.
    repo = repo_fixture(tmp_path)
    past = past_driver(tmp_path, OLD_RECOVERY, "exited")
    store = repo / ".harness" / "orch"
    clean_env.chdir(repo)
    env = plain_env()
    past.Driver().start(ticket=repo / "ticket.json",
                        target_ref="refs/archforge/orch-3-acceptance",
                        actions=[], cap_tokens=6500, paths=["lost.txt"],
                        scope_id="lost", script="lose")
    loss = subprocess.run(
        [sys.executable, str(past.__file__), "step", "lost"],
        cwd=repo, env=plain_env(PYTHONPATH=str(ROOT)), capture_output=True,
        encoding="utf-8", errors="replace", timeout=120)
    assert loss.returncode == 70, (loss.returncode, loss.stdout, loss.stderr)
    before = cli("status", "lost", cwd=repo, env=env)
    assert before["assignment"]["state"] == "dispatched"
    assert before["assignment"]["generation"] == 1
    assert stamps(store) == [] and records(store) == []
    refused = cli("step", "lost", cwd=repo, env=env, expect=1)
    assert "Ambiguous legacy dispatch" in refused["reason"]
    after = cli("status", "lost", cwd=repo, env=env)
    assert after["assignment"]["state"] == "dispatched"
    assert after["assignment"]["generation"] == 1
    assert after["assignment"]["charged_tokens"] == 0
    assert after["assignment"]["retry_spent"] == 0
    assert after["spend"] == before["spend"]
    assert after["journal"] == before["journal"]
    assert stamps(store) == [] and records(store) == []
    abandoned = cli("abandon", "lost", cwd=repo, env=env)
    assert abandoned["assignment"]["state"] == "abandoned"
    assert abandoned["assignment"]["charged_tokens"] == \
        abandoned["assignment"]["reservation_tokens"]
    assert abandoned["spend"]["unknown"] is True
    assert transitions(abandoned).count("settled") == 1
    twice = cli("abandon", "lost", cwd=repo, env=env, expect=1)
    assert "already abandoned" in twice["reason"]
    final = cli("status", "lost", cwd=repo, env=env)
    assert transitions(final).count("settled") == 1


def test_ineligible_checkout_preserves_recorded_answer_and_budget(
        tmp_path, clean_env):
    # ORCH-ADOPTION-GRANT: checkout B has drifted past the granted
    # baseline. It may neither journal recovery nor charge, fail or
    # replace the recorded answer; checkout A at the granted baseline
    # still adopts that exact answer once, with one charge.
    repo = repo_fixture(tmp_path)
    other = worktree_fixture(repo, tmp_path / "other")
    store = repo / ".harness" / "orch"
    env = plain_env()
    try:
        grant(repo, env, scope="adopt", path="a.txt",
              ticket=repo / "ticket.json", script="crash")
        crashed = subprocess.run([*CLI, "step", "adopt"], cwd=repo, env=env,
                                 capture_output=True, encoding="utf-8",
                                 errors="replace", timeout=120)
        assert crashed.returncode == 70, (crashed.returncode, crashed.stdout,
                                          crashed.stderr)
        launched = cli("status", "adopt", cwd=repo, env=env)
        assert launched["assignment"]["state"] == "launched"
        assert launched["assignment"]["generation"] == 1
        assert len(records(store)) == 1
        advance_checkout(other, "advance.txt")
        refused = cli("step", "adopt", cwd=other, env=env, expect=1)
        assert "Caller is not at the granted baseline" in refused["reason"]
        untouched = cli("status", "adopt", cwd=repo, env=env)
        assert untouched["assignment"]["state"] == "launched"
        assert untouched["assignment"]["generation"] == 1
        assert untouched["assignment"]["charged_tokens"] == 0
        assert untouched["spend"] == launched["spend"]
        assert untouched["journal"] == launched["journal"]
        assert not {"recovered", "settled", "repair", "completed"} \
            & set(transitions(untouched))
        adopted = cli("step", "adopt", cwd=repo, env=env)
        assert adopted["scope"]["state"] == "closed"
        assert adopted["assignment"]["state"] == "completed"
        assert adopted["assignment"]["generation"] == 1
        record = json.loads(records(store)[0].read_text(encoding="utf-8"))
        assert adopted["spend"]["charged"] == \
            record["usage"]["input"] + record["usage"]["output"]
        assert "recovered" in transitions(adopted)
        assert len(records(store)) == 1
    finally:
        worktree_teardown(repo, other)


def test_legacy_override_cannot_admit_new_scope(tmp_path, clean_env):
    # ORCH-CANONICAL-STORE: seed a real pre-relocation store with the
    # actual e79c040 driver, settle its scope through the documented
    # override, and then try to start new work through the same
    # reconciliation shell. The recognized legacy store refuses every
    # start - overlapping or disjoint - and records nothing; the
    # canonical store remains the sole admission authority.
    repo = repo_fixture(tmp_path)
    other = worktree_fixture(repo, tmp_path / "other")
    legacy = other / ".harness" / "orch"
    env = plain_env()
    try:
        pre_move = tmp_path / "pre-move.py"
        out = subprocess.run(["git", "-C", str(ROOT), "show",
                              f"{OLD_RELOCATION}:orchestrator.py"], check=True,
                             capture_output=True)
        pre_move.write_bytes(out.stdout)
        old_env = plain_env(PYTHONPATH=str(ROOT))
        subprocess.run(
            [sys.executable, str(pre_move), "start", "--scope", "pre-move",
             "--path", "old.txt", "--target-ref",
             "refs/archforge/orch-3-acceptance", "--cap-tokens", "6500",
             "--ticket", str(other / "ticket.json")],
            cwd=other, env=old_env, check=True, capture_output=True,
            timeout=120)
        assert (legacy / "store.db").is_file()
        override = plain_env(ARCHFORGE_ORCH_DIR=str(legacy))
        cli("stop", "pre-move", cwd=other, env=override)
        stopped = cli("status", "pre-move", cwd=other, env=override)
        assert stopped["scope"]["state"] == "cancelled"
        grant(repo, env, scope="main-store", path="shared.txt",
              ticket=repo / "ticket.json")
        overlapping = grant(other, override, scope="legacy-store",
                            path="shared.txt", ticket=other / "ticket.json",
                            expect=1)
        assert str(legacy) in overlapping["reason"]
        assert "canonical repository store" in overlapping["reason"]
        disjoint = grant(other, override, scope="legacy-store",
                         path="fresh.txt", ticket=other / "ticket.json",
                         expect=1)
        assert str(legacy) in disjoint["reason"]
        listing = cli("scopes", cwd=other, env=override)["scopes"]
        assert [row["scope_id"] for row in listing] == ["pre-move"]
        canonical = cli("status", "main-store", cwd=repo, env=env)
        assert canonical["scope"]["state"] == "running"
    finally:
        worktree_teardown(repo, other)


def test_windows_trailing_alias_cannot_split_reservation(tmp_path, clean_env):
    # ORCH-PATH-IDENTITY: on Windows, docs and docs. name one directory.
    # The alias spellings are refused before admission records anything,
    # so a single reservation cannot be split in two; portable spellings
    # stay grantable.
    if os.name != "nt":
        pytest.skip("Windows path identity: the alias rule is Windows-only")
    repo = repo_fixture(tmp_path)
    store = tmp_path / "isolated"
    env = plain_env(ARCHFORGE_ORCH_DIR=str(store))
    (repo / "docs").mkdir()
    (repo / "docs" / "readme.txt").write_text("alias probe\n",
                                              encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True,
                   capture_output=True)
    commit(repo, "docs")
    dotted = repo / "docs."
    if dotted.exists():
        assert Path.samefile(repo / "docs", dotted), \
            "expected the volume to alias the trailing-dot spelling"
    granted = grant(repo, env, scope="canonical", path="docs",
                    ticket=repo / "ticket.json")
    assert granted["scope"]["paths"] == ["docs"]
    refused = grant(repo, env, scope="dotted", path="docs.",
                    ticket=repo / "ticket.json", expect=1)
    assert "Ambiguous Windows path alias" in refused["reason"]
    spaced = grant(repo, env, scope="spaced", path="docs ",
                   ticket=repo / "ticket.json", expect=1)
    assert "Ambiguous Windows path alias" in spaced["reason"]
    listing = cli("scopes", cwd=repo, env=env)["scopes"]
    assert [row["scope_id"] for row in listing] == ["canonical"]
    disjoint = grant(repo, env, scope="elsewhere", path="elsewhere/file.md",
                     ticket=repo / "ticket.json")
    assert disjoint["ok"] is True
    final = cli("scopes", cwd=repo, env=env)["scopes"]
    assert [row["scope_id"] for row in final] == ["canonical", "elsewhere"]
