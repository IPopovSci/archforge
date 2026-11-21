# Orchestration follow-ups for context and model cost

Status: proposals for the next design review. Model defaults, compaction thresholds and rollout are open decisions. The current single-ticket repair work is tracked separately. [Orchestration design](orchestration-design.md) · [Single-ticket scope](../../tickets/ORCH-2.json)

## Why revisit the cost

Across the main checkout and the ORCH-2 worktree, local OpenCode history showed 2,405 assistant steps with input usage on full GLM and 221 on Flash. Build accounted for 1,807 full-model steps. Across seven compactions, the nearest GLM input in the same session fell from 168k–295k tokens before compaction to 9k–37k afterward, including cached input. The operator observed roughly $0.08 and $0.0124 for individual continuations. Local cost fields did not establish billed prices or show that these turns did equivalent work. Use these observations to motivate the proposals below.

## Checkpoint progress before discarding history

At a verified milestone, have Archforge build a checkpoint from its records: scope and grant, target revision, accepted decisions and evidence, active assignments and dispatch identities, unresolved questions, pending approvals and remaining allowance. Keep exact instructions and evidence accessible by revision-bound pointers. Use a short semantic summary for rationale. Carry conversational suggestions forward as proposals until the operator confirms them.

Consider compaction or a fresh scope conversation after a leaf closes or before a new independent phase. Reserve enough context for the next turn and its expected tool output. At a safe boundary, estimate whether the remaining turns will save more than summarizing, fetching evidence again and likely rework will cost. Keep context headroom and estimated spend visible separately. A nearly finished scope may be cheaper to close immediately. If a worker is active, recover its existing assignment from the checkpoint before dispatching anything.

## Try Flash in the operator's chat

The [semantic properties design and synthetic pilot](prompt-design.md) examines how to compose the intake and reviewer prompts for this experiment.

The operator would still open their ordinary OpenCode chat. Flash could clarify a request, find relevant tickets and draft the proposed scope. Before dispatch, show the requested outcome, revision, included and excluded work, constraints, allowed actions, cap and unresolved questions. Preserve the operator's original words alongside the draft. Archforge validates references and records approval against the exact terms. If the request has two plausible meanings, ask the operator or escalate that question with its source text.

After design stabilization, replay a small set of representative requests through Flash and the existing chat model without launching workers. Include a late correction, an explicit exclusion, a shared prerequisite and a request to review features with repairs deferred. For the last case, the proposed actions must allow evidence collection and leave source edits unauthorized. Compare each draft with operator-reviewed expected intent, including omissions, invented requirements, lost corrections, unnecessary clarification, latency and total cost through approval. A schema-valid draft can still authorize the wrong work. Treat a silent scope expansion or lost constraint as a reason to keep Flash opt-in while the failure is investigated.

## Spend model turns where judgment changes the outcome

Archforge can schedule, assemble packets, run checks and format status directly. Try Flash first for bounded edits, specific repairs and evidence extraction. Keep strong-model judgment available for disputed intent, shared interfaces and independent FULL review. Escalate the unresolved question with the evidence already collected.

Attribute usage per step to scope, role, model and purpose, including operator chat, summary, engineering, review and retries. Record uncached input, cache reads and writes, output, reasoning and reported cost where available. Keep missing billing data explicit. Compare total cost per verified outcome alongside reopened findings and operator corrections. Decide on Flash defaults and compaction thresholds only after those outcomes can be observed.
