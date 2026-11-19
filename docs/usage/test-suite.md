# Maintaining the test suite

The test suite is maintained software with reviewable obligations, not a pile of scripts. This page records the policy that keeps it that way: what the suite owes, how the harness already covers suite changes through its ordinary workflow, and how to judge whether a check is strong enough to keep.

## What the suite owes

Every critical promise in this repository is a versioned ticket requirement with a linked acceptance file at `tests/test_<ticket id>.py`. The suite's obligations are therefore enumerable from the tree:

- A tracked ticket's acceptance file is its evidence. Removing one deletes the evidence for a reviewed obligation.
- Cross-stage regressions live in the shared file `tests/test_design_regressions.py`, which uses a synthetic ticket (`AUDIT-1`) so every real ticket's reserved acceptance path stays available to the compiler.
- Shared scaffolding (fixtures, commit helpers, collection hooks) lives in `tests/conftest.py`.

## How the harness already covers suite changes

No new machinery is needed for the suite to go through the same checks code does; the existing capabilities apply directly:

| Capability | What it covers for test changes |
|---|---|
| `harness.profile` (routing) | Routine new test files route to STANDARD. `tests/conftest.py` and `pytest.ini` route to FULL, because collection-wide setup changes how every test runs. Removing a tracked ticket's acceptance file routes to FULL through `harness.recheck`, so the lost obligation gets reviewed. |
| Trail indexing | Test files are indexed like source; evidence retrieval sees them. |
| Tach | Excludes `tests/`, so test-only changes never fake a boundary edit. |
| Ruff | Lints `tests/*.py` under the pinned policy row (LINT-PY-1), including `conftest.py`. |
| pytest + verifier | FULL verification runs the entire suite in the candidate and checks requirement-linked results, so a landed acceptance file is executed, not assumed. |
| Receipt links | A green suite exit alone proves nothing: linked nodes that disappeared, were renamed or skipped remain visible verification failures, and `harness.demonstrates_defect` refuses to call a baseline exit a defect when it comes only from an unrelated test, a collection failure or a skipped example. |

The open design question for other languages is the same principle: files that change how many tests are collected or executed route to FULL; files that merely add a case stay lightweight.

## Judging test strength

For an important assertion, check that a plausible wrong implementation fails it:

1. Write the intended example (known good case passes).
2. Write the plausible wrong implementation.
3. Run the same example against both in an isolated fixture and record which requirement and assertion distinguish them.

The staggered poison example in `tests/test_design_regressions.py` demonstrates this cheaply: an implementation that refreshes every active stack passes the additive example and fails the staggered-expiry example, so the linked requirement `REQ-042-B` is the one that carries the distinction. A defect that survives its example is a visible coverage gap, not a passing grade.

## When you touch the suite

- Adding an ordinary regression test: STANDARD path; keep it linked to the promise it guards.
- Removing or renaming an acceptance case: FULL. Ask which promises lose evidence and update the ticket or its links deliberately.
- Editing `tests/conftest.py`, `pytest.ini` or evidence parsing (`harness.py`): FULL. Review the blast radius — every test's collection and every receipt's interpretation can change.
- Shared setup that makes a required case disappear silently: the verifier still names the missing obligation (`<REQ> lacks passing linked acceptance tests`) even when the suite process exits zero, as the disappeared-case regression demonstrates.
