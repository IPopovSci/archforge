"""Durable scope orchestration for the initial single-ticket slice of the
ORCH-1 design (docs/usage/orchestration-design.md).

One serial dispatcher over a small transactional store shared by every
entry point of a repository. An operator grant starts a named scope for
one approved ticket; ``step`` computes the next action deterministically
and spends no model calls: the bundled fake adapter is the worker seam,
and native adapter conformance is a later reviewed contract.

A dispatch commits in two phases so one assignment launches at most one
worker. The intent phase persists the dispatch identity, packet digest,
reservation and the current launch-protocol marker before anything is
invoked; the launch phase re-reads the scope, the grant terms and the
claim in its own transaction and only then marks the invocation begun.
Recovery of a marked intent-only row may retry the launch; recovery of a
begun row only adopts a recorded answer or refuses, so a slow or
interrupted worker is never invoked twice. An unmarked row written by an
earlier driver proves nothing about whether its invocation began - the
outcome is ambiguous, so the row is adoption-only whether that worker is
still live or has exited, and a missing answer leaves it to be awaited,
adopted later, or abandoned by the operator. A changed ticket voids the
grant wherever the caller stands and blocks durably; a caller whose
checkout is not at the granted baseline is merely ineligible, commits
nothing and leaves the assignment resumable. Every ordinary adoption
re-checks those grant terms transactionally before any effect and once
more after the worker answer's content is validated, so a grant that
drifts while content is checked is a refusal rather than a repaired
worker failure; worker-answer validation itself reads only the answer,
and a recovery found by dispatch-key lookup is journaled only inside the
transaction that actually accepts it. Reservations compare one
repository-relative path identity - dot segments, separator spellings
and, where the filesystem folds case, letter case all collapse. On
Windows a component ending in a dot or space is an ambiguous filesystem
alias refused outright for new grants, while a reservation recorded
before that rule is compared through the legacy filesystem identity its
spelling folds to, so it keeps owning its subtree without blocking
disjoint work. Before every initial dispatch and before every retry
launch commit, the driver also inventories the active reservations of
other scopes in the selected store, the repository-canonical store and
every registered checkout-local store: an overlapping active owner
refuses the launch with no dispatch identity, packet, reservation charge
or execution until the operator settles the conflict, while disjoint
scopes keep dispatching; a conflicting ready assignment may be abandoned
as that settlement, and unrelated ready assignments keep their refusal.
Admissions pause until the operator reconciles any linked
checkout that still holds active scopes in a pre-repair store, and every
linked checkout's own store directory is recognized by location - on its
first open, empty database included, as much as on later opens - and
never admits new scopes at all: it is reconciliation-only.

Every attempt artifact carries an immutable physical identity: a
dispatch writes its packet under the dispatch key, acceptance writes
evidence under the same key, and quarantine writes its marker under
the dispatch key, or beneath attempts/unlaunched/assignment-<id> for
an attempt that carries none - never the operator scope name or
generation, which a case-foldable volume aliases between distinct
scopes, and never the historical flat attempts/<scope>-<generation>
layout, which a fresh unlaunched assignment can alias by database id.
Quarantine markers are write-once: the marker is opened for creation
only, so an occupied prescribed name is never truncated or rewritten -
its bytes stay untouched, and the settlement journals a distinct
quarantined-<uuid> marker in the same directory, the file actually
written. A retry of an
intent written by an older driver first tries the dispatch-key packet
path and falls back to the historical scope-generation packet path,
still verifying the recorded digest. Status stays available and
adds a non-mutating evidence_error diagnostic when an assignment's
recorded evidence reference is missing, unreadable, or binds a packet
digest different from the assignment's record, so evidence collisions
inherited from older drivers are surfaced rather than silently trusted.

Deterministic fault injection for recovery tests: ARCHFORGE_STEP_CRASH
=intent exits right after the dispatch intent commits;
ARCHFORGE_CLAIM_LEASE overrides the recovery-claim lease in seconds;
ARCHFORGE_HOLD_UNTIL and ARCHFORGE_HOLD_RECOVERY_UNTIL name files that
the fake adapter, once invoked, and the driver, before retry admission,
wait to appear. None of these variables affects ordinary runs."""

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
UNCERTAIN_STATES = ("dispatched", "launched", "reconciling")
ABANDONABLE_STATES = (*UNCERTAIN_STATES, "blocked")
DEFAULT_ACTIONS = ("step", "pause", "resume", "stop", "abandon")
REPAIR_CEILING = 2
OUT_ALLOWANCE = 1024
FOLLOWUP_ALLOWANCE = 256
PACKET_CHECKS = ("ticket-digest", "baseline", "applied-paths", "usage")
# Positive protocol identity: every current dispatch stamps the launch
# protocol it was written under, atomically with the dispatch intent, so
# a row from an earlier driver - whose identical state covered both the
# instant before and during execution - is recognized as ambiguous
# instead of being read as proof that invocation never began. Rows
# written before the marker keep 0 and their history is never rewritten.
_LAUNCH_PROTOCOL = 2
# One active-ownership rule, shared by new admission and by
# conflict-only ready abandonment: a reservation has an active owner
# only while its scope runs or pauses and the scope's newest assignment
# has neither completed nor been abandoned. Reservation rows survive
# that termination as audit history - they are never deleted on
# abandonment or admission - but they no longer represent active
# ownership, so retained rows alone cannot fence a later grant.
_ACTIVE_OWNER_SQL = (
    "SELECT r.path, s.scope_id FROM reservations r"
    " JOIN scopes s ON s.scope_id=r.scope_id"
    " JOIN assignments a ON a.id=(SELECT id FROM assignments"
    " WHERE scope_id=s.scope_id ORDER BY generation DESC LIMIT 1)"
    " WHERE s.state IN (?,?) AND a.state NOT IN (?,?)")


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _lease():
    try:
        return max(0.0, float(os.environ.get("ARCHFORGE_CLAIM_LEASE", "2")))
    except ValueError:
        return 2.0


def _norm(path, legacy=False):
    """One repository-relative identity for reservation checks:
    separator spellings and dot segments collapse, and the filesystem
    decides letter case. The repository root normalizes to the empty
    identity, which fences every path. On Windows a component ending in
    a dot or space names the same directory as the spelling without it.
    Strict mode is the spelling every new grant must use: such an alias
    is refused before admission can record anything rather than being
    silently stripped into a different granted spelling. Legacy mode
    exists only to compare a reservation recorded before that rule: it
    strips the trailing dots and spaces each Windows component folds,
    so an older alias reservation keeps its ownership through its real
    filesystem identity without rewriting the stored spelling."""
    parts = [part for part in path.replace("\\", "/").split("/")
             if part not in ("", ".")]
    if ".." in parts:
        raise ValueError(f"Expected repository-relative paths: {path}")
    if os.name == "nt":
        folded = []
        for part in parts:
            if part.endswith(".") or part.endswith(" "):
                if not legacy:
                    raise ValueError(
                        f"Ambiguous Windows path alias: {path}: the component"
                        f" {part!r} ends in a dot or space, which the"
                        " filesystem folds into the same directory; grant the"
                        " portable spelling instead")
                part = part.rstrip(". ")
            folded.append(part)
        parts = folded
    return os.path.normcase("/".join(parts)).replace("\\", "/")


def _overlaps(new, held, legacy=False):
    """Two granted paths overlap when one identity equals the other, one
    claims the subtree rooted at the other, or either is the repository
    root - so a directory or root reservation fences every path beneath
    it, whatever spelling the grant used. The incoming path was already
    validated with the strict identity; a held reservation recorded
    before the Windows alias rule is compared through its legacy
    filesystem identity, so an older docs. reservation still fences docs
    and its subtree while disjoint paths stay admissible. Inherited-owner
    comparisons pass legacy=True so both spellings fold through the
    legacy identity instead of raising: a stored docs. stays comparable
    to docs/file.md before the conflict can be reported or abandoned."""
    new, held = _norm(new, legacy=legacy), _norm(held, legacy=True)
    return (new == held or new == "" or held == ""
            or new.startswith(held + "/") or held.startswith(new + "/"))


def _unreadable_store(store):
    """The fail-closed refusal for an ownership peer store selected into
    the inventory whose database cannot be opened or queried: it names
    the store and holds every launch rather than launching on an
    invisible inventory."""
    return ValueError(
        f"Active ownership store unavailable: {Path(store) / 'store.db'}"
        " cannot be opened or queried; no new launch is admitted until"
        " the operator makes the ownership store readable")


class FakeAdapter:
    """Deterministic worker seam: records each launch keyed by the driver's
    dispatch identity so recovery can look the job up, and never invokes a
    model. Every invocation also writes one execution stamp - a file per
    real launch, independent of the dispatch key - because two launches
    of one key overwrite each other's record. The packet's "script" field
    selects the behavior: "ok" records and returns; "crash" records the
    launch then dies before the driver can observe the outcome; "lose"
    dies without recording, so the launch is unobservable and only
    abandonment can settle it; "check-fail" records an answer whose
    applied paths leave the granted write set."""

    name = "fake"

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "executions").mkdir(parents=True, exist_ok=True)

    def _hold(self):
        gate = os.environ.get("ARCHFORGE_HOLD_UNTIL")
        if not gate:
            return
        deadline = time.time() + 60.0
        while not Path(gate).exists() and time.time() < deadline:
            time.sleep(0.05)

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
        stamp = self.folder / "executions" / f"exec-{uuid.uuid4().hex}.json"
        stamp.write_text(json.dumps(
            {"dispatch_key": dispatch_key, "script": packet.get("script"),
             "usage": {"input": len(_canon(packet)), "output": 128}},
            indent=2, sort_keys=True), encoding="utf-8")
        self._hold()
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
                launch_protocol INTEGER NOT NULL DEFAULT 0,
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
            # Stores written by earlier drivers lack the launch-protocol
            # column: add it in one serialized transaction, so two drivers
            # opening the same old store concurrently migrate exactly once
            # and no reader sees a half-migrated schema. Legacy rows keep
            # their default 0; history is never rewritten.
            conn.execute("BEGIN IMMEDIATE")
            try:
                columns = {row[1] for row in conn.execute(
                    "PRAGMA table_info(assignments)")}
                if "launch_protocol" not in columns:
                    conn.execute("ALTER TABLE assignments ADD COLUMN"
                                 " launch_protocol INTEGER NOT NULL"
                                 " DEFAULT 0")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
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

    def _legacy_stores(self):
        """Checkout-rooted stores left by a pre-repair revision: any linked
        checkout's own .harness/orch that is neither this store nor the
        repository store may still hold scopes with admission
        authority."""
        found = []
        for line in h.git("worktree", "list", "--porcelain").splitlines():
            if not line.startswith("worktree "):
                continue
            candidate = (Path(line[len("worktree "):].strip())
                         / ".harness" / "orch").resolve()
            if candidate in (self.orch, self.repo / ".harness" / "orch"):
                continue
            if (candidate / "store.db").is_file():
                found.append(candidate)
        return found

    def _legacy_ids(self, legacy):
        conn = sqlite3.connect(legacy / "store.db", timeout=15.0)
        try:
            conn.execute("PRAGMA busy_timeout=15000")
            return {row[0] for row in conn.execute(
                "SELECT scope_id FROM scopes")}
        finally:
            conn.close()

    def _legacy_active(self, legacy):
        """Active scopes a legacy store still holds: a scope in an active
        state whose newest assignment has not terminated can still own
        reservations, so it keeps admission authority until the operator
        reconciles it."""
        conn = sqlite3.connect(legacy / "store.db", timeout=15.0)
        try:
            conn.execute("PRAGMA busy_timeout=15000")
            rows = conn.execute(
                "SELECT s.scope_id FROM scopes s JOIN assignments a"
                " ON a.id=(SELECT id FROM assignments WHERE"
                " scope_id=s.scope_id ORDER BY generation DESC LIMIT 1)"
                " WHERE s.state IN (?,?) AND a.state NOT IN (?,?)",
                (*ACTIVE_STATES, "completed", "abandoned")).fetchall()
            return sorted(row[0] for row in rows)
        finally:
            conn.close()

    def _legacy_override_store(self):
        """Recognize a linked-checkout override store by location alone:
        the selected store is not the repository-canonical store and
        equals some registered checkout's own .harness/orch, whether that
        database predates this driver or this constructor has just created
        it empty. Such a store keeps every reconciliation operation but
        never admits a new scope, so a path already reserved in the
        canonical store cannot be granted a second time through a
        checkout-local override - not even a disjoint one."""
        if self.orch == self.repo / ".harness" / "orch":
            return None
        for line in h.git("worktree", "list", "--porcelain").splitlines():
            if not line.startswith("worktree "):
                continue
            checkout = Path(line[len("worktree "):].strip())
            if self.orch == (checkout / ".harness" / "orch").resolve():
                return self.orch
        return None

    def _legacy_hint(self, scope_id):
        """Best-effort pointer to a stranded pre-repair scope; any scan
        failure degrades to the plain unknown-scope refusal."""
        try:
            for legacy in self._legacy_stores():
                if scope_id in self._legacy_ids(legacy):
                    return (f"Unknown scope: {scope_id} (it lives in the"
                            f" legacy checkout store {legacy}; set"
                            f" ARCHFORGE_ORCH_DIR={legacy} to operate it)")
        except Exception:
            return None
        return None

    def _active_reservations(self, store):
        """Another store's active reservations as (scope_id, path) rows:
        a scope in an active lifecycle state whose newest assignment has
        not terminated still owns its reservations, ready, blocked and
        uncertain assignments included. The scan is SQLite read-only
        SELECTs only - it never migrates, writes or creates a peer
        store. A registered peer selected into the ownership inventory
        fails closed: a database that cannot be opened or queried
        raises the operator-facing refusal naming the store path
        instead of returning an empty owner list, because launching
        while an ownership store is unreadable could grant a path an
        invisible active owner already holds; an empty database simply
        holds no owners."""
        path = Path(store) / "store.db"
        try:
            conn = sqlite3.connect(path.as_uri() + "?mode=ro",
                                   uri=True, timeout=15.0)
        except sqlite3.Error:
            raise ValueError(_unreadable_store(store)) from None
        try:
            conn.execute("PRAGMA busy_timeout=15000")
            rows = conn.execute(_ACTIVE_OWNER_SQL,
                                (*ACTIVE_STATES, "completed",
                                 "abandoned")).fetchall()
            return sorted((row[1], row[0]) for row in rows)
        except sqlite3.Error:
            raise ValueError(_unreadable_store(store)) from None
        finally:
            conn.close()

    def _ownership_inventory(self, tx, exclude_scope):
        """Active reservations as (store, scope_id, path) rows across
        every store this driver must not launch into blindly: the
        selected store without the scope being checked, the
        repository-canonical store when a different override is selected
        and it has a database, and every registered checkout-local store
        the legacy-store scan returns, without duplicates. Unrelated
        temporary override stores are never scanned."""
        rows = tx.execute(_ACTIVE_OWNER_SQL + " AND s.scope_id<>?",
                          (*ACTIVE_STATES, "completed", "abandoned",
                           exclude_scope)).fetchall()
        inventory = [(self.orch, row["scope_id"], row["path"])
                     for row in rows]
        peers = []
        canonical = self.repo / ".harness" / "orch"
        if canonical != self.orch and (canonical / "store.db").is_file():
            peers.append(canonical)
        for store in self._legacy_stores():
            if store != self.orch and store not in peers:
                peers.append(store)
        for store in sorted(peers):
            inventory.extend((store, scope_id, path)
                             for scope_id, path
                             in self._active_reservations(store))
        return sorted(inventory,
                      key=lambda row: (str(row[0]), row[1], row[2]))

    def _ownership_conflict(self, tx, scope):
        """Deterministic refusal when another active owner holds a
        reservation overlapping a path this scope still holds, in this
        store or in the repository-canonical and registered
        checkout-local stores. The compared paths are the checked
        scope's actual reservation rows, ordered deterministically, not
        the granted spelling list: a running or paused scope owns its
        still-held reservations, while a scope outside the active
        lifecycle - a stopped one whose stop released its reservations,
        or a closed one - acquires no conflict-only abandonment
        authority from a later owner of its former path. Legacy
        normalization applies to both spellings so a stored docs. stays
        comparable instead of raising before the conflict can be
        reported or abandoned. No new launch is admitted while the
        conflict stands; abandoning one owner resolves it, because the
        newest-assignment rule removes that owner's reservations from
        the inventory even though the rows remain."""
        if scope["state"] not in ACTIVE_STATES:
            return None
        held_here = [row["path"] for row in tx.execute(
            "SELECT path FROM reservations WHERE scope_id=?"
            " ORDER BY path", (scope["scope_id"],)).fetchall()]
        for store, owner, held in self._ownership_inventory(
                tx, scope["scope_id"]):
            for path in held_here:
                if _overlaps(path, held, legacy=True):
                    return (f"Active ownership conflict: scope "
                            f"{scope['scope_id']} granted {path} overlaps"
                            f" active owner {owner}'s reservation {held}"
                            f" in store {store}; no new launch is admitted"
                            " until the conflict is resolved")
        return None

    def _scope(self, conn, scope_id):
        row = conn.execute("SELECT * FROM scopes WHERE scope_id=?",
                           (scope_id,)).fetchone()
        if row is None:
            raise ValueError(self._legacy_hint(scope_id)
                             or f"Unknown scope: {scope_id}")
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

    def _term_gate(self, conn, scope, assignment):
        """Grant terms re-checked before any effect. A changed ticket
        voids the grant itself, wherever the caller stands, so the
        assignment blocks durably and abandonment settles it. A caller
        whose checkout is not at the granted baseline is only ineligible:
        the refusal commits nothing and the assignment stays resumable
        from a checkout that does sit at the baseline."""
        drift = None
        try:
            if h.ticket_digest(self._ticket(scope)) != scope["ticket_digest"]:
                drift = "Ticket digest changed; scope blocked"
        except ValueError as exc:
            drift = str(exc)
        if drift is not None:
            conn.execute("UPDATE assignments SET state='blocked'"
                         " WHERE id=?", (assignment["id"],))
            self._note(conn, scope["scope_id"], assignment["generation"],
                       "unresolved", drift)
            return drift
        if h.git("rev-parse", "HEAD") != scope["base_revision"]:
            return ("Caller is not at the granted baseline"
                    f" {scope['base_revision'][:12]}: step this scope"
                    " from a checkout at the granted baseline or amend"
                    " through a new grant")
        return None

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
            # Every incoming spelling is validated with the strict identity
            # before a scope or reservation can be inserted - including the
            # first path in an empty store, where no held reservation would
            # otherwise reach the comparison that checks it.
            _norm(path)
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
        recognized = self._legacy_override_store()
        if recognized is not None:
            raise ValueError(
                f"Legacy checkout store {recognized} cannot admit new"
                " scopes: start new scopes through the canonical repository"
                " store by removing the ARCHFORGE_ORCH_DIR override")
        with self._write() as tx:
            if tx.execute("SELECT 1 FROM scopes WHERE scope_id=?",
                           (scope_id,)).fetchone():
                raise ValueError(f"Scope id already exists: {scope_id}")
            # A pre-repair checkout store still holds real grants: refuse
            # admissions that could overlap them until the operator
            # reconciles the legacy state explicitly.
            stranded = [(store, self._legacy_active(store))
                        for store in self._legacy_stores()]
            stranded = [(store, ids) for store, ids in stranded if ids]
            if stranded:
                raise ValueError(
                    "Legacy orchestration store still holds active scopes:"
                    + "".join(f" {ids} at {store}"
                              for store, ids in stranded)
                    + ". Reconcile before granting new work: complete or"
                    " abandon those scopes with ARCHFORGE_ORCH_DIR set to"
                    " the legacy folder, then remove it; admissions that"
                    " could overlap unresolved legacy work are refused.")
            # Active ownership shares the newest-assignment rule: a
            # reservation whose scope runs or pauses and whose newest
            # assignment has not terminated still fences new grants,
            # while retained rows of terminated assignments remain only
            # audit history and never fence again.
            held = list(tx.execute(_ACTIVE_OWNER_SQL + " AND r.scope_id<>?",
                                   (*ACTIVE_STATES, "completed", "abandoned",
                                    scope_id)))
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

    def _attempt_dir(self, dispatch_key, assignment_id):
        """One immutable physical identity per attempt's artifacts: the
        dispatch key when the assignment carries one, else the immutable
        assignment id inside the nested ``unlaunched`` namespace - never
        the operator scope name or generation, which a case-foldable
        volume aliases between distinct scopes. The nested namespace is
        what makes the keyless identity collision-free against history:
        a flat ``assignment-<id>`` name can equal a historical
        ``<scope>-<generation>`` path such as scope ``assignment``,
        generation 1, while no historical flat marker can alias the
        nested attempts/unlaunched path. Historical artifacts are never
        migrated, copied, rewritten or used as templates."""
        if dispatch_key:
            return self.orch / "attempts" / dispatch_key
        return (self.orch / "attempts" / "unlaunched"
                / f"assignment-{assignment_id}")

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
                     " reservation_tokens=?, packet_digest=?, launch_protocol=?"
                     " WHERE id=?",
                     (key, reservation, _digest(canonical), _LAUNCH_PROTOCOL,
                      assignment["id"]))
        # The packet is written under the dispatch key, not the operator
        # scope name or generation: case-distinct scopes can alias the
        # same directory on a case-foldable volume, and the recorded
        # journal reference must stay attributable to this exact attempt.
        attempt = self._attempt_dir(key, assignment["id"])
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
        """Worker-answer content validation only: the applied paths must
        stay inside the granted write set and the reported usage must fit
        the reservation. This deliberately never reads the ticket or the
        caller's HEAD again - the grant terms are observed solely by
        _term_gate, so grant drift while content is checked can never be
        misread as a defect in the worker's answer."""
        failures = []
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

    def _accept(self, scope_id, dispatch_key, answer, claim="",
                recovered=False):
        """Bind one worker answer to its exact dispatch identity. Refusals
        that must persist a state change record it inside the transaction
        and surface after it commits, so a refusal never rolls back the
        durable evidence of why it refused. Cancelled and abandoned
        fencing is late-answer audit, not ordinary adoption, and keeps
        its own behavior; every ordinary adoption effect re-validates the
        grant terms in the same transaction before the answer's content
        is checked and once more after it - Git can advance while those
        content checks run, so the final observation closes that interval
        before either branch can act. ``recovered`` marks the
        lookup-acceptance call alone: only such an answer, accepted after
        ownership, both grant gates and the content checks, journals
        recovery here; direct and retry invocations leave it false."""
        failure = None
        failures = []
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
                # Grant terms before any ordinary adoption effect: an
                # ineligible caller commits nothing here, so the recorded
                # answer, generation, reservation and spend stay exactly
                # as they were and a checkout at the granted baseline can
                # still adopt that answer once. Ticket drift retains its
                # durable block; baseline drift refuses non-destructively
                # instead of falling into the repair-generation path.
                failure = self._term_gate(tx, scope, row)
                if failure is None:
                    failures = self._check(scope, row, answer)
                    # The content check never reads the ticket or HEAD, so
                    # Git could have advanced while it ran: this final
                    # grant observation closes that interval before either
                    # the repair or the success branch can produce any
                    # effect.
                    failure = self._term_gate(tx, scope, row)
                    if failure is None and failures:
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
                    elif failure is None:
                        usage = answer.get("usage")
                        known = isinstance(usage, dict) and isinstance(
                            usage.get("input"), int) and isinstance(
                            usage.get("output"), int)
                        charged = (usage["input"] + usage["output"] if known
                                   else row["reservation_tokens"])
                        attempt = self._attempt_dir(row["dispatch_key"],
                                                    row["id"])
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
                        if recovered:
                            self._note(tx, scope_id, generation, "recovered",
                                       "lookup by the recorded dispatch key"
                                       " adopted the same job with one"
                                       " reservation")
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
        """Claim the recovery of a marked intent-committed assignment once
        per lease: a concurrent claimant stands down without launching
        anything. A begun launch is never claimed - its answer is adopted
        or its launch is awaited - and an unmarked legacy row is never
        claimed at all (see step)."""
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

    def _commit_launch(self, scope_id, row_id, claim, retry):
        """The launch commit: one transaction that re-reads the scope, the
        assignment and the grant terms and only then marks the invocation
        begun. A stop, an abandonment, a ticket amendment, a lost claim,
        an ineligible caller in the admission window or an unmarked
        legacy row can never coexist with an adapter invocation."""
        failure = None
        packet = None
        with self._write() as tx:
            scope = self._scope(tx, scope_id)
            row = tx.execute("SELECT * FROM assignments WHERE id=?",
                             (row_id,)).fetchone()
            expected = "reconciling" if retry else "dispatched"
            if scope["state"] != "running":
                failure = (f"{scope['state'].capitalize()} scope admits no"
                           " new launches")
            elif row is None or row["state"] != expected:
                failure = "Assignment changed before launch; no new launch"
            elif retry and row["claimant"] != claim:
                failure = "Recovery claim was lost before retry"
            elif row["launch_protocol"] != _LAUNCH_PROTOCOL:
                # Defensive: only a marked intent may reach the launch
                # commit, so an unmarked row here means history was
                # rewritten or misread; fail closed without invoking.
                failure = ("Assignment lacks the current launch-protocol"
                           " marker; no new launch")
            else:
                failure = self._term_gate(tx, scope, row)
            if failure is None:
                # The inherited-ownership gate guards the launch commit
                # too: a conflict inherited or created before this
                # transaction creates no retry, execution or charge.
                failure = self._ownership_conflict(tx, scope)
            if failure is None and retry:
                # A current intent writes its packet under the dispatch
                # key; a row written by an earlier driver keeps its
                # historical scope-generation packet path. The recorded
                # digest is verified either way, and this fallback is for
                # reads only.
                packet_path = (self._attempt_dir(row["dispatch_key"],
                                                 row["id"]) / "packet.json")
                if not packet_path.is_file():
                    packet_path = (self.orch / "attempts"
                                   / f"{scope_id}-{row['generation']}"
                                   / "packet.json")
                try:
                    packet = json.loads(packet_path.read_text(
                        encoding="utf-8"))
                    if _digest(_canon(packet)) != row["packet_digest"]:
                        raise OSError("packet digest mismatch")
                except OSError:
                    tx.execute("UPDATE assignments SET state='blocked'"
                               " WHERE id=?", (row_id,))
                    self._note(tx, scope_id, row["generation"], "unresolved",
                               "original packet unavailable or altered;"
                               " operator abandonment required")
                    failure = ("Original packet unavailable or altered;"
                               " operator abandonment required")
                else:
                    if row["retry_spent"]:
                        tx.execute("UPDATE assignments SET state='blocked'"
                                   " WHERE id=?", (row_id,))
                        self._note(tx, scope_id, row["generation"],
                                   "unresolved",
                                   "unresolvable launch; repeated resume"
                                   " cannot launch again; operator"
                                   " abandonment required")
                        failure = ("Unresolvable launch: repeated resume"
                                   " cannot launch again; abandon the"
                                   " assignment or wait for the operator")
            if failure is None:
                if retry:
                    tx.execute("UPDATE assignments SET retry_spent=1,"
                               " state='launched' WHERE id=?", (row_id,))
                    self._note(tx, scope_id, row["generation"], "retry",
                               "bounded retry admitted; launch begun under"
                               " the recorded dispatch identity")
                else:
                    tx.execute("UPDATE assignments SET state='launched'"
                               " WHERE id=?", (row_id,))
                    self._note(tx, scope_id, row["generation"], "launch",
                               "adapter invocation begun under the recorded"
                               " dispatch identity")
        if failure is not None:
            raise ValueError(failure)
        return packet

    def step(self, scope_id):
        claim = uuid.uuid4().hex
        blocked = None
        key = None
        packet = None
        launched = False
        legacy = False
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
            elif assignment["state"] == "ready":
                blocked = self._term_gate(tx, scope, assignment)
                if blocked is None:
                    # An inherited overlapping reservation must not buy a
                    # new launch: the ownership refusal commits nothing,
                    # so no dispatch key, packet, reservation or charge
                    # appears and no worker is invoked.
                    blocked = self._ownership_conflict(tx, scope)
                if blocked is None:
                    packet, key = self._dispatch(tx, scope, assignment,
                                                 self._ticket(scope))
            elif assignment["state"] in ("dispatched", "reconciling"):
                if assignment["launch_protocol"] != _LAUNCH_PROTOCOL:
                    # An unmarked row was written by an earlier driver,
                    # whose identical state covered both the instant
                    # before and during execution: the outcome is
                    # ambiguous. Apply the grant terms, then adopt the
                    # recorded answer if one exists, but never claim,
                    # retry or invoke. A missing answer refuses without
                    # changing assignment state, generation, spend or
                    # journal, so a live old worker can still complete and
                    # an exited unobservable worker stays abandonable.
                    blocked = self._term_gate(tx, scope, assignment)
                    if blocked is None:
                        key = assignment["dispatch_key"]
                        legacy = True
                else:
                    # A marked intent proves the invocation never began:
                    # an ineligible caller leaves no claim behind,
                    # recovery is claimed once per lease, and the launch
                    # commit may still retry once.
                    blocked = self._term_gate(tx, scope, assignment)
                    if blocked is None:
                        key = self._claim(tx, scope, assignment, claim)
            elif assignment["state"] == "launched":
                # The invoke already began under this key, whichever
                # driver version wrote it: never launch again. Eligibility
                # gates the caller before even the recovery journal note;
                # adoption re-validates the answer transactionally in
                # _accept; a missing answer only refuses.
                blocked = self._term_gate(tx, scope, assignment)
                if blocked is None:
                    key = assignment["dispatch_key"]
                    launched = True
            else:
                self._fenced_answer(tx, scope, assignment)
                blocked = (f"Assignment is {assignment['state']}; no new"
                           " launch")
        if blocked is not None:
            raise ValueError(blocked)
        if packet is not None and \
                os.environ.get("ARCHFORGE_STEP_CRASH") == "intent":
            os._exit(70)
        adapter = ADAPTERS[scope["adapter"]](self.orch / f"adapter-{scope['adapter']}")
        if packet is not None:
            self._commit_launch(scope_id, assignment["id"], claim="",
                                retry=False)
            return self._accept(scope_id, key, adapter.invoke(key, packet))
        record = adapter.lookup(key)
        if record is not None:
            # Recovery is journaled only inside the transaction that
            # accepts this answer: a refused or out-raced adopter adds
            # no recovered event at all.
            return self._accept(scope_id, key, record,
                                assignment["claimant"] if legacy else claim,
                                recovered=True)
        if legacy:
            raise ValueError(
                "Ambiguous legacy dispatch: an earlier driver wrote this"
                " state both before and during execution, so invocation"
                " may have begun. Await the worker's answer and step again"
                " to adopt it, or abandon the assignment to settle its"
                " reservation")
        if launched:
            raise ValueError("Launch in flight: the adapter was already"
                             " invoked under this dispatch identity and its"
                             " answer is awaited; step again once it"
                             " records, or abandon the assignment to"
                             " settle it")
        gate = os.environ.get("ARCHFORGE_HOLD_RECOVERY_UNTIL")
        if gate:
            deadline = time.time() + 60.0
            while not Path(gate).exists() and time.time() < deadline:
                time.sleep(0.05)
        packet = self._commit_launch(scope_id, assignment["id"], claim,
                                     retry=True)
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
            conflict = None
            if assignment["state"] == "ready":
                # A ready assignment is abandonable only as the
                # operator's settlement of an active ownership
                # conflict: the shared newest-assignment rule must find
                # another active owner overlapping a path this scope
                # still holds. A stopped ready scope has no active
                # lifecycle and no held reservation, so a later owner
                # of its former path cannot make it abandonable.
                # Unrelated ready scopes keep their refusal, and the
                # normally zero reservation is charged as-is, never
                # invented.
                conflict = self._ownership_conflict(tx, scope)
            if assignment["state"] not in ABANDONABLE_STATES \
                    and conflict is None:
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
            # Every newly written quarantine marker is keyed by the
            # dispatch key, or nested beneath attempts/unlaunched by the
            # assignment id for an attempt that never got one; the
            # historical scope-generation layout is readable history,
            # never a template for new writes. The write is
            # create-only: the prescribed name is used just when it is
            # free, an occupied name keeps its exact bytes untouched,
            # and the settlement journals a distinct
            # quarantined-<uuid> marker actually created beside it.
            # Existence is never checked and nothing is ever truncated
            # or rewritten - the exclusive open itself enforces
            # write-once under concurrency, and the reference is
            # journaled only after creation succeeded.
            attempt = self._attempt_dir(assignment["dispatch_key"],
                                        assignment["id"])
            attempt.mkdir(parents=True, exist_ok=True)
            marker = attempt / "quarantined.json"
            while True:
                try:
                    with marker.open("x", encoding="utf-8") as stream:
                        stream.write(json.dumps(
                            {"scope": scope_id,
                             "generation": assignment["generation"],
                             "dispatch_key": assignment["dispatch_key"]},
                            indent=2, sort_keys=True))
                    break
                except FileExistsError:
                    marker = attempt / f"quarantined-{uuid.uuid4().hex}.json"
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

    def _evidence_error(self, assignment):
        """Read-only diagnostic for the assignment's recorded evidence:
        None when there is no reference, or when the referenced object
        binds the recorded packet digest; otherwise a concise reason.
        Never rewrites evidence, the packet digest, the assignment state
        or the journal - a historical evidence file another driver's
        layout overwrote is surfaced as a diagnostic, not silently
        trusted."""
        reference = assignment["evidence"]
        if not reference:
            return None
        path = self.orch / reference
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return (f"Evidence {reference} is unavailable or unreadable"
                    f" ({exc.__class__.__name__})")
        if not isinstance(content, dict):
            return (f"Evidence {reference} is unavailable or unreadable"
                    " (not a JSON object)")
        bound = content.get("packet_digest")
        if bound == assignment["packet_digest"]:
            return None
        shown = bound if isinstance(bound, str) and bound else "(absent)"
        return (f"Evidence digest mismatch: {reference} binds {shown},"
                f" assignment records {assignment['packet_digest']}")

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
                        "evidence": assignment["evidence"],
                        "evidence_error":
                            self._evidence_error(assignment)}),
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
