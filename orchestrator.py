"""Durable scope orchestration for the initial single-ticket slice of the
ORCH-1 design (docs/usage/orchestration-design.md).

One serial dispatcher over a small transactional store shared by every
entry point. An operator grant starts a named scope for one approved
ticket; ``step`` computes the next action deterministically and spends no
model calls: the bundled fake adapter is the worker seam, and native
adapter conformance is a later reviewed contract. The dispatch identity is
persisted before the adapter is invoked, so a restart can reconcile an
uncertain assignment exactly once, and an unresolvable launch blocks
until the operator abandons it.

Deterministic fault injection for recovery tests: ARCHFORGE_STEP_CRASH
=intent exits right after the dispatch intent commits;
ARCHFORGE_CLAIM_LEASE overrides the recovery-claim lease in seconds.
Neither variable affects ordinary runs."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import harness as h

ACTIVE_STATES = ("running", "paused")
UNCERTAIN_STATES = ("dispatched", "reconciling")
ABANDONABLE_STATES = (*UNCERTAIN_STATES, "blocked")
DEFAULT_ACTIONS = ("step", "pause", "resume", "stop", "abandon")
REPAIR_CEILING = 2
OUT_ALLOWANCE = 1024
FOLLOWUP_ALLOWANCE = 256
PACKET_CHECKS = ("ticket-digest", "baseline", "applied-paths", "usage")


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _lease():
    try:
        return max(0.0, float(os.environ.get("ARCHFORGE_CLAIM_LEASE", "2")))
    except ValueError:
        return 2.0


def _overlaps(new, held):
    """Two granted paths overlap when they are equal or one claims the
    subtree rooted at the other, so a directory reservation fences every
    path beneath it."""
    new = new.replace("\\", "/").rstrip("/")
    held = held.replace("\\", "/").rstrip("/")
    return (new == held or new.startswith(held + "/")
            or held.startswith(new + "/"))


class FakeAdapter:
    """Deterministic worker seam: records each launch keyed by the driver's
    dispatch identity so recovery can look the job up, and never invokes a
    model. The packet's "script" field selects the behavior: "ok" records
    and returns; "crash" records the launch then dies before the driver
    can observe the outcome; "lose" dies without recording, so the launch
    is unobservable and only abandonment can settle it; "check-fail"
    records an answer whose applied paths leave the granted write set."""

    name = "fake"

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def _answer(self, dispatch_key, packet):
        record = {
            "status": "completed",
            "worker": f"fake:{dispatch_key[:8]}",
            "answer": f"applied {packet['ticket']['id']} generation {packet['generation']}",
            "applied": (["outside/granted/path"]
                        if packet.get("script") == "check-fail"
                        else sorted(packet["allowed_paths"])),
            "usage": {"input": len(_canon(packet)), "output": 128},
        }
        path = self.folder / f"{dispatch_key}.json"
        staged = path.with_suffix(".tmp")
        staged.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(staged, path)
        return record

    def invoke(self, dispatch_key, packet):
        if packet.get("script") == "lose":
            os._exit(70)
        record = self._answer(dispatch_key, packet)
        if packet.get("script") == "crash":
            os._exit(70)
        return record

    def lookup(self, dispatch_key):
        path = self.folder / f"{dispatch_key}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


ADAPTERS = {"fake": FakeAdapter}


class Driver:
    """The trusted driver: owns the store, the grant checks and every state
    transition. Workers only answer; nothing here accepts a self-report
    without the recorded digests, lease and applicable checks."""

    def __init__(self, root=None):
        self.root = Path(root or h.git("rev-parse", "--show-toplevel")).resolve()
        # The store belongs to the repository, not to one checkout: every
        # linked worktree shares the common git directory, so scopes started
        # from different worktrees of one repository serialize against the
        # same reservations and budget.
        common = Path(h.git("rev-parse", "--path-format=absolute",
                            "--git-common-dir")).resolve()
        self.repo = (common.parent if common.name == ".git" else common).resolve()
        override = os.environ.get("ARCHFORGE_ORCH_DIR")
        self.orch = (Path(override).resolve() if override
                     else self.repo / ".harness" / "orch")
        self.orch.mkdir(parents=True, exist_ok=True)
        self.db = self.orch / "store.db"
        self._init_db()

    def _init_db(self):
        conn = self._db()
        try:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS scopes(
                scope_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL,
                ticket_path TEXT NOT NULL, ticket_digest TEXT NOT NULL,
                target_ref TEXT NOT NULL, adapter TEXT NOT NULL,
                actions TEXT NOT NULL, paths TEXT NOT NULL, script TEXT NOT NULL,
                cap_tokens INTEGER NOT NULL, state TEXT NOT NULL,
                grant_json TEXT NOT NULL, base_revision TEXT NOT NULL,
                created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS assignments(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_id TEXT NOT NULL, generation INTEGER NOT NULL,
                state TEXT NOT NULL, dispatch_key TEXT UNIQUE,
                claimant TEXT NOT NULL DEFAULT '', claimed_at REAL,
                packet_digest TEXT NOT NULL DEFAULT '',
                reservation_tokens INTEGER NOT NULL DEFAULT 0,
                charged_tokens INTEGER NOT NULL DEFAULT 0,
                usage_known INTEGER NOT NULL DEFAULT 1,
                settled INTEGER NOT NULL DEFAULT 0,
                repair_count INTEGER NOT NULL DEFAULT 0,
                retry_spent INTEGER NOT NULL DEFAULT 0,
                evidence TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                UNIQUE(scope_id, generation));
            CREATE TABLE IF NOT EXISTS journal(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_id TEXT NOT NULL, generation INTEGER NOT NULL,
                transition TEXT NOT NULL, reason TEXT NOT NULL,
                artifact TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS reservations(
                path TEXT NOT NULL, scope_id TEXT NOT NULL,
                PRIMARY KEY (path, scope_id));
            """)
        finally:
            conn.close()

    def _db(self):
        conn = sqlite3.connect(self.db, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @contextmanager
    def _write(self):
        """One durable transition per call: BEGIN IMMEDIATE serializes
        concurrent drivers, commit persists the effect, any failure rolls
        the store back to the prior durable state."""
        conn = self._db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def _read(self):
        conn = self._db()
        try:
            yield conn
        finally:
            conn.close()

    def _note(self, conn, scope_id, generation, transition, reason, artifact=""):
        conn.execute("INSERT INTO journal(scope_id, generation, transition,"
                     " reason, artifact, at) VALUES(?,?,?,?,?,?)",
                     (scope_id, generation, transition, reason[:500], artifact,
                      time.time()))

    def _scope(self, conn, scope_id):
        row = conn.execute("SELECT * FROM scopes WHERE scope_id=?",
                           (scope_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown scope: {scope_id}")
        return row

    def _assignment(self, conn, scope_id):
        row = conn.execute("SELECT * FROM assignments WHERE scope_id=?"
                           " ORDER BY generation DESC LIMIT 1",
                           (scope_id,)).fetchone()
        if row is None:
            raise ValueError(f"Scope has no assignment: {scope_id}")
        return row

    def _require_action(self, scope, action):
        if action not in json.loads(scope["actions"]):
            raise ValueError(f"Action not granted: {action}")

    def _ticket(self, scope):
        path = Path(scope["ticket_path"])
        try:
            ticket = h.Ticket.model_validate_json(path.read_bytes())
        except OSError as exc:
            raise ValueError(f"Missing mandatory evidence: ticket {path} ({exc})") from None
        if ticket.id != scope["ticket_id"]:
            raise ValueError(f"Ticket id changed: {ticket.id}")
        return ticket

    def _packet(self, scope, assignment, ticket):
        packet = {
            "version": 1,
            "scope": scope["scope_id"],
            "ticket": {"id": scope["ticket_id"], "digest": scope["ticket_digest"],
                       "intent": ticket.intent},
            "generation": assignment["generation"],
            "base_revision": scope["base_revision"],
            "requirements": dict(ticket.requirements),
            "allowed_paths": json.loads(scope["paths"]),
            "checks": list(PACKET_CHECKS),
            "budget": {"cap_tokens": scope["cap_tokens"],
                       "output_allowance": OUT_ALLOWANCE,
                       "followup_allowance": FOLLOWUP_ALLOWANCE},
            "script": scope["script"],
        }
        packet["sizes"] = {"intent": len(ticket.intent),
                           "requirements": len(_canon(packet["requirements"])),
                           "total": len(_canon(packet))}
        packet["omitted"] = ["trail excerpts: none in the single-ticket slice"]
        return packet

    def start(self, *, ticket, adapter="fake", target_ref, actions, cap_tokens,
              paths, scope_id=None, script="ok"):
        ticket_path = Path(ticket).resolve()
        try:
            parsed = h.Ticket.model_validate_json(ticket_path.read_bytes())
        except OSError as exc:
            raise ValueError(f"Unreadable ticket {ticket_path}: {exc}") from None
        if adapter not in ADAPTERS:
            raise ValueError(f"Unknown worker adapter: {adapter}")
        actions = sorted(set(actions)) if actions else sorted(DEFAULT_ACTIONS)
        if not actions or any(a not in DEFAULT_ACTIONS for a in actions):
            raise ValueError(f"Expected granted actions from {DEFAULT_ACTIONS}")
        if not isinstance(cap_tokens, int) or isinstance(cap_tokens, bool) \
                or cap_tokens < 1:
            raise ValueError("Expected a positive spend cap")
        if not paths or any(not p for p in paths):
            raise ValueError("Expected the granted write set")
        for path in paths:
            if Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError(f"Expected repository-relative paths: {path}")
        paths = sorted(set(paths))
        scope_id = scope_id or f"scope-{uuid.uuid4().hex[:8]}"
        if Path(scope_id).is_absolute() or "/" in scope_id:
            raise ValueError(f"Invalid scope id: {scope_id}")
        grant = {"version": 1, "repository": str(self.repo),
                 "target_ref": target_ref,
                 "ticket": {"id": parsed.id, "digest": h.ticket_digest(parsed),
                            "path": str(ticket_path)},
                 "adapter": adapter, "actions": actions, "paths": paths,
                 "cap_tokens": cap_tokens, "entry": "cli"}
        with self._write() as tx:
            if tx.execute("SELECT 1 FROM scopes WHERE scope_id=?",
                           (scope_id,)).fetchone():
                raise ValueError(f"Scope id already exists: {scope_id}")
            held = list(tx.execute(
                "SELECT r.path, r.scope_id FROM reservations r JOIN scopes s"
                " ON s.scope_id=r.scope_id WHERE s.state IN (?,?)"
                " AND r.scope_id<>?",
                (*ACTIVE_STATES, scope_id)))
            for path in paths:
                clash = next((row for row in held
                              if _overlaps(path, row["path"])), None)
                if clash is not None:
                    raise ValueError(f"Path reserved by active scope "
                                     f"{clash['scope_id']}: {path} (overlaps "
                                     f"{clash['path']})")
            base = h.clean_revision()
            tx.execute("INSERT INTO scopes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (scope_id, parsed.id, str(ticket_path),
                        grant["ticket"]["digest"], target_ref, adapter,
                        _canon(actions), _canon(paths), script, cap_tokens,
                        "running", _canon(grant), base, time.time()))
            for path in paths:
                tx.execute("INSERT INTO reservations VALUES(?,?)",
                           (path, scope_id))
            tx.execute("INSERT INTO assignments(scope_id, generation, state,"
                       " created_at) VALUES(?,?,'ready',?)",
                       (scope_id, 1, time.time()))
            self._note(tx, scope_id, 1, "granted",
                       "operator grant recorded against exact terms",
                       _digest(_canon(grant))[:16])
        return self.status(scope_id)

    def _dispatch(self, conn, scope, assignment, ticket):
        packet = self._packet(scope, assignment, ticket)
        canonical = _canon(packet)
        reservation = len(canonical) + OUT_ALLOWANCE + FOLLOWUP_ALLOWANCE
        # Admission counts every committed token: real launches already
        # charged, plus the reservations still held by uncertain launches.
        # A failed attempt has charged its reservation, so repeated repairs
        # cannot free room for another attempt against the same cap.
        committed = conn.execute(
            "SELECT COALESCE(SUM(charged_tokens),0) + COALESCE(SUM(CASE"
            " WHEN charged_tokens=0 THEN reservation_tokens ELSE 0 END),0)"
            " AS total FROM assignments WHERE scope_id=?",
            (scope["scope_id"],)).fetchone()["total"]
        if committed + reservation > scope["cap_tokens"]:
            raise ValueError(f"Cap exhausted: need {committed + reservation},"
                             f" cap {scope['cap_tokens']}; amend through a new"
                             " grant")
        key = uuid.uuid4().hex
        conn.execute("UPDATE assignments SET state='dispatched', dispatch_key=?,"
                     " reservation_tokens=?, packet_digest=? WHERE id=?",
                     (key, reservation, _digest(canonical), assignment["id"]))
        attempt = self.orch / "attempts" / f"{scope['scope_id']}-{assignment['generation']}"
        attempt.mkdir(parents=True, exist_ok=True)
        artifact = attempt / "packet.json"
        artifact.write_text(json.dumps(packet, indent=2, sort_keys=True),
                            encoding="utf-8")
        self._note(conn, scope["scope_id"], assignment["generation"],
                   "dispatch intent",
                   "committed with reservation before adapter invocation",
                   str(artifact.relative_to(self.orch)))
        return packet, key

    def _check(self, scope, assignment, answer):
        failures = []
        try:
            if h.ticket_digest(self._ticket(scope)) != scope["ticket_digest"]:
                failures.append("ticket-digest")
        except ValueError:
            failures.append("ticket-digest")
        if h.git("rev-parse", "HEAD") != scope["base_revision"]:
            failures.append("baseline")
        applied = answer.get("applied")
        if not isinstance(applied, list) or not applied \
                or not set(applied) <= set(json.loads(scope["paths"])):
            failures.append("applied-paths")
        usage = answer.get("usage")
        if isinstance(usage, dict) and isinstance(usage.get("input"), int) \
                and isinstance(usage.get("output"), int) \
                and usage["input"] + usage["output"] > assignment["reservation_tokens"]:
            failures.append("usage")
        return failures

    def _accept(self, scope_id, dispatch_key, answer, claim=""):
        """Bind one worker answer to its exact dispatch identity. Refusals
        that must persist a state change record it inside the transaction
        and surface after it commits, so a refusal never rolls back the
        durable evidence of why it refused."""
        failure = None
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            row = tx.execute("SELECT * FROM assignments WHERE dispatch_key=?",
                             (dispatch_key,)).fetchone()
            generation = row["generation"] if row is not None else 0
            if scope["state"] == "cancelled":
                self._note(tx, scope_id, generation, "late answer fenced",
                           "cancelled scope preserves the candidate and spend"
                           " accounting without acceptance")
                failure = "Late answer fenced: scope is cancelled"
            elif row is None or row["state"] == "abandoned":
                self._note(tx, scope_id, generation, "late answer fenced",
                           "abandoned generation cannot advance")
                failure = "Late answer fenced: abandoned generation"
            elif row["state"] not in UNCERTAIN_STATES:
                failure = "Assignment no longer owns its lease"
            elif row["state"] == "reconciling" and row["claimant"] != claim:
                failure = "Recovery claim was lost before acceptance"
            else:
                failures = self._check(scope, row, answer)
                if failures:
                    repair = row["repair_count"] + 1
                    reason = f"failed checks: {', '.join(failures)}"
                    if not row["settled"] and not row["charged_tokens"]:
                        # A failed launch is a real launch: its untrusted
                        # usage stays charged at the conservative reservation,
                        # exactly as an abandonment would settle it.
                        tx.execute("UPDATE assignments SET charged_tokens=?,"
                                   " usage_known=0, settled=1 WHERE id=?",
                                   (row["reservation_tokens"], row["id"]))
                        self._note(tx, scope_id, generation, "settled",
                                   "failed launch charged its conservative"
                                   " reservation once")
                    if repair > REPAIR_CEILING:
                        tx.execute("UPDATE assignments SET state='blocked',"
                                   " repair_count=? WHERE id=?",
                                   (repair, row["id"]))
                        self._note(tx, scope_id, generation, "unresolved",
                                   f"{reason}; repair ceiling {REPAIR_CEILING}"
                                   " reached, revised obligations require a new"
                                   " grant")
                        failure = ("Repair ceiling reached; a new grant is"
                                    " required")
                    else:
                        tx.execute("UPDATE assignments SET state='failed',"
                                   " repair_count=? WHERE id=?",
                                   (repair, row["id"]))
                        tx.execute("INSERT INTO assignments(scope_id, generation,"
                                   " state, repair_count, created_at) VALUES"
                                   " (?,?, 'ready', ?,?)",
                                   (scope_id, generation + 1, repair,
                                    time.time()))
                        self._note(tx, scope_id, generation, "repair",
                                   f"{reason}; bounded diagnostic returned to the"
                                   " worker")
                        failure = (f"Repair dispatched as generation "
                                   f"{generation + 1}: {reason}")
                else:
                    usage = answer.get("usage")
                    known = isinstance(usage, dict) and isinstance(
                        usage.get("input"), int) and isinstance(
                        usage.get("output"), int)
                    charged = (usage["input"] + usage["output"] if known
                               else row["reservation_tokens"])
                    attempt = self.orch / "attempts" / f"{scope_id}-{generation}"
                    attempt.mkdir(parents=True, exist_ok=True)
                    evidence = attempt / "evidence.json"
                    evidence.write_text(json.dumps(
                        {"answer": answer, "checks": list(PACKET_CHECKS),
                         "packet_digest": row["packet_digest"]},
                        indent=2, sort_keys=True), encoding="utf-8")
                    tx.execute("UPDATE assignments SET state='completed',"
                               " charged_tokens=?, usage_known=?, evidence=?"
                               " WHERE id=?",
                               (charged, int(known),
                                str(evidence.relative_to(self.orch)),
                                row["id"]))
                    self._note(tx, scope_id, generation, "completed",
                               "answer bound to the exact dispatch identity"
                               " after checks",
                               str(evidence.relative_to(self.orch)))
                    active = self._assignment(tx, scope_id)
                    if active["state"] == "completed":
                        tx.execute("UPDATE scopes SET state='closed' WHERE"
                                   " scope_id=?", (scope_id,))
                        self._note(tx, scope_id, generation, "scope closed",
                                   "singleton scope complete")
        if failure is not None:
            raise ValueError(failure)
        return self.status(scope_id)

    def _claim(self, conn, scope, assignment, claim):
        """Claim the recovery of an uncertain assignment once per lease: a
        concurrent claimant stands down without launching anything."""
        if assignment["state"] == "reconciling" and assignment["claimant"] \
                and assignment["claimant"] != claim \
                and time.time() - (assignment["claimed_at"] or 0) < _lease():
            raise ValueError("Recovery claim is held; no new claims while the"
                             " outcome is uncertain")
        conn.execute("UPDATE assignments SET state='reconciling', claimant=?,"
                     " claimed_at=? WHERE id=?",
                     (claim, time.time(), assignment["id"]))
        self._note(conn, scope["scope_id"], assignment["generation"],
                   "recovery claim",
                   "uncertain outcome reconciled by the recorded dispatch identity")
        return assignment["dispatch_key"]

    def step(self, scope_id):
        claim = uuid.uuid4().hex
        blocked = None
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            assignment = self._assignment(tx, scope_id)
            if scope["state"] == "paused":
                blocked = "Scope is paused; resume before dispatching"
            elif scope["state"] in ("cancelled", "closed"):
                if scope["state"] == "cancelled":
                    self._fenced_answer(tx, scope, assignment)
                blocked = (f"{scope['state'].capitalize()} scope admits no new"
                           " launches")
            elif "step" not in json.loads(scope["actions"]):
                blocked = "Action not granted: step"
            else:
                fresh = assignment["state"] == "ready"
                if fresh:
                    try:
                        ticket = self._ticket(scope)
                        if h.ticket_digest(ticket) != scope["ticket_digest"]:
                            blocked = "Ticket digest changed; scope blocked"
                        elif h.git("rev-parse", "HEAD") != scope["base_revision"]:
                            blocked = "Baseline revision moved; scope blocked"
                    except ValueError as exc:
                        blocked = str(exc)
                    if blocked is not None:
                        tx.execute("UPDATE assignments SET state='blocked'"
                                   " WHERE id=?", (assignment["id"],))
                        self._note(tx, scope_id, assignment["generation"],
                                   "unresolved", blocked)
                    else:
                        packet, key = self._dispatch(tx, scope, assignment,
                                                     ticket)
                elif assignment["state"] in UNCERTAIN_STATES:
                    key = self._claim(tx, scope, assignment, claim)
                    # A resume is an effect under the recorded grant: changed
                    # terms block before any lookup, adoption or retry could
                    # spend. The fresh-dispatch branch enforces the same rule.
                    try:
                        if h.ticket_digest(self._ticket(scope)) \
                                != scope["ticket_digest"]:
                            blocked = "Ticket digest changed; scope blocked"
                        elif h.git("rev-parse", "HEAD") \
                                != scope["base_revision"]:
                            blocked = "Baseline revision moved; scope blocked"
                    except ValueError as exc:
                        blocked = str(exc)
                    if blocked is not None:
                        tx.execute("UPDATE assignments SET state='blocked'"
                                   " WHERE id=?", (assignment["id"],))
                        self._note(tx, scope_id, assignment["generation"],
                                   "unresolved", blocked)
                    packet = None
                else:
                    self._fenced_answer(tx, scope, assignment)
                    blocked = (f"Assignment is {assignment['state']}; no new"
                               " launch")
        if blocked is not None:
            raise ValueError(blocked)
        if fresh and os.environ.get("ARCHFORGE_STEP_CRASH") == "intent":
            os._exit(70)
        adapter = ADAPTERS[scope["adapter"]](self.orch / f"adapter-{scope['adapter']}")
        if fresh:
            return self._accept(scope_id, key, adapter.invoke(key, packet))
        record = adapter.lookup(key)
        if record is not None:
            with self._write() as tx:
                self._note(tx, scope_id, assignment["generation"], "recovered",
                           "lookup by the recorded dispatch key adopted the same"
                           " job with one reservation")
            return self._accept(scope_id, key, record, claim)
        unresolved = None
        with self._write() as tx:
            row = tx.execute("SELECT * FROM assignments WHERE dispatch_key=?",
                             (key,)).fetchone()
            if row["retry_spent"]:
                tx.execute("UPDATE assignments SET state='blocked' WHERE id=?",
                           (row["id"],))
                self._note(tx, scope_id, row["generation"], "unresolved",
                           "unresolvable launch; repeated resume cannot launch"
                           " again; operator abandonment required")
                unresolved = ("Unresolvable launch: repeated resume cannot"
                              " launch again; abandon the assignment or wait for"
                              " the operator")
            else:
                attempt = self.orch / "attempts" / f"{scope_id}-{row['generation']}"
                try:
                    packet = json.loads((attempt / "packet.json").read_text(
                        encoding="utf-8"))
                    if _digest(_canon(packet)) != row["packet_digest"]:
                        raise OSError("packet digest mismatch")
                except OSError:
                    tx.execute("UPDATE assignments SET state='blocked'"
                               " WHERE id=?", (row["id"],))
                    self._note(tx, scope_id, row["generation"], "unresolved",
                               "original packet unavailable or altered;"
                               " operator abandonment required")
                    unresolved = ("Original packet unavailable or altered;"
                                  " operator abandonment required")
                else:
                    tx.execute("UPDATE assignments SET retry_spent=1 WHERE"
                                " id=?", (row["id"],))
                    self._note(tx, scope_id, row["generation"], "retry",
                               "bounded retry replaying the original packet")
        if unresolved is not None:
            raise ValueError(unresolved)
        return self._accept(scope_id, key, adapter.invoke(key, packet), claim)

    def _fenced_answer(self, conn, scope, assignment):
        """A cancelled, blocked or abandoned assignment keeps a late answer
        for audit without ever advancing the fenced generation."""
        uncertain = (assignment["state"] in UNCERTAIN_STATES
                     and scope["state"] == "cancelled")
        fenced = assignment["state"] in ("abandoned", "blocked")
        if not (uncertain or fenced) or not assignment["dispatch_key"]:
            return
        adapter = ADAPTERS[scope["adapter"]](self.orch / f"adapter-{scope['adapter']}")
        if adapter.lookup(assignment["dispatch_key"]) is None:
            return
        self._note(conn, scope["scope_id"], assignment["generation"],
                   "late answer fenced",
                   "late evidence retained for audit; the fenced generation"
                   " cannot advance",
                   f"adapter-{scope['adapter']}/{assignment['dispatch_key']}.json")

    def pause(self, scope_id):
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            self._require_action(scope, "pause")
            if scope["state"] != "running":
                raise ValueError(f"Cannot pause a {scope['state']} scope")
            generation = self._assignment(tx, scope_id)["generation"]
            tx.execute("UPDATE scopes SET state='paused' WHERE scope_id=?",
                       (scope_id,))
            self._note(tx, scope_id, generation, "paused",
                       "operator paused the scope; dispatch refused until"
                       " resumed")
        return self.status(scope_id)

    def resume(self, scope_id):
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            self._require_action(scope, "resume")
            if scope["state"] != "paused":
                raise ValueError(f"Cannot resume a {scope['state']} scope")
            generation = self._assignment(tx, scope_id)["generation"]
            tx.execute("UPDATE scopes SET state='running' WHERE scope_id=?",
                       (scope_id,))
            self._note(tx, scope_id, generation, "resumed",
                       "paused scope resumed by the operator")
        return self.status(scope_id)

    def stop(self, scope_id):
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            self._require_action(scope, "stop")
            if scope["state"] not in ACTIVE_STATES:
                raise ValueError(f"Cannot stop a {scope['state']} scope")
            generation = self._assignment(tx, scope_id)["generation"]
            tx.execute("UPDATE scopes SET state='cancelled' WHERE scope_id=?",
                       (scope_id,))
            tx.execute("DELETE FROM reservations WHERE scope_id=?", (scope_id,))
            self._note(tx, scope_id, generation, "cancelled",
                       "stopping prevents new claims; pending results are fenced"
                       " and artifacts preserved")
        return self.status(scope_id)

    def abandon(self, scope_id):
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            self._require_action(scope, "abandon")
            assignment = self._assignment(tx, scope_id)
            if assignment["state"] == "abandoned":
                raise ValueError("Assignment is already abandoned")
            if assignment["state"] not in ABANDONABLE_STATES:
                raise ValueError(f"Nothing to abandon in state "
                                 f"{assignment['state']}")
            tx.execute("UPDATE assignments SET state='abandoned' WHERE id=?",
                       (assignment["id"],))
            if not assignment["settled"]:
                tx.execute("UPDATE assignments SET charged_tokens=?, usage_known=0,"
                           " settled=1 WHERE id=?",
                           (assignment["reservation_tokens"], assignment["id"]))
                self._note(tx, scope_id, assignment["generation"], "settled",
                           "conservative full reservation charged once")
            attempt = self.orch / "attempts" / f"{scope_id}-{assignment['generation']}"
            attempt.mkdir(parents=True, exist_ok=True)
            marker = attempt / "quarantined.json"
            marker.write_text(json.dumps(
                {"scope": scope_id, "generation": assignment["generation"],
                 "dispatch_key": assignment["dispatch_key"]},
                indent=2, sort_keys=True), encoding="utf-8")
            self._note(tx, scope_id, assignment["generation"], "quarantined",
                       "attempt artifacts preserved for audit",
                       str(marker.relative_to(self.orch)))
            self._note(tx, scope_id, assignment["generation"], "abandoned",
                       "generation fenced; late answers are rejected; a"
                       " replacement is a new authorized scope")
        return self.status(scope_id)

    def _summary(self, conn, scope):
        rows = list(conn.execute("SELECT * FROM assignments WHERE scope_id=?"
                                " ORDER BY generation", (scope["scope_id"],)))
        reserved = sum(r["reservation_tokens"] for r in rows)
        charged = sum(r["charged_tokens"] for r in rows)
        unknown = any(r["charged_tokens"] and not r["usage_known"] for r in rows)
        return rows, {"reserved": reserved, "charged": charged,
                      "cap": scope["cap_tokens"], "unknown": unknown}

    def status(self, scope_id=None):
        with self._read() as conn:
            if scope_id is None:
                return {"ok": True, "scopes": [dict(r) for r in conn.execute(
                    "SELECT scope_id, ticket_id, state FROM scopes"
                    " ORDER BY scope_id")]}
            scope = self._scope(conn, scope_id)
            rows, spend = self._summary(conn, scope)
            assignment = rows[-1] if rows else None
            journal = [dict(r) for r in conn.execute(
                "SELECT generation, transition, reason, artifact, at FROM journal"
                " WHERE scope_id=? ORDER BY id DESC LIMIT 20",
                (scope_id,))][::-1]
            return {"ok": True,
                    "scope": {"id": scope["scope_id"], "state": scope["state"],
                              "ticket": {"id": scope["ticket_id"],
                                         "digest": scope["ticket_digest"],
                                         "path": scope["ticket_path"]},
                              "adapter": scope["adapter"],
                              "target_ref": scope["target_ref"],
                              "actions": json.loads(scope["actions"]),
                              "paths": json.loads(scope["paths"]),
                              "base_revision": scope["base_revision"],
                              "grant": json.loads(scope["grant_json"])},
                    "assignment": (None if assignment is None else {
                        "generation": assignment["generation"],
                        "state": assignment["state"],
                        "dispatch_key": assignment["dispatch_key"],
                        "packet_digest": assignment["packet_digest"],
                        "reservation_tokens": assignment["reservation_tokens"],
                        "charged_tokens": assignment["charged_tokens"],
                        "usage_known": bool(assignment["usage_known"]),
                        "repair_count": assignment["repair_count"],
                        "retry_spent": assignment["retry_spent"],
                        "evidence": assignment["evidence"]}),
                    "spend": spend, "journal": journal}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    p = sub.add_parser("start")
    p.add_argument("--ticket", required=True)
    p.add_argument("--adapter", default="fake", choices=sorted(ADAPTERS))
    p.add_argument("--target-ref", required=True)
    p.add_argument("--action", dest="actions", action="append",
                   choices=DEFAULT_ACTIONS)
    p.add_argument("--cap-tokens", type=int, required=True)
    p.add_argument("--path", dest="paths", action="append", required=True)
    p.add_argument("--scope")
    p.add_argument("--script", default="ok",
                   help="Deterministic fake-adapter behavior for this scope")
    for name in ("step", "pause", "resume", "stop", "status", "abandon"):
        q = sub.add_parser(name)
        q.add_argument("scope")
    sub.add_parser("scopes")
    args = parser.parse_args(argv)
    driver = Driver()
    try:
        if args.op == "start":
            result = driver.start(ticket=args.ticket, adapter=args.adapter,
                                  target_ref=args.target_ref, actions=args.actions,
                                  cap_tokens=args.cap_tokens, paths=args.paths,
                                  scope_id=args.scope, script=args.script)
        elif args.op == "scopes":
            result = driver.status()
        else:
            result = getattr(driver, args.op)(args.scope)
    except ValueError as exc:
        result = {"ok": False, "reason": str(exc)}
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
