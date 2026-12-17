# Provenance altitudes — drafts, plans, tasks, change sets

Status: **draft design, two decisions pending (§7).** How intent at different
altitudes relates as provenance: a draft is refined into a plan, a plan is
decomposed into tasks, a task is realized by a change set, and change sets may be
grouped into a set (epic/release). Uses the shared
`contracts/PROVENANCE-ENVELOPE.md`. Advice, not yet settled contract — the two
flagged decisions need confirming before this becomes normative.

## 1. The altitudes

| altitude | what it is | trust | lifecycle |
|----------|------------|-------|-----------|
| **Draft** | raw intent: an idea, a prompt, a proposal, often agent- or externally-authored | **untrusted** (treat like historical transcript text) | upstream; not governed |
| **Plan** | structured, accepted intent, decomposed into work | governed (reviewed/accepted) | the first WeftMark-native governed artifact |
| **Task** | a committed unit of work | governed | binds to a change set |
| **Change Set** | the code realization (existing `ChangeSet`) | governed | `planned→active→review→merged→closed` |
| **Change-Set Set** | an aggregate over change sets (epic/release) | governed | see §7 decision 1 |

## 2. Edges (all in the shared envelope)

```
plan        refines      draft          (plan → draft)
task        decomposes   plan           (task → plan)
change set  realizes     task           (change set → task)
set         groups       change set     (set → change set)
```

All four are **downstream → upstream** and are **many-to-many**: a plan may
refine several drafts, a task decompose several plans, a change set realize
several tasks, a set group many change sets. The ancestry is a DAG, not a tree.
Do not add per-altitude parent fields; these are ordinary envelope edges with the
relations above.

## 3. Drafts stay upstream; WeftMark stores the edge

A draft's **body** lives where it was authored (sylvae / opencode / Frog / a
human note). WeftMark stores only the `refines` edge from the plan to a
`<scheme>:<id>` node ref for the draft — not the draft text. Rationale:

- Drafts are untrusted intent; keeping their text out of the governed ledger
  keeps the untrusted-content boundary clean (same posture mneme takes with
  historical transcripts).
- The plan is the first governed artifact: promoting a draft to a plan is a
  **fail-closed event** through the gateway `apply_command`
  (`altitude.promote`), recording `authorized_by` + `chain_hash`. Promotion is
  where a human (or a governed agent) accepts the intent.

## 4. Binding is explicit, never inferred

Every altitude edge records the authorizing actor and an identity/content hash,
exactly as Frog already refuses slug-equality as import provenance. A `realizes`
edge between a task and a change set is written when the binding is made, not
derived from a matching title. This is the integrity teeth: the DAG cannot be
back-filled by guesswork.

## 5. Evidence flows down as context, not up as proof

This is the load-bearing rule. Evidence attaches at the altitude where it is
produced (almost always the change set) and is **computed upward**, never
asserted upward:

- A change set's standing comes from its own evidence (existing behavior).
- A task's "done" is **derived** from its realizing change sets' *current*
  evidence. The task asserts nothing on its own.
- A plan's progress is derived from its tasks; a draft's is meaningless (it is
  intent, not work).
- A set's readiness is derived from its grouped change sets.

So "the plan is complete" is always a rollup over descendants' current evidence,
and it degrades automatically when a descendant's evidence goes `STALE` or
`SUPERSEDED`. This matches WeftMark's "counts, not accomplishments" and mneme's
"a recorded claim is not proof."

## 6. Supersession propagates by policy, not cascade

Reuse the existing `supersede` / `SUPERSEDED` machinery at every altitude:

- Superseding a plan does **not** auto-abandon its tasks/change sets. Their
  `decomposes`/`realizes` edges to the old plan are marked *needs-rebinding*, and
  a governed decision (`apply_command`) re-parents them to the new plan or closes
  them.
- A superseded draft leaves its plan intact (the plan is already governed); the
  `refines` edge simply points at a superseded node.
- No silent cascades: every re-parent or close is an authorized, chain-recorded
  event.

## 7. Decisions pending (defaults chosen, confirm before normative)

1. **Is a change-set set first-class?** *Default here: a lightweight named
   aggregate with `groups` edges and a derived readiness rollup — no new
   lifecycle state machine — unless a set must carry its own evidence/review
   (e.g. a release gate). If it must, promote it to a governed entity with its
   own `planned→…→closed` lifecycle.*
2. **Above Frog, or native in WeftMark?** *Default here: model drafts/plans
   natively in WeftMark via this envelope, with Frog as one draft/plan **source**
   among several (its existing provenance-binding becomes the `refines`/
   `decomposes` edges). The alternative — extend Frog upward to own drafts — ties
   the altitude model to one planning tool, which the envelope is meant to avoid.*

## 8. Naming

Keep the altitude relations **technical** (`refines`, `decomposes`, `realizes`,
`groups`). The suite already carries two metaphor frames — memory (Anamnesis, for
session recollection) and botanical (graft/transplant, for code movement). A
third metaphor for altitudes would be noise; plain relation names read best in
the DAG and in code.
