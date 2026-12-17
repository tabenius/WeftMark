# Cross-boundary provenance — code that moves between repos and projects

Status: **draft design.** How provenance and evidence survive when code leaves
the worktree it was born in: extracted into a new repository, forked into a new
project, absorbed from elsewhere, or moved within a repository. Uses the shared
`contracts/PROVENANCE-ENVELOPE.md`.

## 1. The assumption this breaks

WeftMark binds evidence to a **clean commit in one repository's worktree**, and
a `ChangeSet`'s `repository_id` is immutable — `InvalidLineageChange` is raised
if repository lineage would change. `LineageEvent` only models git moves *within*
a repo (`activated`, `head_advanced`, `branch_moved`, `rebased`). So today,
nothing models code crossing a repository boundary: SHAs and paths change, the
change-set id is repo-local, and evidence producer ids reference runs against the
old worktree. Without an explicit model, provenance silently dies at the boundary.

A cross-boundary move must therefore be a **recorded, authorized event**, never
inferred from a name or path match — the same stance Frog already takes ("slug
equality alone is not accepted as import provenance").

## 2. Boundary kinds

Each is an edge in the shared envelope, `to` = source, `from` = destination:

| kind | relation | shape |
|------|----------|-------|
| move within a repo | `moved_within` | path change, same `repo:`; git history preserves it |
| extract / split | `derived_from` | subset of repo A → new repo/project B (A → B) |
| absorb | `absorbed_from` | repo A folded into repo B (many sources possible) |
| fork into a new project | `derived_from` | whole lineage continues as B, tagged `fork` in `note` |

## 3. Anchor to content, not path or commit

Because `filter-repo`/`subtree` rewrite SHAs and paths, a cross-boundary edge
anchors on a **content digest** plus the source identity:

```jsonc
{
  "envelope": "provenance.edge.v1",
  "from": "repo:tabenius/newproj",
  "to":   "repo:tabenius/weftmark",
  "relation": "derived_from",
  "at": 0,
  "produced_by": { "kind": "human", "id": "…" },
  "authorized_by": "<apply_command id>",
  "attestation": { "sig": "…", "signer_id": "…", "backend": "soft" },
  "note": "extract: src/weftmark/foo/** → newproj/foo/**"
}
```

with companion edges carrying the fine-grained anchors:

```
content:sha256/<digest of the moved tree>   derived_from   commit:tabenius/weftmark@<src sha>
```

Prefer history-preserving extraction (`git subtree split`, `git filter-repo`) so
the `commit:` anchor references real ancestry. When a plain copy is unavoidable,
the edge still records the `content:` digest and MUST be attested — the loss of
git ancestry is exactly why the event has to be explicit and signed.

## 4. Inherited evidence

You do not re-run everything on the far side of the boundary. Instead, B's change
set carries **sealed evidence references** back to A's evidence:

```
weftmark:cs/<B>   inherits_evidence   weftmark:ev/<A's evidence id>
```

The inherited record carries A's evidence id, its audit `chain_hash`, and the
`content:` digest it covered. Rules:

- Inherited evidence is marked `inherited` with its origin and is **weaker than
  local**: it shows "this was tested/reviewed over there," never "it was tested
  here."
- It goes `STALE` (new `StaleReason.CONTENT_DIVERGED`) as soon as the `content:`
  digest it covered changes on B's side. Divergence, not time, expires it.
- New local evidence in B `supersedes` the inherited record for the files it
  covers. A change set can be a mix of inherited-but-current and locally-proven
  evidence, and the rollup must show the split (extend the existing
  current/stale/superseded counts with an `inherited` dimension).
- Governance/security evidence (`security:governance`) is **never** inherited
  across a boundary — it is environment-bound and must be re-established locally.

## 5. The lineage graph is cross-repo

With these edges, provenance is a DAG across repositories and projects, not a
per-repo tree. Each WeftMark instance remains the evidence authority for its own
repo; a cross-boundary edge references *both* sides by `repo:`/`weftmark:` node
refs. Dash assembles and renders the graph (it is the only cross-repo surface),
showing for any change set: where its code came from, which evidence is local vs
inherited, and whether any inherited evidence has gone stale on divergence.

## 6. Authority and integrity

- A cross-boundary move is a provenance mutation → gateway `apply_command`
  (`lineage.graft`, `lineage.absorb`), validated, idempotent, deadline-bound,
  appended to the audit chain.
- Cross-boundary edges cross a trust boundary, so `attestation` is **required**
  (§5 of the envelope). This is what stops a destination repo from fabricating
  "this came from a reviewed source."
- `rebsync` (content-addressed, encrypted chunks over restic) is the natural
  carrier for the sealed evidence + content across repos: it already publishes
  content-addressed objects, so the `content:` digests in these edges can be the
  same digests rebsync stores.

## 7. Open questions

- Shared ledger vs. paired references: should a cross-boundary edge live in one
  shared provenance ledger, or as mirrored edges in both repos' WeftMark ledgers
  that reference each other by `id`? (Default: mirrored edges; no new shared
  service.)
- Partial extraction: when only part of a change set's tree moves, do we split
  the source change set first, or allow a `derived_from` edge at
  sub-change-set (`content:`) granularity? (Default: `content:` granularity, no
  forced split.)
- Re-validation budget: inherited evidence that goes stale on divergence needs a
  local re-run; who schedules it — the destination's attention queue, or an
  explicit `apply_command`?
