# Reviewing a change before publication

The [issue-pipeline hub](../SKILL.md) points here for the critic dispatch:
the snapshot revision, the packet and fix-cycle rules.

## Snapshot the uncommitted work

Before review, run `pipeline.py base-sync` per
[base freshness](../SKILL.md#base-freshness) so the task branch contains a
freshly fetched `origin/<default>`; if the sync updated the tree, discard
earlier snapshots, checks and risk results and take a new snapshot on the
synced tree. Use the latest `base_sync.base` as the review base SHA.

Workers leave edits uncommitted. Turn the worktree into a reviewable
revision with the snapshot recipe of the repo's review procedure
(`phases.review`, read in the procedure worktree at the base commit) when
it has one, or the generic
`python3 "<kit>/scripts/pipeline.py" snapshot --worktree .worktrees/<task>`,
run as soon as each implement report is collected
([step 3.4](../SKILL.md#3-implement)). The generic snapshot builds a commit
from a temporary index seeded by copying the worktree's real index into a
private directory, so staged removals and other index-only changes are in
the snapshot. It moves no ref or index entry, prints the snapshot SHA and
tree ([state](state.md#prep-helpers-scriptspipelinepy)), and exits non-zero
if any git step fails. Then pass that SHA to `review-prep`, which creates
and warms the review worktree; dispatch the review only after it exits 0:

```sh
python3 "<kit>/scripts/pipeline.py" review-prep --repo <owner>/<repo> \
  --task <task> --checkout <checkout> --worktree .worktrees/<task> \
  --snapshot <snapshot> --cycle <n> [--prefix "<command_prefix>"]
```

Record the snapshot SHA as the reviewed head for this cycle and its tree
(both helpers print it). A later edit is a new
snapshot and a new review.

## Review worktree

The snapshot moves no ref: the task worktree's HEAD is still the base (or
the synced base when `base-sync` advanced the branch), and the critic refuses
a worktree whose HEAD is not its packet's head. Each
review cycle `<n>` gets its own throwaway detached worktree at the snapshot:
`review-prep` creates `.worktrees/<task>-review-<n>`. The worktree's HEAD
keeps the snapshot commit reachable while it exists. After the report is
collected and the critic session is no longer running, remove it with
`git -C <checkout> worktree remove .worktrees/<task>-review-<n>`
([`delegate` step 8](../../delegate/SKILL.md#8-report-and-clean-up)); a
refusal means something wrote to it: keep it and report its
`git status --short`. Keep the snapshot SHAs in task state and the report:
a later delta review diffs them.

## Route risk and choose the critic

Run the deterministic risk router on the same base and snapshot before
choosing the critic, and record its result in task state
([step 4.2](../SKILL.md#4-review)):

```sh
python3 "<kit>/scripts/risk_route.py" --checkout <checkout> \
  --base <base-sha> --snapshot <snapshot>
```

It reads the target repo's optional `risk:` section from the manifest at the
base commit. `standard` prefers the default `critic` tier (Claude Sonnet);
`high` prefers `critic-strong` (Claude Opus). `backup: true` also carries the
PR `backup-verification` label and verification note through publication, and
the factory ready-to-merge gate surfaces it. With no `risk` section the
result is always `standard` with `backup: false`.

The critic's vendor must differ from the vendor of **every** model that
implemented the change. The implementer vendor set covers every implementer
session that made a change: `builder` (DeepSeek by default), `builder-strong`
(Claude/Anthropic), and `builder-fallback` (Kimi/Moonshot) when the
Claude-quota fallback ran.

- Track each implementer session's vendor from the roster row of the agent
  that ran it (`builder`, `builder-strong` or `builder-fallback`). A session
  whose turns all failed on the Claude usage window (run recorded `BLOCKED`
  with cause `quota-exhausted`) made no change and adds no vendor; a session
  that made a change before a later turn failed on quota still counts. If a run
  record's `mismatch` says the session resolved to a different model or
  harness, its vendor is not established: stop and ask the user or identify
  the vendor before choosing.
- A Kimi-built change (any `builder-fallback` implement turn, vendor
  Moonshot) excludes `critic-alt`, which is also Moonshot. For a Kimi-only
  change, `critic` and `critic-strong` (Anthropic) remain valid.
- After an escalation to `builder-strong`, the implementer vendors include
  both `builder`'s and `builder-strong`'s; use another differing-vendor row,
  such as `critic-alt` (Moonshot) for a Claude-implemented change.
- On the quota-fallback path (a second fix cycle or `hard-at-intake`
  escalates to `builder-strong`, whose first turn fails on quota, and
  `builder-fallback` takes over), `builder-strong` made no change: the
  vendor set is `builder`'s (when it ran) and Moonshot, so `critic` or
  `critic-strong` (Anthropic) is valid and `critic-alt` is not. Only when a
  `builder-strong` session made a change and `builder-fallback` also did
  does no roster critic row differ from the whole vendor set: stop and ask.
- The risk route prefers `critic-strong` for `high` and `critic` for
  `standard`. If that preferred row's vendor is in the implementer vendor
  set, use another differing-vendor row and report that the preferred tier
  could not be used.
- No roster row differs: say so and stop. Never review same-vendor, and
  never let risk routing override this rule.

## Packet

Use the `delegate` packet rules and add:

- the review worktree `.worktrees/<task>-review-<n>` (relative and
  absolute), base SHA, the snapshot head SHA (its HEAD) and its tree;
- `AGENTS.md` and the repo's review procedure by their paths in the
  procedure worktree at the base commit, `.worktrees/<task>-base/<path>`
  (relative and absolute; [hub step 2.3](../SKILL.md#2-worktree-and-procedures)),
  with the instruction to follow those and not the copies in the review
  worktree, which the change may have edited or deleted;
- the frozen acceptance criteria: the worker copy
  `.worktrees/<task>.inputs/issue.md` (relative and absolute) + its sha256,
  and the text quoted when short;
- the acceptance bar ([Acceptance bar](#acceptance-bar));
- the draft commit message and PR body, so the privacy scan covers them;
- the exact report file path
  `.worktrees/<task>.inputs/<session>-report.md` (relative and absolute) and
  the required report: the repo procedure's full report followed by the
  `FACTORY-REPORT` block with `role: review`, `head:` the snapshot SHA, and
  `verdict: APPROVE|REQUEST_CHANGES|BLOCKED`, written to that file, and the
  short final message ([report contract](../../delegate/references/report.md#report-file)).

The review is read-only except its report file. The critic never edits,
commits, pushes or opens a PR.

## Acceptance bar

The acceptance bar is the repo review procedure's blocking cases: a finding
that fails a frozen acceptance criterion; is a correctness, security or
data-loss defect reachable in normal use; or loosens a guardrail or
authorization rule without the issue asking for it. The repo's review
procedure governs and may add its own blocking cases.

## Verdict and fix cycles

- `APPROVE`: proceed to validation and publication. Carry non-blocking
  notes into the PR body or final report.
- `BLOCKED`: if the blocker is a mistake in the packet (wrong path, SHA or
  missing input), correct the packet on the same critic session as
  `delegate` step 6 allows. If it is missing access or an unresolved design
  choice, ask the user.
- `REQUEST_CHANGES`: any blocking finding starts a fix cycle. A first
  blocking finding gets one fix cycle on the same `builder` session with no
  escalation. Send the implementer the frozen criteria, the acceptance bar,
  the blocking findings with their `path:line` evidence and the repo
  procedure; do not ask it to satisfy non-blocking notes. Follow the
  escalation order, the `second-fix-cycle` trigger for a second fix cycle
  (which escalates to `builder-strong`), the `quota-fallback` trigger for a
  Claude-tier dispatch whose usage window is exhausted (fallback to
  `builder-fallback`), `hard-at-intake`, and the two-cycle cap in the skill.

From the second review cycle on, dispatch a **delta review** per the repo's
review procedure: give the critic the prior cycle's findings, the diff since
the last reviewed head (`git diff <previous-snapshot> <snapshot>`, or the
interdiff of the PR base/head diffs when the
base moved), and the acceptance bar. The critic verifies each prior finding
as fixed or still open and reviews the changed lines. A new finding outside
the changed lines still blocks when it fails a frozen acceptance criterion,
is a `reachable-in-normal-use` correctness, security or data-loss defect, or
loosens a guardrail or authorization rule without the issue asking for it;
only other findings there are non-blocking notes.
