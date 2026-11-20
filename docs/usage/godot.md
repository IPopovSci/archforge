# Godot and GDScript support

The reviewed baseline is FIX-010 at `68df898`. Before relying on a green
GDScript check, consult the known cases involving annotation stacks,
multiline strings and dependency extraction. [Round-10 closeout and guidance](design-review-handoff.md#language-adapter-closeout-after-fix-010)

The harness verification stack (Trail graph, Tach boundaries, pytest) is
Python-native. This page records what exists today for Godot projects, what
was validated against the real one-shot experiment
(`E:\projects\3d_diablo\experiment\2026-11-18_godot-one-shot`, 14 `src/*.gd`
files plus a headless selftest), and which follow-up tickets complete the
story.

## Trail indexes GDScript through a local patch

Trail 0.30.5 ships tree-sitter WASM grammars for a long tail of languages,
and its own source documents the recipe: *one registry row plus one
`queries/<name>.scm` tags file*. The `gdscript` grammar is already bundled in
`tree-sitter-wasm`, but the registry row is not (upstream issue #299).

The row and the tags query live in this repository and are restored by
`scripts/patch_trail.mjs`, wired as the npm `postinstall` hook so a fresh
`npm ci` re-applies them. The applier is idempotent and fails loudly if a
future trail-code upgrade moves the anchored source line, so an upgrade can
never silently drop GDScript indexing. Manual reapplication:

```powershell
.\.venv\Scripts\node.exe scripts\patch_trail.mjs .
```

Validated on the real experiment (a copy under `E:\Temp\opencode`):

```text
parsing 16/16: ... (all .gd files)
wiring: 441 nodes (406 function, 18 class, 16 file, 1 method), 1022 edges [gdscript]
```

The 18 class nodes are the 14 global `class_name` classes plus 4 inner
classes; the tags query captures `class_name`, `func`, inner `class` and
`_init` definitions and bare-name call references. A file upstream
(trailhq/Trail-Code #299) with the row plus `patches/trail/gdscript.scm`
would retire the local patch; file it when the Godot comparison campaign
starts.

## Validation against mature projects

One-shot model code is homogeneous and low-cruft, so the patch was also
validated against two experienced-hand repositories (shallow clones under
`E:\Temp\opencode\gdscript-validation`):

- **Orama-Interactive/Pixelorama** (~6k stars, production pixel-art app,
  Godot 4): 249 `.gd` files, ~2.2 MB. Strict build parsed 253/253 files
  (the repo also contains bash/python), yielding 3812 nodes with 3449
  GDScript definitions (3229 function, 168 class, 52 method) — **zero files
  without symbols**. Retrieval works on real code: `trail ask "undo history
  snapshot"` returns the undo dialog, `clear_history` and `general_undo`.
- **godotengine/godot-demo-projects** (official, mixed Godot 3/4 idioms):
  461 `.gd` files. Strict build parsed 497/497 files, 2099 GDScript
  definitions; the only 3 files without symbols are symbol-less by nature
  (const/export-only or a bare `extends Node`) — not parse failures. Typed
  dictionaries, `@export` property setters, `&"StringName"` literals and
  `extends "res://..."` script paths all parse cleanly.

Mature code exercises both coupling styles the boundary checker extracts:
Pixelorama declares 98 global `class_name` classes with 17
preload/extends-script import edges across 12 files; the demo projects carry
56 `class_name` declarations with 26 import edges across 22 files.

## Boundary enforcement for GDScript

`scripts/godot_boundaries.py` enforces module dependencies like Tach, with a
tach-shaped policy file (`godot.toml`, `[[modules]]` with `path` and
`depends_on`). Module paths are files or directory prefixes; a file belongs to
the longest matching prefix and a file matching nothing is unmanaged. Files
under `tests/` are exempt from the boundary rows: the harness itself derives
acceptance case files there, so they are evidence rather than project source —
matching the hygiene rows, which already skip the directory. Exempt from
ownership is not exemption from being a resolvable target: a production
reference to a class a test declares is a real coupling and fails exactly
like the `res://` preload form of the same class, and the duplicate
`class_name` check is project-wide over every scanned file, as Godot itself
rejects duplicates project-wide.

Cross-file coupling in GDScript happens through global `class_name`
references (the one-shot code contains no `preload` at all), plus
`preload`/`load`/`extends` of `res://` scripts. All three are extracted in
every quoted form GDScript allows — ordinary, raw-prefixed and
triple-quoted, in both quote styles — and the inheritance clause is
matched wherever Godot permits it: on its own line, or same-line after
a named or inner class head, never only at a physical line start. The
quoted paths survive
backslash escapes (a raw literal keeps every backslash literal, so its
escapes never decode): a GDScript
string like `'captain\'s_log.gd'` names a real file, so the dependency
stays visible, and backslash-Unicode escapes decode in quoted paths to the
file Godot actually loads: alongside the `\uXXXX` BMP form, the decoder
accepts Godot's capital-U escape, which consumes exactly six hex digits —
the character after six hex digits is literal text, so `\U000041b.gd`
names `Ab.gd`, and a six-digit value beyond the Unicode range stays
literal because no real file can carry it — and UTF-16
surrogate pairs, which Godot accepts for astral characters. Decoding is
a single left-to-right pass over the source escapes: an escape produces
a literal character — a decoded backslash is path text, never a new
escape — so a spelling like `\u005cU000041.gd` names `U000041.gd`, not
`A.gd`. After the literal's own rules, Godot's resource paths are
forward-slash paths on every platform: a raw or a decoded backslash is
a separator and redundant separators collapse, so a backslash spelling
names the same file as its forward-slash spelling and a declared
dependency on it passes exactly like the control. Script-path
operands are classified AFTER decoding — Godot accepts escaped spellings
of every character, including the dot, so an escaped spelling carries
exactly the plain spelling's boundary verdict — while a non-script
resource (a scene or image) produces no boundary evidence; the `.gd`
suffix is checked case-sensitively on the decoded path (Godot style is
lowercase). Extraction runs on
comment-free source: an import mentioned only in a comment is speech about
a dependency rather than the dependency itself, and comment text never
counts as a class reference either — whole-line or trailing. The
string state carries across physical lines. A real preload after an ordinary
multiline string closer survives a `#` in the string. An escaped triple
delimiter can still make that hash hide the preload. A
preload spelled inside a multiline string's content can surface as a
false edge, fail-visible, exactly like the identifier
over-approximation below. Relative
paths resolve by operation: `load()` resolves them from the project root
(an implicit `res://`) exactly like Godot's runtime loader, while
`preload()` and `extends` resolve them from the importing script's
directory. The CLI's report is evidence: it writes UTF-8 with
replacement, so a legacy console encoding can mojibake a diagnostic's
display but can never crash the report mid-line and lose an
Unicode-named dependency. Identifier
references over-approximate by design — any mention of another
module's `class_name` outside comments counts as a dependency, so the gate
cannot miss a real reference at the cost of occasional false edges from string
literals. Unicode identifiers are first-class in the boundary lookup too:
`class_name` matching and reference extraction accept any Godot-legal
identifier.

```powershell
.\.venv\Scripts\python scripts\godot_boundaries.py <project-root> --policy godot.toml
```

Validated against the experiment copy: the natural policy (modules `src`,
`tests` with `tests -> src`) passes; a strict file-level policy produces the
real dependency map as violations — `GData` and `GDUtil` are shared leaves
referenced by nearly every file, and the checker lists all 24 undeclared
edges with exit code 1.

`fixture/godot/` mirrors the Python poison fixture: `ui_bad.gd` uses `GStats`
and preloads `stats.gd` without a declared dependency, and
`godot_boundaries.py fixture/godot` fails until the policy row is added.

## Autoload and path hygiene

Two gate-style rules ride along in the same check:

- **Autoload allowlist** — every `[autoload]` registration in `project.godot`
  must appear in the policy (`[autoloads] allowed = [...]` in `godot.toml`).
  The rule is fail-closed: with no policy table, any registration is a
  violation, so adding a global requires a reviewed policy edit — the same
  posture Tach takes toward new module dependencies. The one-shot experiment
  registered no autoloads at all; its globals flowed through the
  `class_name` registry, which the dependency edges above already police.
- **Absolute paths** — a `C:/...`-style filesystem path in a `.gd` string
  literal outside `tests/` is rejected; `res://` and `user://` pass. This
  catches a real one-shot offense: the experiment's `main.gd` hardcodes
  `"E:/Temp/opencode/shot_*.png"` while `save.gd` correctly uses
  `user://saves`.

## Community style tooling

Convention and style rules are adopted, not built. The measured candidates
(2026-11-18, against the three validation corpora):

| Corpus | `gdlint` findings |
|---|---:|
| One-shot experiment | **516** (474 line-length, 21 unused-argument, 13 class-definitions-order, …) |
| Pixelorama (mature production app) | **0** |
| godot-demo-projects (legacy demos) | 551 |

`gdlint`/`gdformat` come from [gdtoolkit 4.5.0](https://github.com/Scony/godot-gdscript-toolkit)
(pip, MIT, actively maintained). The newer
[gdstyle](https://github.com/atelico/gdstyle) ships one binary with 52 rules
and scene-aware renames across `.tscn`/`.tres`. A game project picks one and
runs it as a plain check command; the harness treats it like any other
deterministic gate. Style tooling is validated in the experimental
`.harness/decision-env` and is deliberately absent from the locked harness
environment.

**Registered gate (LINT-GD-1).** `gdlint` is now a named check row:
`scripts/godot_check.py lint <project> --policy godot.toml` scopes the lint to
the `.gd` files the boundary policy covers, resolves the tool on PATH, fails
closed when it is unavailable, and propagates the tool's exit code. Any
compiled contract whose project carries the root `godot.toml` convention runs
the row by default; contracts without the convention never gain the gate
implicitly. The posture above is revised explicitly by that reviewed ticket —
not silently: gdtoolkit remains absent from the locked harness environment,
and a target project installs it into its own verifying environment. The
fixture `.gd` files pass gdlint 4.5.0 — one incidental definition order in
`ui_bad.gd` was repaired inside the attempt, leaving every seeded boundary
violation intact — and a stub-on-PATH acceptance
test proves scoping, exit propagation and fail-closed behavior without the
real tool.


## The language-adapter boundary

`FEAT-LANGUAGE-ADAPTER-001` closes the loop: a non-Python project now runs
the same compile → review → verify lifecycle as the Python repository,
through four language-neutral seams in `harness.py`. Every GDScript-specific
rule stays in this adapter script; the core never parses GDScript, gains no
new dependency, and keeps the same ticket, receipt and review schemas.

- **Ownership.** A project's `godot.toml` may declare a `[components]` table
  mapping harness component names to native source files, for example
  `"game.stats" = "fixture/godot/stats.gd"`. A declared file must exist and
  sit inside one of the policy's `[[modules]]` paths; the catalog then
  resolves the component exactly like a Tach module, with the Trail graph
  (GDScript indexing above) as observed evidence. A root with neither
  `tach.toml` nor a language policy fails closed. Routing resolves ownership
  through the same conventions as the catalog — it applies the catalog's own
  module-path validation to convention components, so routing and the catalog
  never disagree: a single owned native component follows the STANDARD
  profile rules, a component mapped outside a declared module path is
  unowned and routes FULL, a policy the router cannot read contributes no
  rows (a malformed policy routes FULL rather than crashing — compilation is
  the gate that refuses it; a type-malformed convention policy is refused
  whole exactly as the catalog refuses it, so a module row whose path is not
  a string contributes nothing and every component of that policy routes
  FULL, and the same holds for a type-malformed `[components]` row — a value
  that is not a string unowns the whole policy for routing exactly as the
  catalog refuses it, while a well-typed component row whose file is stale
  still skips individually), and shared test configuration under `tests/`
  routes FULL while test source files of every managed language stay on the
  routine path. A ticket whose components all resolve to one native
  extension gets a native acceptance case file (`test_<id>.gd`) instead of
  `test_<id>.py`, and the generated catalog checks exactly that
  compiler-derived path for coverage — a metadata sidecar such as a `.uid`
  file can neither mark a ticket covered nor be named as its acceptance
  file.
- **Installation-resolved rows.** Every registered script check resolves its
  adapter script from the Archforge installation (the directory containing
  `harness.py`), not from the candidate: `doc_gates` runs the installed
  `scripts/doc_catalog.py`, and `godot_boundaries`, `gdlint` and
  `godot_cases` run the installed `scripts/godot_check.py`. A verified
  attempt is never required to vendor adapter scripts, and a copy of
  `scripts/doc_catalog.py` that is vendored anyway — into a dependency-free
  project — degrades through its fallback and still starts and renders,
  exactly as before the language-adapter rounds.
- **Public surface.** `python harness.py api-digest <file>` dispatches by
  extension: Python through the AST digest, `.gd` through
  `scripts/godot_check.py surface` — a fingerprint over complete class-scope
  declarations, each qualified by its owning class — so moving a member
  between classes flips the digest — including the members of inner classes,
  enums, static members and multiline signatures: `class_name`, `extends`,
  `class`, `func`, `signal` and public `var`/`const` lines, with comments
  stripped only outside string literals — multiline strings carry their
  state across physical lines. Changing a word in a multiline default or
  enum label changes the digest. Whitespace-only changes inside the string
  can collide, and a function-local multiline string can enter the digest.
  The tested standalone forms include stacked annotations, space-separated
  argument lists, and multiline or parenthesized arguments. Godot binds
  across blank lines and comments. Moving an `@export` between properties
  changes the digest in these tests. One exception is an annotation-only
  suffix such as `) @export` on a multiline annotation's closing line.
  An inline-decorated
  declaration (`@onready var health: int = 10`) is its own member block,
  never a pending annotation, so a public rename on that line flips the
  digest even when a private member follows on the next line; a member
  written on a multiline annotation's closing line is its own declaration
  carrying the completed annotation, bound with the scope the annotation
  opened in — never the closing line's physical indentation, so a
  dedented closing bracket cannot pop the owning class and detach an
  export from the member it decorates — so the private member that
  follows can never merge with — and discard — it; an inline-annotated
  class head (`@warning_ignore("...") class A:`) opens and names its
  scope exactly like a bare class line, so the members inside keep
  their owning class in the digest; an explicitly
  exported property stays in the surface even under a private `_`-prefixed
  name (the
  Inspector shows it) — member visibility is decided by the declared
  name alone, scanned string-aware past owner prefixes and annotation
  arguments, so private-looking text in a default value or an
  annotation argument can never hide a public member — and the surface
  adapter decodes piped stdin as
  UTF-8 explicitly, so a non-UTF-8 Windows console encoding cannot
  mojibake Unicode class names into shared owners. Bracket counting ignores
  brackets inside string literals, so a parameter's string default containing
  `")"` no longer ends a multiline signature early. Unicode identifiers are
  first-class in the fingerprint: class-name matching accepts any
  Godot-legal identifier.
  Verification reports an unapproved native surface change with the same
  problem a Python one gets, and a reviewed delta approves it with the
  adapter's digest.
- **Evidence.** The registered `godot_cases` row runs the project's declared
  case command — the policy's `[cases]` table with a `{report}` placeholder —
  validates the shared case report it must write
  (`{"cases": [{"id": ..., "status": "passed|failed|skipped"}]}`), and exits
  nonzero when the runner fails, a case fails, or the report is missing or
  malformed; an unrelated skipped case is counted, never failed, while a
  skipped case the receipt depends on still fails the link. A check the
  ticket itself declares runs marked during verification: the native case
  row then fails closed when the policy declares no `[cases]` runner —
  configure the runner or drop the check from the ticket — while the
  unmarked default row keeps its lenient behavior and rides only when the
  convention can run, and the marker itself is set per row from the current
  contract alone, never inherited from the calling environment, so a
  nested verification's default rows cannot be flipped by a marked caller.
  An absent or
  empty `[cases]` table records no declared runner instead of failing every
  contract — the evidence row rides only when a runner exists — while a
  `[cases]` value that is not a table still fails closed. Verification
  validates that report as a whole before admitting any observation — a
  report the adapter rejects can neither satisfy a link nor establish a
  defect — and then binds requirement links to the evidence producer of the
  acceptance file: a native case report cannot satisfy a Python acceptance
  case, and pytest cannot satisfy a native one. An empty Python suite
  (pytest exit 5, a mixed project with no Python test files) is recorded
  without failing a contract whose evidence comes from the other world —
  requirement links still demand the acceptance file's own producer, and
  the exemption never applies to a pytest row the ticket explicitly
  declares: a contract that requires pytest asserts Python evidence exists.
  The row rides the `godot.toml` convention by default, alongside `gdlint`.
- **Compatibility.** Default checks compose by convention: a Tach policy
  brings the Python rows (unchanged for every existing repository), a
  `godot.toml` brings the Godot rows, and a project carrying both runs both
  worlds' gates. The bounded edit path composes its checks the same way, so
  a mixed project runs both worlds' rows for any edit and a native edit can
  never be approved with only the Python checks.

A real project declares its own runner in `[cases]`; the headless selftest
below composed through `godot_check.py selftest` is the natural candidate,
with the two-step import pass kept in the project's own script. The adapter
stays generic.

## Headless Godot checks

`scripts/godot_check.py` runs a command and reports `{"exit", "output"}` —
the same shape the verifier records for Tach and pytest, so a future
compiled-check integration consumes it unchanged:

```powershell
.\.venv\Scripts\python scripts\godot_check.py selftest <project> --godot <binary>
.\.venv\Scripts\python scripts\godot_check.py run --timeout 60 -- <any command>
```

Validated end to end against the experiment selftest (Godot 4.7.2):
`67 passed, 0 failed`, exit 0. A cold checkout first needs one import pass
to build the global class cache that `class_name` references resolve through
— a fresh copy without `.godot/` fails to parse the selftest until this runs:

```powershell
godot --headless --path <project> --import   # once, after a fresh clone
```

A Godot project consumed by the harness should encode that two-step in its
own check script; the adapter stays generic.

## What is deliberately not done yet

- The check registry is generalized and the `gdlint` row rides the root
  `godot.toml` convention by default (LINT-GD-1); the `godot_cases` evidence
  row rides the same convention (FEAT-LANGUAGE-ADAPTER-001), the Godot
  boundary gate stays ticket-declared, and composing a real project's
  headless selftest into its own `[cases]` command still needs that
  project-side script.
- Multi-ticket dependency plans: `FEAT-DAG-001`.
- The OpenCode side of the paired benchmark: `BENCH-OPENCODE-001`.
- Local GPU decision models: `FEAT-DECIDE-LOCAL-001`.

Tickets live in `tickets/` and compile with `python harness.py compile
tickets/<id>.json` when work starts.
