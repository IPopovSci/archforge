# Archforge design review handoff

## Language adapter closeout after FIX-010

**Decision at `68df898`: pause the adapter repair cycle.** Archforge demonstrated native component ownership, compilation, requirement-linked cases and approval of interface changes reported by the adapter. The GDScript adapter remains useful with human review. Three known cases below can silently pass its checks. Treat a green result on those forms as requiring a direct check in Godot before accepting the change. [Original feature contract](../../tickets/FEAT-LANGUAGE-ADAPTER-001.json)

All eight round-9 reproductions closed. Headless Godot 4.7.2 on Windows and the landed adapter agreed on the dedented export, inline class ownership, public names with private-looking string defaults, and the changed enum hint and multiline default. Those five edits now route FULL and detached verification requests interface approval. The boundary CLI checks the intended file after one-pass decoding, catches named and inner same-line inheritance, preserves a preload after the original multiline string, and handles raw backslashes. Each real dependency failed undeclared and passed declared. The CP1251 capture retained the Unicode filename and the failure message. [Repair contract](../../tickets/FIX-LANGUAGE-ADAPTER-010.json)

| Open finding | Reproduction and observed effect |
|---|---|
| P1 · An export can lose its property | End a multiline `@warning_ignore(...)` with `) @export` on a line of its own. Move the annotation group from public property A to B. Godot moves the Inspector flag. Archforge returns the same digest, routes STANDARD and accepts the change. Regression from `fd9e02f`. |
| P1 · A real preload can disappear | Inside a triple-double-quoted string, put a backslash before three double quotes, then a `#`, the real closer, and a literal preload on the same line. Godot loads the target. The boundary CLI exits 0 with its module undeclared. The preceding revision rejected that edge. |
| P1 · Whitespace in an exported string can change unnoticed | Inside an `@export_multiline` default, indent a content line by two spaces or replace its newline with a space. Godot returns different string bytes in both cases. The digest stays equal and detached verification accepts both. This also occurred on `fd9e02f`. |
| P2 · A private rename can require approval | Rename `_state` to `_value` inside `Outer.Inner`. The dotted owner prefix prevents private-name recognition. The rename now routes FULL and verification asks for public-interface approval. |
| P2 · A function-body edit can require approval | Change the second line of a function-local triple-quoted string. Its contents enter the public digest, even though the method signature is identical. This and the nested-private case both stayed routine on `fd9e02f`. |

**When resuming during game development**, record the first affected game edit, the exact Godot version and the discrepancy. Compare the Inspector property or default directly for surface changes. For dependencies, compare the loaded script's `resource_path` with the importing module's `depends_on`. For the two false alarms, inspect the diff and scope the approval to the reviewed revision. Before using the adapter as the sole approval or dependency gate, settle which GDScript forms it supports and how it will signal uncertainty. Reuse these cases to evaluate a parser or a conservative fallback inside the adapter.

Independent verification passed all 193 tests, Ruff, Tach and the document catalog. The actual eight-path implementation diff routed FULL. The full local reproductions and verification record are in `.harness/reviews/68df898-round10.md`. The landed contract and its eight passing requirement links are archived under `.harness/closures/FIX-LANGUAGE-ADAPTER-010/`.

> **Status follow-up (2026-11-19, second revision):** items 1, 2, 3, 4 and 5
> below are closed. The six executable failures were fixed in one repair
> commit (`85df177`) and each ticket
> then closed through the ordinary FULL workflow — compiled contract, isolated
> attempt, requirement-linked receipt, all checks green — landing its acceptance
> file: `7e46bfb` (FEAT-WORKFLOW-PROOFS-001), `5f52e3e`
> (FEAT-BEHAVIOR-EVIDENCE-001), `c241bf4` (FEAT-TEST-QUALITY-001). Item 3
> (FEAT-INTENT-REVIEW-001) closed at `2150c54` after five external review
> rounds: reviewed and FULL-routed work cannot compile without the architect's
> challenge, the gate profiles the exact frozen scope so compilation and the
> actual-diff recheck agree, and the fixture's approved example is stored
> reviewer-controlled data bound to its executable case. Item 4
> (FEAT-LANGUAGE-ADAPTER-001) closed with the language-adapter boundary
> documented in docs/usage/godot.md: convention-policy ownership, the
> extension-dispatched surface digest, the shared native case report and the
> convention-composed default checks. Its first closure (`e48c70e`) was
> reopened by the first external review round with six findings — a routing
> crash in projects without a Tach policy, attempt-relative adapter paths,
> incomplete surface fingerprints, partially admitted rejected reports,
> cross-producer link satisfaction and unrelated skips failing contracts —
> and repaired through FIX-LANGUAGE-ADAPTER-001. That first repair (`56ca112`)
> was reopened by the second external review round with five findings —
> inner-class and static members missing from the surface fingerprint, the
> bounded engineer path unable to edit native files it routes, routing and
> the catalog disagreeing on component ownership, shared test configuration
> routing as routine, and the catalog hard-coding the Python acceptance
> suffix — and repaired through FIX-LANGUAGE-ADAPTER-002, the contract's
> final repair attempt. That second repair (`b8f11ee`) was reopened by the
> third external review round with five findings — declarations sorted
> without their owning class and enums omitted from the surface fingerprint,
> mixed projects approving native edits with only the Python checks, the
> GDScript boundary check rejecting the acceptance files the harness itself
> derives, metadata sidecars marking generated-catalog coverage, and
> type-malformed ownership policies still crashing routing — and repaired
> through FIX-LANGUAGE-ADAPTER-003 as a fresh contract, the prior contract
> having exhausted its two permitted repair attempts. Receipts and verify
> evidence are retained under `.harness/closures/`, and the demo replays its
> full course green. The fourth audit pass was internal, without a new
> external report, and repaired through FIX-LANGUAGE-ADAPTER-004. The
> external round-4 review (against `9a909f9`) never entered the pipeline:
> the user received it, it was lost to conversation compaction, and it was
> recovered on 2026-11-19 and persisted verbatim under `.harness/reviews/`
> (`9a909f9-round4.md`). Its six findings were re-confirmed still open by
> the round-5 review (against `c7f9a0c`, persisted as
> `c7f9a0c-round5.md`) and repaired through FIX-LANGUAGE-ADAPTER-005 — the
> five-round language-adapter story now reads: rounds 1–3 repaired through
> FIX-001/002/003, the internal fourth audit pass repaired through FIX-004,
> and the recovered external round-4 findings plus their round-5
> re-confirmation repaired through FIX-005, closing all six round-4
> findings at `f4dee3c`. The round-5 report's three findings in FIX-004's
> own new changes — a Python-only bounded edit passing with pytest exit 5,
> an explicitly requested `godot_cases` check passing without a runner, and
> single-quoted import extraction still producing incorrect boundary
> verdicts — were repaired through FIX-LANGUAGE-ADAPTER-006, a fresh
> contract because the compiler refuses a ticket whose acceptance file
> already exists (FIX-004's `tests/test_fix_language_adapter_004.py` is
> taken), so the FIX-004 repair round is done. The external round-6 review
> (against `a37a5e4`, persisted verbatim under `.harness/reviews/` as
> `a37a5e4-round6.md`) reported seven findings — four P1, three P2 — and
> all seven were repaired through FIX-LANGUAGE-ADAPTER-007: standalone
> annotations bind across comments, blank lines and multiline or
> parenthesized arguments with explicitly exported private-named properties
> kept in the public surface, the piped surface adapter decodes stdin as
> UTF-8, `load()` resolves relative paths from the project root while
> `preload()` and `extends` resolve from the importing script's directory,
> a ticket-declared pytest row never rides the empty-suite exemption, the
> explicit-check marker is per-contract and never inherited from the
> calling environment, comment text is never a reference and
> backslash-Unicode escapes decode in quoted paths, and a type-malformed
> `[components]` row unowns the whole policy for routing. The handoff
> record carries the honest note: the blank-line binding correction
> supersedes part of FIX-005's own annotation design — the landed "a blank
> line breaks the decorator run" rule was itself a defect Godot does not
> have. The external round-7 review (against `6bcb758`, persisted verbatim
> under `.harness/reviews/` as `6bcb758-round7.md`) reported four findings;
> its three code findings are repaired through FIX-LANGUAGE-ADAPTER-008 —
> the inline-decorated declaration consumed as a pending annotation, the
> escaped-dot spelling skipping the dependency check, and the six-digit
> capital-U escape and UTF-16 surrogate pair rejecting an existing
> astral-named script — and the fourth finding (the UTF-16
> closure-evidence copy) was closed at the design layer by the byte-level
> capture-wrapper requirement now carried in `tickets/ORCH-1.json`. Finding
> 1 was a REGRESSION introduced by FIX-007's disclosed-and-accepted
> merged-inline exception — the engineer identified the merged inline
> declaration and accepted it because no landed fixture exercised the
> adjacency, and the reviewer demonstrated the defect with a three-line
> script — so the acceptance-adjacency rule is now standing process: when
> an engineer identifies a supported input that existing fixtures omit,
> run that input before accepting the exception. The external round-8
> review (against `7a22c41`, persisted verbatim under `.harness/reviews/`
> as `7a22c41-round8.md`) reported four P1 findings, all repaired
> through FIX-LANGUAGE-ADAPTER-009: stacked annotation sequences and
> space-separated annotation argument lists classified as declarations
> so moving them between members verified without approval, a member
> written on a multiline annotation's closing line merging into the
> private member that follows so both were dropped from the surface,
> the capital-U escape consuming six to eight hex digits greedily so
> it authorized the wrong file and crashed on out-of-range values, and
> raw or triple-quoted preload/load/extends operands never extracted
> at all. The honest record: findings 1 and 3 monetized FIX-008's own
> disclosed judgment calls — the `^`-anchored pattern limitation
> "classified stacked lines as invalid" and the eight-digit escape
> probe that "checked which filename Archforge found" instead of what
> Godot loads — so the CASE-17 rule is now standing process: a
> judgment call about language-owned behavior is settled against the
> language runtime's verified record, never against the harness's own
> output, and a disclosed "invalid input" classification is a
> prediction about the language that gets probed like one. The external
> round-9 review (against `fd9e02f`, persisted verbatim under
> `.harness/reviews/` as `fd9e02f-round9.md`) reported eight findings —
> six P1, two P2 — all repaired through FIX-LANGUAGE-ADAPTER-010: a
> dedented multiline-annotation closing line popped the owning class and
> detached an export from the private member it decorated, sequential
> escape passes re-decoded a decoded backslash so the boundary check
> authorized the wrong file, same-line extends clauses skipped the
> dependency check, both adapters restarted string state per physical
> line so a multiline string erased interface and import evidence, an
> inline-annotated class opened no scope so members lost their owner,
> private-looking text in a member's string hid a public rename, a raw
> backslash path failed though declared, and a CP1251 console lost the
> Unicode dependency diagnostic mid-report. The honest record: finding 1
> was a VERIFIED regression from FIX-009 whose acceptance control
> mirrored the design's own assumption — the inner-class control aligned
> the closing line's indentation with the annotation's opening, a
> fixture shaped like the assumption that could only ever pass — so the
> CASE-19 rule is now standing process: acceptance controls must VARY
> the dimension a design assumes (indentation, position, delimiter,
> code page), because a control that reproduces the assumption's shape
> is a mirror, not a test. This contract also carried the cycle's first
> landed-acceptance amendment: finding 7's backslash-separator rule
> rewrites two exact message strings pinned by
> `tests/test_fix_language_adapter_009.py` —
> `imports missing script lib/\UFFFFFF.gd` became
> `imports missing script lib/UFFFFFF.gd` (the literal out-of-range
> escape's backslash normalizes to a separator) and
> `imports missing script lib/\u0041b.gd` became
> `imports missing script lib/u0041b.gd` (the raw operand's backslash
> normalizes and the redundant separator collapses) — amended inside
> the contract with exact replacement strings rather than silently
> broken or quietly kept.
> Remaining work: ORCH-1
> and
> one
> nonblocking maintenance risk from the final review: the
> fixture's source check (`_expected_outcome` in `scripts/live_fixture.py`)
> matches the stored expected sequence as text within the case body, so a
> case asserting only the final health value with the full sequence in an
> assertion diagnostic would still pass that check. The shipped template
> asserts the whole sequence (`examples/test_feat_042.py.in`). Tighten the
> check to parse the comparison the next time the fixture is edited.

Start with the normal pytest suite. The review added executable failures at baseline `1fc3d7c`. They belong to the next implementation cycle. On Windows, run the focused file from the repository root with:

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_design_regressions.py
```

| Suggested order | Ticket | First evidence to examine |
|---|---|---|
| 1 | [FULL workflow proofs](../../tickets/FEAT-WORKFLOW-PROOFS-001.json) | The tracked-ticket case passes its acceptance test and fails the documentation gate. Adding the acceptance file changes the generated catalog outside approved scope. The catalog also labels an unexecuted failing file as verified. The explicit Python re-export case exercises the public interface digest. |
| 2 | [Behavioral evidence](../../tickets/FEAT-BEHAVIOR-EVIDENCE-001.json) | A class-based pytest case passes but loses its node ID in the receipt. The live fixture also requests implementation when every linked baseline example passed and an unrelated test failed. |
| 3 | [FULL intent review](../../tickets/FEAT-INTENT-REVIEW-001.json) | The staggered-expiry example rejects a timer-refresh implementation that passes the additive example. Carry this distinction from the architect's review to the engineer and final reviewer. |
| 4 | [Language adapter boundary](../../tickets/FEAT-LANGUAGE-ADAPTER-001.json) | Use one disposable native component and one native acceptance case. Exercise ownership, public surface, checks and requirement links through the shared lifecycle. Select the adapter interface during architecture review. |
| 5 | [Test suite quality](../../tickets/FEAT-TEST-QUALITY-001.json) | Deleting a versioned ticket's acceptance file currently receives the same STANDARD diff profile as adding an ordinary regression. Exercise both cases and use the staggered-expiry example as a first check of test strength. |

The passing new-module case verifies a reviewed addition against a baseline that lacks the module. Keep it green. After the fixes, replay `python scripts/demo.py` from a clean checkout. At the reviewed revision the poison repair passed both linked examples, then failed the stale catalog and Ruff RUF005. The demo stopped before checking the forbidden dependency and out-of-scope change.

Use the ticket requirement IDs for implementation receipts. The shared regression file keeps each new ticket's reserved acceptance path available to the compiler. The six failures span three tickets, and FULL verification runs the entire suite. Plan the landing scope with those failures in view before compiling a repair contract. Each ticket's closure still requires its own evidence. A resumable verdict belongs to the shared workflow, while the persistent OpenCode session remains tracked by ORCH-1.

## How Archforge treats the test suite today

Trail indexes tests, Ruff includes the top-level Python test files, pytest collects the suite, and FULL verification checks requirement-linked results from the candidate. Tests also run real subprocesses and isolated Git repositories. Tach excludes the tests directory. The actual-diff router skips Python tests during its interface check. Within FULL, scope and reviewed file digests already protect existing tests outside ordinary component edits. A standalone test-only change follows a different path.

Treat the suite as maintained software with reviewable obligations. For shared setup or removal of an acceptance case, ask which promises lose evidence. For an important assertion, use one plausible wrong implementation and check that the intended example catches it. The timer-refresh example demonstrates this cheaply. The open design question is how to recognize changes to shared test infrastructure across languages while keeping routine test additions lightweight.
