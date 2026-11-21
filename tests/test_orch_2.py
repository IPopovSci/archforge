"""Acceptance cases for ORCH-2: the single-ticket orchestration slice.

Every scenario drives the real CLI in its own process against an isolated
store, so crashes are real process deaths and concurrent resumes are real
cross-process contention. Negative cases assert the refusal, not just the
happy path: each requirement's node must fail closed."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TICKET = ROOT / "tickets" / "ORCH-2.json"
CLI = [sys.executable, str(ROOT / "orchestrator.py")]
HEX64 = re.compile(r"^[a-f0-9]{64}$")
HEXKEY = re.compile(r"^[a-f0-9]{32}$")
PATHS = ["docs/usage/catalog.md"]


def env_for(store, **extra):
    env = {**os.environ, "ARCHFORGE_ORCH_DIR": str(store)}
    env.update({key: str(value) for key, value in extra.items()})
    return env


def orch(op, *args, env, expect=0, cwd=None):
    result = subprocess.run([*CLI, op, *args], cwd=cwd or ROOT,
                            capture_output=True, encoding="utf-8",
                            errors="replace", env=env, timeout=180)
    assert result.returncode == expect, (result.returncode, result.stdout,
                                         result.stderr)
    return json.loads(result.stdout)


def dies(op, *args, env, code=70):
    result = subprocess.run([*CLI, op, *args], cwd=ROOT, capture_output=True,
                            encoding="utf-8", errors="replace", env=env,
                            timeout=180)
    assert result.returncode == code, (result.returncode, result.stdout,
                                       result.stderr)
    return result


def start(env, *, scope=None, paths=PATHS, cap="50000", ticket=TICKET,
          script="ok", actions=(), expect=0, cwd=None):
    args = ["--ticket", str(ticket), "--target-ref",
            "refs/archforge/integration-test", "--cap-tokens", cap]
    args += [f"--path={p}" for p in paths]
    for action in actions:
        args += ["--action", action]
    if scope:
        args += ["--scope", scope]
    if script != "ok":
        args += ["--script", script]
    return orch("start", *args, env=env, expect=expect, cwd=cwd)


def transitions(status):
    return [row["transition"] for row in status["journal"]]


def records(store):
    folder = Path(store) / "adapter-fake"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def ticket_copy(store, name="ticket.json"):
    path = Path(store) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TICKET, path)
    return path


def test_uninterrupted_singleton_control(tmp_path):
    env = env_for(tmp_path / "control")
    started = start(env)
    scope = started["scope"]["id"]
    grant = started["scope"]["grant"]
    assert started["scope"]["state"] == "running"
    common = Path(subprocess.run(["git", "rev-parse", "--path-format=absolute",
                                  "--git-common-dir"], cwd=ROOT,
                                 capture_output=True, text=True,
                                 check=True).stdout.strip()).resolve()
    repository = common.parent if common.name == ".git" else common
    assert Path(grant["repository"]).resolve() == repository
    assert grant["target_ref"] == "refs/archforge/integration-test"
    assert grant["adapter"] == "fake" and grant["entry"] == "cli"
    assert grant["ticket"]["id"] == "ORCH-2"
    assert HEX64.match(grant["ticket"]["digest"])
    assert grant["actions"] == ["abandon", "pause", "resume", "step", "stop"]
    done = orch("step", scope, env=env)
    assert done["scope"]["state"] == "closed"
    assert done["assignment"]["state"] == "completed"
    assert done["assignment"]["usage_known"] is True
    assert 0 < done["spend"]["charged"] <= done["spend"]["reserved"]
    assert transitions(done) == ["granted", "dispatch intent", "completed",
                                 "scope closed"]
    assert len(records(tmp_path / "control")) == 1
    evidence = json.loads((Path(env["ARCHFORGE_ORCH_DIR"])
                           / done["assignment"]["evidence"]).read_text(
                               encoding="utf-8"))
    assert evidence["answer"]["worker"].startswith("fake:")
    assert evidence["checks"] == ["ticket-digest", "baseline",
                                   "applied-paths", "usage"]
    refused = orch("step", scope, env=env, expect=1)
    assert "no new launch" in refused["reason"]


def test_grant_records_terms_and_enforces_them(tmp_path):
    env = env_for(tmp_path / "grant")
    started = start(env, actions=("step", "stop"))
    scope = started["scope"]["id"]
    assert started["scope"]["actions"] == ["step", "stop"]
    refused = orch("pause", scope, env=env, expect=1)
    assert refused["reason"] == "Action not granted: pause"
    amended_store = tmp_path / "amended"
    ticket = ticket_copy(amended_store)
    start(env_for(amended_store), ticket=ticket, scope="amended")
    modified = json.loads(ticket.read_text(encoding="utf-8"))
    modified["intent"] = modified["intent"] + " Amended terms."
    ticket.write_text(json.dumps(modified, indent=2), encoding="utf-8")
    blocked = orch("step", "amended", env=env_for(amended_store), expect=1)
    assert "Ticket digest changed" in blocked["reason"]
    status = orch("status", "amended", env=env_for(amended_store))
    assert status["assignment"]["state"] == "blocked"
    vanishing_store = tmp_path / "vanishing"
    vanished = ticket_copy(vanishing_store, "vanishing.json")
    start(env_for(vanishing_store), ticket=vanished, scope="vanishing")
    vanished.unlink()
    missing = orch("step", "vanishing", env=env_for(vanishing_store), expect=1)
    assert "Missing mandatory evidence" in missing["reason"]
    orch("stop", scope, env=env)
    cancelled = orch("step", scope, env=env, expect=1)
    assert "Cancelled scope admits no new launches" in cancelled["reason"]
    duplicate = start(env, scope=scope, expect=1)
    assert duplicate["reason"] == f"Scope id already exists: {scope}"
    assert orch("status", scope, env=env)["scope"]["state"] == "cancelled"


def test_store_reserves_paths_and_budget_across_scopes(tmp_path):
    env = env_for(tmp_path / "store")
    start(env, scope="alpha")
    clash = start(env, scope="beta", paths=["docs/usage/catalog.md",
                                            "orchestrator.py"], expect=1)
    assert "Path reserved by active scope alpha" in clash["reason"]
    listing = orch("scopes", env=env)["scopes"]
    assert [row["scope_id"] for row in listing] == ["alpha"]
    disjoint = start(env, scope="gamma", paths=["orchestrator.py"])
    assert disjoint["scope"]["paths"] == ["orchestrator.py"]
    orch("stop", "alpha", env=env)
    freed = start(env, scope="delta")
    assert freed["scope"]["paths"] == PATHS
    start(env, scope="tiny", cap="10", paths=["docs/usage/research-results.md"])
    refused = orch("step", "tiny", env=env, expect=1)
    assert "Cap exhausted" in refused["reason"]
    assert records(tmp_path / "store") == []
    assert orch("status", "tiny", env=env)["spend"]["charged"] == 0


def test_dispatch_commits_intent_before_adapter_and_records_packet(tmp_path):
    store = tmp_path / "dispatch"
    env = env_for(store)
    start(env, scope="intent", script="crash")
    dies("step", "intent", env=env)
    status = orch("status", "intent", env=env)
    assert status["assignment"]["state"] == "dispatched"
    assert HEXKEY.match(status["assignment"]["dispatch_key"])
    assert status["assignment"]["reservation_tokens"] > 0
    assert transitions(status) == ["granted", "dispatch intent"]
    packet = json.loads((store / "attempts" / "intent-1" / "packet.json")
                        .read_text(encoding="utf-8"))
    assert packet["ticket"]["id"] == "ORCH-2"
    assert packet["allowed_paths"] == PATHS
    assert packet["sizes"]["total"] > 0 and packet["omitted"]
    assert sorted(packet["requirements"]) == [
        "ORCH-SLICE-BUDGET", "ORCH-SLICE-CLOSURE", "ORCH-SLICE-DISPATCH",
        "ORCH-SLICE-GRANT", "ORCH-SLICE-RECOVERY", "ORCH-SLICE-STORE"]
    assert packet["checks"] == ["ticket-digest", "baseline", "applied-paths",
                               "usage"]
    assert len(records(store)) == 1
    green_store = tmp_path / "green"
    green_env = env_for(green_store)
    start(green_env, scope="green")
    done = orch("step", "green", env=green_env)
    assert done["assignment"]["state"] == "completed"
    assert HEX64.match(done["assignment"]["packet_digest"])
    evidence = json.loads((green_store / done["assignment"]["evidence"])
                          .read_text(encoding="utf-8"))
    assert evidence["packet_digest"] == done["assignment"]["packet_digest"]
    packet_file = json.loads((green_store / "attempts" / "green-1"
                              / "packet.json").read_text(encoding="utf-8"))
    assert len(json.dumps(packet_file, sort_keys=True,
                          separators=(",", ":"))) \
        < done["assignment"]["reservation_tokens"]


def test_recovery_claims_once_and_recovers_by_dispatch_key(tmp_path):
    crashed_store = tmp_path / "crashed"
    env = env_for(crashed_store)
    start(env, scope="crashed", script="crash")
    dies("step", "crashed", env=env)
    processes = [subprocess.Popen([*CLI, "step", "crashed"], cwd=ROOT, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True) for _ in range(2)]
    for process in processes:
        process.communicate()
    assert all(process.returncode in (0, 1) for process in processes)
    recovered = orch("status", "crashed", env=env)
    assert recovered["assignment"]["state"] == "completed"
    assert transitions(recovered).count("recovery claim") == 1
    assert "recovered" in transitions(recovered)
    assert len(records(crashed_store)) == 1
    repeated = orch("step", "crashed", env=env, expect=1)
    assert "no new launch" in repeated["reason"]
    preinvoke_store = tmp_path / "preinvoke"
    preinvoke_env = env_for(preinvoke_store)
    start(preinvoke_env, scope="preinvoke")
    dies("step", "preinvoke", env=env_for(preinvoke_store,
                                          ARCHFORGE_STEP_CRASH="intent"))
    assert records(preinvoke_store) == []
    orch("step", "preinvoke", env=preinvoke_env)
    status = orch("status", "preinvoke", env=preinvoke_env)
    assert status["assignment"]["state"] == "completed"
    assert transitions(status).count("retry") == 1
    assert len(records(preinvoke_store)) == 1
    lost_store = tmp_path / "lost"
    lose_env = env_for(lost_store, ARCHFORGE_CLAIM_LEASE="0")
    start(lose_env, scope="lost", script="lose")
    dies("step", "lost", env=lose_env)
    dies("step", "lost", env=lose_env)
    blocked = orch("step", "lost", env=lose_env, expect=1)
    assert "Unresolvable launch" in blocked["reason"]
    again = orch("step", "lost", env=lose_env, expect=1)
    assert "blocked" in again["reason"]
    lost_status = orch("status", "lost", env=lose_env)
    assert transitions(lost_status).count("retry") == 1
    abandoned = orch("abandon", "lost", env=lose_env)
    assert abandoned["assignment"]["state"] == "abandoned"
    assert abandoned["spend"]["unknown"] is True
    assert abandoned["assignment"]["charged_tokens"] == \
        abandoned["assignment"]["reservation_tokens"]
    marker = lost_store / "attempts" / "lost-1" / "quarantined.json"
    assert json.loads(marker.read_text(encoding="utf-8"))["generation"] == 1
    twice = orch("abandon", "lost", env=lose_env, expect=1)
    assert "already abandoned" in twice["reason"]
    late = lost_store / "adapter-fake" / \
        f"{lost_status['assignment']['dispatch_key']}.json"
    late.write_text(json.dumps({"status": "completed", "worker": "fake:late",
                                "answer": "late", "applied": PATHS,
                                "usage": {"input": 1, "output": 1}},
                               indent=2), encoding="utf-8")
    fenced = orch("step", "lost", env=lose_env, expect=1)
    assert "no new launch" in fenced["reason"]
    final = orch("status", "lost", env=lose_env)
    assert final["assignment"]["state"] == "abandoned"
    assert "late answer fenced" in transitions(final)
    assert late.is_file()


def test_budget_reserves_before_invoke_and_reports_totals(tmp_path):
    costed_store = tmp_path / "costed"
    env = env_for(costed_store)
    start(env, scope="costed")
    done = orch("step", "costed", env=env)
    evidence = json.loads((costed_store / done["assignment"]["evidence"])
                          .read_text(encoding="utf-8"))
    usage = evidence["answer"]["usage"]
    assert done["spend"]["charged"] == usage["input"] + usage["output"]
    assert done["spend"]["reserved"] == done["assignment"]["reservation_tokens"]
    assert done["spend"]["charged"] <= done["spend"]["reserved"]
    assert done["spend"]["unknown"] is False and done["spend"]["cap"] == 50000
    lost_store = tmp_path / "lostcost"
    lost_env = env_for(lost_store)
    start(lost_env, scope="lostcost", script="lose")
    dies("step", "lostcost", env=lost_env)
    orch("abandon", "lostcost", env=lost_env)
    settled = orch("status", "lostcost", env=lost_env)
    assert settled["spend"]["charged"] == \
        settled["assignment"]["reservation_tokens"]
    assert settled["spend"]["unknown"] is True


def test_closure_requires_checks_and_fences_cancelled_results(tmp_path):
    drifting_store = tmp_path / "drifting"
    env = env_for(drifting_store)
    start(env, scope="drifting", script="check-fail")
    first = orch("step", "drifting", env=env, expect=1)
    assert "failed checks: applied-paths" in first["reason"]
    status = orch("status", "drifting", env=env)
    assert status["assignment"]["generation"] == 2
    assert status["assignment"]["state"] == "ready"
    assert status["assignment"]["repair_count"] == 1
    second = orch("step", "drifting", env=env, expect=1)
    assert "failed checks: applied-paths" in second["reason"]
    third = orch("step", "drifting", env=env, expect=1)
    assert "Repair ceiling reached" in third["reason"]
    exhausted = orch("status", "drifting", env=env)
    assert exhausted["assignment"]["state"] == "blocked"
    assert "repair" in transitions(exhausted)
    midflight_store = tmp_path / "midflight"
    midflight_env = env_for(midflight_store)
    start(midflight_env, scope="midflight", script="crash")
    dies("step", "midflight", env=midflight_env)
    key = orch("status", "midflight", env=midflight_env)["assignment"][
        "dispatch_key"]
    orch("stop", "midflight", env=midflight_env)
    late = orch("step", "midflight", env=midflight_env, expect=1)
    assert "Cancelled scope admits no new launches" in late["reason"]
    fenced = orch("status", "midflight", env=midflight_env)
    assert fenced["assignment"]["state"] == "dispatched"
    assert fenced["scope"]["state"] == "cancelled"
    assert "late answer fenced" in transitions(fenced)
    assert (midflight_store / "adapter-fake" / f"{key}.json").is_file()
    assert fenced["spend"]["reserved"] > fenced["spend"]["charged"]


def test_failed_launches_charge_and_bound_the_budget(tmp_path):
    # Measure one launch first, then grant a cap between one and two
    # attempts' reservations, whatever the packet size drifts to.
    measure_store = tmp_path / "measure"
    measure_env = env_for(measure_store)
    start(measure_env, scope="measure", script="check-fail")
    orch("step", "measure", env=measure_env, expect=1)
    reservation = orch("status", "measure",
                       env=measure_env)["spend"]["reserved"]
    assert reservation > 6
    store = tmp_path / "escape"
    env = env_for(store)
    cap = str(reservation * 3 // 2)
    start(env, scope="escape", cap=cap, script="check-fail")
    first = orch("step", "escape", env=env, expect=1)
    assert "failed checks: applied-paths" in first["reason"]
    status = orch("status", "escape", env=env)
    assert status["assignment"]["generation"] == 2
    assert status["assignment"]["state"] == "ready"
    assert 0 < status["spend"]["charged"] == status["spend"]["reserved"]
    assert status["spend"]["unknown"] is True
    assert "settled" in transitions(status)
    assert len(records(store)) == 1
    refused = orch("step", "escape", env=env, expect=1)
    assert "Cap exhausted" in refused["reason"]
    final = orch("status", "escape", env=env)
    assert final["spend"]["charged"] == final["spend"]["reserved"]
    assert len(records(store)) == 1
    usage = json.loads(records(store)[0].read_text(
        encoding="utf-8"))["usage"]
    assert usage["input"] + usage["output"] < int(cap)


def test_recovery_rechecks_grant_terms_before_any_effect(tmp_path):
    store = tmp_path / "stale"
    env = env_for(store)
    ticket = ticket_copy(store, "stale.json")
    start(env, scope="stale", ticket=ticket)
    dies("step", "stale", env=env_for(store, ARCHFORGE_STEP_CRASH="intent"))
    assert records(store) == []
    amended = json.loads(ticket.read_text(encoding="utf-8"))
    amended["intent"] = amended["intent"] + " Amended terms."
    ticket.write_text(json.dumps(amended, indent=2), encoding="utf-8")
    blocked = orch("step", "stale", env=env, expect=1)
    assert "Ticket digest changed" in blocked["reason"]
    status = orch("status", "stale", env=env)
    assert status["assignment"]["state"] == "blocked"
    assert not status["assignment"]["retry_spent"]
    assert "unresolved" in transitions(status)
    assert records(store) == []
    abandoned = orch("abandon", "stale", env=env)
    assert abandoned["assignment"]["charged_tokens"] \
        == abandoned["assignment"]["reservation_tokens"]
    assert abandoned["spend"]["unknown"] is True
    assert records(store) == []


def test_path_reservations_overlap_across_subtrees(tmp_path):
    env = env_for(tmp_path / "overlap")
    start(env, scope="tree", paths=["docs"])
    refused = start(env, scope="under", paths=["docs/file.md"], expect=1)
    assert "Path reserved by active scope tree" in refused["reason"]
    assert "overlaps" in refused["reason"]
    disjoint = start(env, scope="elsewhere", paths=["tests/test_orch_2.py"])
    assert disjoint["scope"]["paths"] == ["tests/test_orch_2.py"]
    orch("stop", "tree", env=env)
    freed = start(env, scope="under", paths=["docs/file.md"])
    assert freed["scope"]["paths"] == ["docs/file.md"]


def test_store_is_shared_across_linked_worktrees(tmp_path):
    # One throwaway repository with two linked worktrees: the default store
    # must belong to the repository, so a reservation taken in one checkout
    # fences the same path in the other.
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("orchestrator.py", "harness.py"):
        shutil.copyfile(ROOT / name, repo / name)
    (repo / "tickets").mkdir()
    shutil.copyfile(TICKET, repo / "tickets" / "ORCH-2.json")
    (repo / ".gitignore").write_text(".harness/\n__pycache__/\n"
                                     ".pytest_cache/\n", encoding="utf-8")
    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                      check=True)
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.name=probe", "-c", "user.email=probe@local", "commit",
        "-q", "-m", "probe base")
    other = tmp_path / "other"
    git("worktree", "add", "--detach", str(other), "HEAD")
    plain = {k: v for k, v in os.environ.items()
             if k != "ARCHFORGE_ORCH_DIR"}
    first = start(plain, scope="awt", paths=["docs/probe-overlap.md"],
                  ticket=repo / "tickets" / "ORCH-2.json", cwd=repo)
    assert first["ok"] is True
    refused = start(plain, scope="bwt", paths=["docs/probe-overlap.md"],
                    ticket=other / "tickets" / "ORCH-2.json", cwd=other,
                    expect=1)
    assert "Path reserved by active scope awt" in refused["reason"]
    listing = orch("scopes", cwd=other, env=plain)
    assert any(row["scope_id"] == "awt" for row in listing["scopes"])
    assert (repo / ".harness" / "orch" / "store.db").is_file()
    assert not (other / ".harness" / "orch").exists()
