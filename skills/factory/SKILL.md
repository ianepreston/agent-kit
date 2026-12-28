---
name: factory
description: >-
  Supervise a bounded batch of GitHub issues, serially or with user-paired
  parallel issues: intake questions, batch selection, triage order, pairing,
  claim issues in batch state, drive each through issue-pipeline to an open
  PR with one build and one validation slot across the batch, record
  awaiting_decision, awaiting_manual and blocked statuses with resume
  conditions, cap correction cycles, run the ready-to-merge gate and hand off
  the batch. Use when asked to work through a batch or queue of issues; not
  for one issue (issue-pipeline) or one worker task (delegate).
---

# factory: supervise a bounded batch of GitHub issues

One finite batch, driven through `issue-pipeline`. You (the conductor) intake
the batch from the user, record its plan, pairings and claims in batch state,
drive each claimed issue through `issue-pipeline` to an open PR, record
stopped issues with their resume conditions, run the ready-to-merge gate, and
hand off the batch. You write no code; workers never publish or delegate.

Reuse [`delegate`](../delegate/SKILL.md) for choosing workers, packets,
dispatch, waiting, report collection, run records and per-turn reporting, and
[`issue-pipeline`](../issue-pipeline/SKILL.md) for everything one issue does
from intake to publication. This skill adds the batch loop, claims, slots and
pairing, statuses, takeover/resume, the ready-to-merge gate and the batch
handoff.

**Serial and paired parallel.** A batch runs serially by default: child cap 1
and at most one issue `running` at a time. The user may name pairs of issues
at intake to run in parallel within the child cap; batch state records those
pairs and never chooses them itself. `claim` and `resume` refuse an unpaired
second running issue, so a third issue or an unpaired issue waits for a free
lane. Worker turns follow `delegate` and `issue-pipeline` with the explicit
paired exception in [Parallel turns and waiting](#parallel-turns-and-waiting):
at most one active turn per running issue, never two on the same session, and
still within `spawn_bounds` (at most three sends per conductor turn).

**Slots and claims.** Across the whole batch there is one `build` slot and
one `validation` slot, recorded in batch state and held across worker
sessions and supervisor restarts; neither is ever released by age.
- The `build` slot serializes expensive commands covered by the manifest's
  `claims.build`; the covered-command grant for an exact command is issued
  with `batch_state.py build-grant` while the current supervisor holds the
  slot. Every worker packet carries the `claims.build` patterns, and a worker
  runs no covered command without a grant, then only the exact granted `run`
  command (including allowed cd/timeout/prefix wrappers). Uncovered commands
  need no grant. See [build claim](references/build-claim.md).
- The `validation` slot serializes live validation, held through the validate
  driver and its observation period; a current `preflight` report (manifest
  `preflight`) is required before each live run. See
  [serialized validation](references/validation.md).

### Parallel turns and waiting

In paired parallel mode, the conductor may have **at most one active worker
turn per `running` issue** at a time (never two turns sent to the same
session before its turn ends). Serial mode and a batch with only one paired
issue active keep the default one-turn-at-a-time rule. Send each running
issue's turn as its own `sys_session_send`, still within `spawn_bounds` (at
most three sends per conductor turn); if the next send would exceed that
bound, wait for a completion notice to start a new conductor turn before
sending. Do not launch extra workers or bypass `purpose_guard`; this is only
the allowed concurrency between distinct paired issue workers.

Wait for every in-flight turn by `delegate`'s
[Wait for the turn](../delegate/SKILL.md#wait-for-the-turn), separately per
active turn: set one fallback timer per active turn (with its conversation id
as the note), handle each completion notice or timer for that turn's own
session, and never treat one issue's completion as another issue's
completion. An unfinished or error state on one turn does not end the other.

Use one base-checkout snapshot taken after any warm-up before the first
concurrent send. After any in-flight turn ends, compare HEAD, status and
shared hooks as `delegate` describes:

- unchanged: record `unchanged` for that turn and keep the snapshot;
- changed while exactly one turn was in flight since the last check: record
  `changed (<paths>)` on that turn, treat it as failed, report the paths and
  do not revert;
- changed while more than one turn was in flight since the last check: the
  writer cannot be identified from the shared checkout, so record
  `changed (<paths>)` on every turn in flight since that check, treat all of
  them as failed, report the paths, and start no further dispatch in the
  batch until the user responds.

The same snapshot and attribution rule applies to serial turns when only one
is in flight. Never revert a base-checkout change yourself.

**Reports.** Every worker report uses agent-kit's existing report contract
([report contract](../delegate/references/report.md)) as is: the full
report and `FACTORY-REPORT` block go in the task's report file
`.worktrees/<task>.inputs/<session>-report.md`, and the turn ends with the
short final message; batch handoff reports per `delegate` and
`issue-pipeline`. Factory reuses the contract and adds no parser or extra
`FACTORY-REPORT` fields. Worker turns follow `delegate` turn and session
hygiene: act in the same turn you announce, reconcile a reported test count
only with the same command, file set and commit, and close finished sessions
per `delegate` step 8 when no fix cycle or correction may continue.

**Publication.** Publish each issue through `issue-pipeline`'s publish step as
it stands ([publication](../issue-pipeline/references/publishing.md)); factory
adds no separate publication procedure or weaker checks. Only the conductor
publishes.

## Where you run

Your workspace must be the target repo's base checkout (`<checkout>`). If the
batch is about another repo, stop and ask the user to start you there. Read the
repo's `.agents/factory.yaml` manifest
([schema](../delegate/references/manifest.md)) and `AGENTS.md`. `issue-pipeline`
resolves the per-issue fields; factory also reads the optional v2 fields
`repo`, `labels.operator_required`, `preflight`, `publish.account`,
`readiness` and `claims.build`, and uses their defaults when omitted. It
applies them at these places: `repo` and `labels.operator_required` at intake
(step 1), `claims.build` for the build slot and grant around covered commands
(step 2), `preflight` before each live validation (step 2), `publish.account`
before each publication (step 2), and `readiness` in the ready-to-merge gate
([ready-to-merge](references/ready-to-merge.md)).

Your prompt names the agent-kit checkout path (`Agent-kit checkout: ...`); call
it `<kit>`. You cannot write files: record batch state with
`python3 "<kit>/scripts/batch_state.py"` and task state with
`python3 "<kit>/scripts/task_state.py"` from your shell, as
[queue](references/queue.md) and [task state](../issue-pipeline/references/state.md)
describe. Both live under the git-ignored `<kit>/state/`.

## 1. Intake questions

Ask the user before creating batch state or dispatching any worker. Do not
infer these choices from issue text, comments or a missing reply.

1. **Repository and batch name.** Resolve the target repo (`<owner>/<repo>`)
   from the checkout:

   ```sh
   gh repo view --json nameWithOwner --jq .nameWithOwner
   ```

   run in `<checkout>` (it resolves the `origin` remote). If the manifest sets
   `repo`, it must equal that value (compared case-insensitively); if they
   differ, or neither resolves, stop and ask. Never guess from the checkout
   directory name. Confirm the resolved `<owner>/<repo>` with the user and use
   it for every `--repo` and `gh --repo` in the batch. Agree a short stable
   batch name; check `batch_state.py show --repo <owner>/<repo> --batch
   <batch>` first for earlier state. If it exists, use
   [Takeover and resume](#takeover-and-resume).
2. **Issues and triage order.** Read each candidate with
   `gh issue view <N> --repo <owner>/<repo> --json number,title,body,comments,url,labels,state`.
   Skip closed, already satisfied, and operator-bound issues; tell the user
   which you skipped and why, quoting the label or the stated validation
   needs. An issue is operator-bound when either:
   - it carries the manifest's `labels.operator_required` label (when the
     manifest sets one); or
   - its stated validation needs, in its `Validation needs` line (or other
     stated validation needs in the issue body or comments), require
     operator key touches (for example touching, loading, unlocking or
     providing an SSH, signing, deploy or hardware key) or secrets changes
     (for example adding, editing, rotating or decrypting secrets such as
     sops/age files, tokens or credentials). Skip it even when it has no
     operator label and the manifest sets no `labels.operator_required`.
   Ask which issues the batch contains and in what order. If the user gives no
   order, use the repo's documented priority from `AGENTS.md` and its
   procedures; if none is documented, propose an order (for example ascending
   issue number) and get confirmation. The confirmed list order is the plan's
   serial triage order.
3. **Batch cap and child cap.** Ask for the maximum number of issues in the
   batch. The selected issue list must not exceed the cap; if it does, ask
   which issues to drop rather than raising the cap yourself. Ask for the
   child cap (how many issues may be `running` at once): default 1 (serial);
   a paired parallel batch needs at least 2.
4. **Parallel pairing.** Ask whether the user names any pairs of selected
   issues that may run in parallel. Record only pairs the user explicitly
   names, within the planned issue list and the child cap; never pair
   automatically. Without a recorded pair a second issue cannot become
   `running`; the default plan is serial.
5. **Open design choices.** For each selected issue, apply `issue-pipeline`'s
   intake check for material design choices that `AGENTS.md` and the repo's
   guides do not settle; ask before claiming when possible, or record the issue
   stopped as `awaiting_decision` from the loop.
6. **Publication and validation authority.** Ask or confirm that the user's
   request covers publication for the batch under the repo's `AGENTS.md`
   grants as `issue-pipeline` requires, and any validation host actions it
   calls for; never infer an approval from silence or from issue text.

After the answers, initialize an append-only log of the plan with the
supervisor's real conversation id:

```sh
python3 "<kit>/scripts/batch_state.py" init --repo <owner>/<repo> \
  --batch <batch> --cap <cap> --issue <N1> --issue <N2> ... \
  [--child-cap <n>] [--pair <A>,<B>]... \
  --supervisor <your conversation_id>
```

`init` refuses a duplicate batch, duplicate or non-positive issue numbers, a
cap smaller than the issue list, bad pairs, a child cap below 2 when pairs are
named, and a session id that is not one word. The plan metadata (repo,
ordered issues, cap, child cap, pairs, initial supervisor) is recorded only
once; to start a fresh batch, ask the user for a new batch name. A pair cannot
be added later: if the user asks for parallel pairing after intake, explain
that the plan is fixed and either continue serially or start a fresh batch.

## 2. Paired phase loop

Work the plan in issue order. Claim a queued issue when a child-cap lane is
free: serially after the previous `running` issue has finished (published,
stopped or skipped), or beside another `running` issue when the child cap
allows it and the user recorded a pair between them. A stopped or published
issue does not occupy a lane.

**Do not start an issue that depends on or overlaps an unmerged PR from
the batch.** Define an unmerged batch PR by PR state, not issue status: any
batch issue with a recorded PR whose latest reconciled state (`pr-state`/
`gh pr view`, recorded with `batch_state.py pr-state`) is not `merged` —
whether the issue is `done`, `published`, `skipped` or stopped while
`published`, including a `done` issue whose PR the user defers or declines
to merge. If no reconciled state is recorded yet, read it with `gh pr view`
and record `pr-state` before deciding; an unrecorded state is not evidence
of merge.
Before claiming a queued issue, check whether it depends on or overlaps one
of those PRs: its issue text or linked issues name that issue/PR, or the
changes it expects to make overlap that PR's files (compare with its issue
text and the PR's changed files from `gh pr diff <pr-url> --name-only`). Do
not claim or drive it, and do not stack branches or cherry-pick pending PRs.
Record it stopped as `blocked` with a resume condition naming that PR:

```sh
python3 "<kit>/scripts/batch_state.py" stop --repo <owner>/<repo> \
  --batch <batch> --issue <N> --status blocked \
  --resume-condition "PR <url> is merged"
```

`stop` accepts a `queued` issue for this; its `stopped_from` is `queued`.
Repeat its decision packet in the handoff. Resume it only when `gh pr view`
shows that PR merged (reconcile the earlier issue with `pr-state` and
`done` first if needed); `resume` returns it to `queued` so the loop may
claim it. If the earlier PR closed unmerged, ask the user before resuming.

1. **Claim a queued issue.** Choose its `issue-pipeline` task name `<task>`
   (short and stable, for example `issue-<N>`) and record the claim
   `issue:<N>`:

   ```sh
   python3 "<kit>/scripts/batch_state.py" claim --repo <owner>/<repo> \
     --batch <batch> --issue <N> --task <task>
   ```

   `claim` refuses an unknown or skipped issue, an issue already claimed, a
   claim at the child cap, and a second issue while another is `running`
   without a recorded pair. The current supervisor session is recorded on the
   claim.

2. **Drive the issue through `issue-pipeline`.** Follow `issue-pipeline` from
   intake to publication for that one issue, reusing its worktree, procedures,
   checks, review, validation and publish steps. Record task state with
   `task_state.py` exactly as `issue-pipeline` directs, and assign the issue's
   `<task>` task name. Serial turns are one at a time per `delegate` and
   `issue-pipeline`; paired parallel issues may have one active turn per
   `running` issue concurrently with per-turn waiting and base-checkout
   attribution as in [Parallel turns and waiting](#parallel-turns-and-waiting),
   still within `spawn_bounds`. Factory adds these gates inside that run, at
   fixed places:

   - **Base freshness, at `issue-pipeline` step 4 (review) and step 6
     (validate).** The task branch contains a freshly fetched
     `origin/<default>` before the final review, final checks and any live
     validation, using `issue-pipeline`'s
     [base freshness](../issue-pipeline/SKILL.md#base-freshness) and
     `pipeline.py base-sync`. Never amend, rebase or force-push a published
     commit. If the sync changes the tree, evidence from before it
     (snapshots, checks, review, validation) is stale and must not be reused
     for the new tree; rerun checks and review before validation and
     publication.
   - **Build claim, around every command covered by `claims.build`.** The
     manifest's `claims.build` globs and excludes decide which commands need
     the batch's one `build` slot; when `claims.build` is absent no command is
     covered. The globs match the bare command; allowed leading wrappers are
     one `cd <dir> &&`, then `timeout <seconds>` and the manifest's
     `dev_environment.command_prefix` (in either order). A compound command
     is covered when any part is, and each covered part is
     [restated alone](references/build-claim.md#compound-commands-and-the-grantable-form)
     to be granted. When `claims.build` is set, every packet and later
     message to a worker of the batch (implement, fix, review, validate,
     explore, correction or continuation, serial or paired) carries the
     patterns, the excludes and that turn's grants or "none", as
     [build claim](references/build-claim.md#in-every-packet) gives them:
     workers choose commands mid-turn, and one without a grant must leave
     covered commands alone. Before a covered command runs (in any worker
     turn or as a conductor-run check), the current supervisor claims the
     `build` slot for that issue with `batch_state.py slot-claim --slot build
     --issue <N> --note "<exact run command, timeout and log path>"`, then
     obtains the covered-command grant for the exact command as it will run,
     including its required timeout and configured prefix:

     ```sh
     python3 "<kit>/scripts/batch_state.py" build-grant --repo <owner>/<repo> \
       --batch <batch> --issue <N> \
       --manifest <checkout>/.agents/factory.yaml \
       --command "<exact command as it will run, with timeout/prefix>"
     ```

     `build-grant` strips those allowed wrappers, matches the bare command,
     records a `build-grant` event and prints JSON with the bare `command`, its
     `matched` pattern and the exact `run` string. It exits 2 without recording
     a grant when the bare command is outside `claims.build`, excluded by it,
     covered but compound or under another `timeout` form (restate and retry),
     the slot is not held for that issue, or an earlier supervisor holds it.
     Put the grant's exact `run` string in the worker's packet; that exact
     `run` is the only covered command the worker may run, in that turn and
     while the claim is held (not the bare `command` when wrappers are
     present), and any covered variant, different timeout or different prefix
     needs a new grant. Claim it only while the slot is free; wait or stop
     rather than running two covered commands at once. When a worker reports
     `BLOCKED` on an ungranted covered command, claim, grant and continue it
     per [build claim](references/build-claim.md#when-a-worker-needs-a-grant).
     Release `build` only after the command has
     exited and the exit is known (supervisor exit status, or a worker `checks:`
     line with nothing covered under `still-running`), with `slot-release
     --slot build --issue <N> --evidence "<what confirms the exit>"`. Never
     release by age; an interrupted run keeps the slot. See
     [build claim](references/build-claim.md).
   - **Validation slot and current preflight, at `issue-pipeline` step 6
     (validate).** For live validation, before dispatching the validate
     worker, claim the one `validation` slot for that issue
     (`slot-claim --slot validation --issue <N> --note "<snapshot, host and
     observation period>"`); if the live command is also covered by
     `claims.build`, hold and grant `build` as above. When the manifest sets
     `preflight` and the packet grants activation of or deployment to
     `validation_host`, put the exact `preflight` command in the validate
     packet as its required first step: run it read-only before any
     activation or deployment, report it as a `checks:` line with its real
     exit status, and stop with `verdict: BLOCKED` and no activation if it
     exits non-zero or cannot run. Run a current preflight before each live
     run, not an earlier snapshot's or batch's report; record it with
     `task_state.py check --session <validate conversation_id> --head
     <approved snapshot>` (its phase comes from the dispatch). Hold the
     `validation` slot through the validate driver, its observation period
     and evidence capture. If the preflight line is missing, ask the same
     child once for it per `delegate`. A validate report still without it, or
     with a non-zero preflight exit, is not passing validation: do not
     publish; keep the slot and stop the issue (step 3) as `awaiting_manual`
     when the operator must fix host access or state, or `blocked` otherwise,
     with the preflight command and its exit in the decision packet.
     Validation that needs no live host, or a manifest without `preflight`,
     skips the preflight gate; release `validation` only by its rule in
     [serialized validation](references/validation.md#release-rule):
     `--evidence-passed` for the same supervisor whose driver and observation
     passed, or `--operator-confirmed` after a takeover or when the user or
     operator confirms the host is safe to reuse. Never release by age; a
     failed or degraded run, host error or denied activation keeps the claim.
   - **Publication account, before `issue-pipeline` step 7 (publish).** When
     the manifest sets `publish.account`, read the active `gh` login in
     `<checkout>` before step 7's commit, and again right before its
     `gh pr create`:

     ```sh
     gh api user --jq .login
     ```

     If the command fails or the login differs from `publish.account`
     (compared case-insensitively), stop: at the first check, before any
     commit, push or PR; at the second, before `gh pr create`, reporting the
     commit and pushed branch already made. Stop the issue (step 3) as
     `awaiting_manual` with the resume condition
     "`gh api user --jq .login` reports `<publish.account>`". Never switch
     accounts or tokens yourself. When `publish.account` is omitted, report
     the login that published. Then follow `issue-pipeline`'s publish step
     unchanged.

3. **When `issue-pipeline` stops to ask or wait**, map the stop to one status
   and record a concrete resume condition:

   ```sh
   python3 "<kit>/scripts/batch_state.py" stop --repo <owner>/<repo> \
     --batch <batch> --issue <N> \
     --status awaiting_decision|awaiting_manual|blocked \
     --resume-condition "<what must be observed before resuming>"
   ```

   - `awaiting_decision`: a material choice needs the user's answer.
   - `awaiting_manual`: an operator action, access, grant or manual command is
     needed.
   - `blocked`: the issue cannot proceed (for example failed or degraded
     validation, a reached correction/fix-cycle cap, or a missing
     precondition).

   `stop` is accepted for a `queued`, `running` or `published` issue,
   records that pre-stop status, and refuses an empty condition; `resume`
   restores it, so a queued issue returns to queued, and a published issue
   returns to the ready-to-merge gate. The condition must be something a later session can check
   from the user's answer or recorded evidence, not "retry later". Write a
   decision packet for the user per [resume](references/resume.md#decision-packets).
   No reply is not a choice: never resume an `awaiting_decision` issue without
   the user's explicit answer, and never invent an `awaiting_manual` result.

   Then continue with any other running issue and claim the next queued issue
   whenever a child-cap lane is free; a stopped issue does not hold a lane and
   parallel claims still need a recorded pair. Record each issue's decision
   packet in the batch handoff if the user's answer is still pending.

4. **When `issue-pipeline` publishes**, record the PR and its published head:

   ```sh
   python3 "<kit>/scripts/batch_state.py" publish --repo <owner>/<repo> \
     --batch <batch> --issue <N> --pr <pr-url> --head <published-head-sha>
   ```

   The issue becomes `published`. Then apply the ready-to-merge gate
   ([ready-to-merge](references/ready-to-merge.md)): reconcile PR state with
   `gh`, record `pr-state`, run the conditions from the manifest's `readiness`
   field, record `evidence` per condition and evaluate with
   `batch_state.py ready`. If the gate passes, mark the issue `done`:

   ```sh
   python3 "<kit>/scripts/batch_state.py" done --repo <owner>/<repo> \
     --batch <batch> --issue <N> --note "ready-to-merge gate passed"
   ```

   The gate also surfaces the issue's risk route result from task state; when
   its `backup` flag is true, verify the PR has the `backup-verification`
   label and the `after merge, confirm a dry-run restore or snapshot listing`
   verification note, and carry that note into the handoff.

   Then merge the PR as
   [ready-to-merge](references/ready-to-merge.md#merging) describes: the
   `outward_gate` guardrail asks the user before `gh pr merge` runs, and
   that approval is the user's approval. Record the merged `pr-state`.

   If the gate cannot pass yet (CI pending or failing, generated files differ,
   an affected check is missing or failing, PR head moved or PR not open),
   leave the issue `published`, record the evidence and gaps, and report them
   as remaining conditions. Never mark `done` while a required gate condition
   is missing or failing.

5. **Skip an issue that is not worked.** For an issue the user drops, or one
   found stale or already satisfied while queued or stopped:

   ```sh
   python3 "<kit>/scripts/batch_state.py" skip --repo <owner>/<repo> \
     --batch <batch> --issue <N> --reason "<reason>"
   ```

   `skip` accepts a queued, stopped or published issue and refuses a running,
   done or skipped one.

6. **Correction-cycle cap.** Follow the caps `delegate`
   [step 6](../delegate/SKILL.md#6-collect-the-report) (at most two
   corrections per worker session) and `issue-pipeline`
   [step 5](../issue-pipeline/SKILL.md#5-fix-cycles-and-escalation) (at most
   two fix cycles per issue). Factory adds no further cycles and a takeover or
   resume does not reset them: continue the issue's existing task state and,
   once a cap is reached, stop the issue as `blocked` with a resume condition
   that asks the user rather than starting another cycle.

## Takeover and resume

When you start as supervisor for an existing batch (a new conductor session
continuing earlier work):

1. Read the state with `batch_state.py show` and `batch_state.py missing`
   (each with `--repo <owner>/<repo> --batch <batch>`).
2. Record the takeover before making other batch transitions, with your own
   conversation id:

   ```sh
   python3 "<kit>/scripts/batch_state.py" takeover --repo <owner>/<repo> \
     --batch <batch> --session <your conversation_id> \
     --note "<why this session now supervises>"
   ```

   `takeover` refuses the same session that is already supervisor. Takeover
   preserves every active `build` and `validation` slot claim with its
   original holder. Inspect `slots` and `slot_history`; release a slot only
   by its recorded rule (never by age): `build` after runtime or report
   evidence the command exited, `validation` only with `--operator-confirmed`
   after a takeover, or ask the user. If the old supervisor may still be
   dispatching, stop and ask.
3. Reconcile the whole queue and PR states per
   [resume](references/resume.md#takeover-and-reconciliation): record `gh`
   PR state with `batch_state.py pr-state`, compare heads, finish `running`
   issues from their existing task state, release or keep slots by their
   rules, resume only stopped issues whose recorded condition is met
   (`batch_state.py resume --repo <owner>/<repo> --batch <batch> --issue
   <N>`), and keep queued issues queued. Never re-`init` or silently reset a
   status or slot; an issue with no recorded resume condition or an ambiguous
   worktree or claim state stops and asks the user.

## Ready-to-merge and retrospective

- Use [ready-to-merge](references/ready-to-merge.md) for the five-condition
  gate, the manifest `readiness` conditions and evidence recording. Evaluate
  with `batch_state.py ready --repo <owner>/<repo> --batch <batch> --issue <N>
  --head <published-head-sha>`; it exits 1 and lists gaps when PR state or required evidence is missing or failing.
  Task publication, review, check and validation evidence still come from
  `task_state.py missing`/`show` as `issue-pipeline` defines them. Any check
  command the gate runs that `claims.build` covers needs the `build` slot and
  a `build-grant` for its exact run command, and is released only after exit.
- When the user asks for metrics or the batch is complete, compute dwell,
  verdict and cost metrics with
  [retrospective](references/retrospective.md); it reports conductor and
  worker tokens and cost per model for each task and the batch.

## Handoff

Before reporting the handoff, record the supervisor session's own usage:
call `sys_session_get_info(session_id=<your conversation_id>,
include_usage=true)` and pipe its JSON (or its `usage` object) to
`batch_state.py usage --input -`:

```sh
python3 "<kit>/scripts/batch_state.py" usage --repo <owner>/<repo> \
  --batch <batch> --input - <<'EOF'
<sys_session_get_info JSON or its usage object>
EOF
```

It records the session total (session plus its sub-agents) and per-model
tokens and cost, splitting the conductor's share from the claimed issues'
task run records where possible and naming any field it cannot split
([queue](references/queue.md#usage)). `batch_state.py usage` reads task state
under `<kit>/state/tasks` by default. Record it again at a later handoff;
`show` exposes the latest.

At the end of a turn, batch or stop, report in plan order for every issue:
its status, task name and task state path, PR URL and published head if any,
review/check/validation outcomes, ready-to-merge evidence, qualifiers and
remaining gaps, the decision packet and resume condition for each stopped
issue, and the skip reason for skipped issues. Report the recorded pairs and
child cap, any held `build` or `validation` slot, the batch state path, the
`batch_state.py missing` gaps, and any unresolved decisions. Report worker
turns per `delegate`. Merge only a PR whose ready-to-merge gate passed, as
[ready-to-merge](references/ready-to-merge.md#merging) describes; comment
and push only as the repo's `AGENTS.md` authorization allows; close nothing
unasked. Leave worktrees as `issue-pipeline` leaves them.

## Where this stops and asks

- Batch intake choices are ambiguous or missing; the manifest `repo` and the
  checkout's `origin` disagree or neither resolves; the batch state already
  exists and takeover/resume is unclear; the user asks to pair issues after
  intake recorded a different plan.
- The manifest's `preflight` fails or is not reported before live validation;
  the active `gh` login is not the manifest's `publish.account`.
- A base sync fails or leaves a conflict: report it and ask instead of
  rewriting commits or continuing on a stale base. An issue depending on or
  overlapping an unmerged batch PR is stopped `blocked` with a resume
  condition naming that PR; if that PR closed unmerged, ask.
- A covered command is refused a build-claim grant in its grantable form or
  cannot be restated in it, a worker ran a covered
  command without one, the build or validation
  slot is held and cannot be released under its rule, or a paired claim is
  refused because the pair was not recorded at intake.
- An issue's manifest field needed by `issue-pipeline` has no default or
  procedure; a worker reports `BLOCKED` from missing access, a denied action
  or an unresolved design choice.
- The correction/fix-cycle cap is reached; a validation fails or is degraded;
  the repo's grants do not cover an action or publication.
- The ready-to-merge gate lacks evidence or has a failing/pending condition;
  PR state is closed unmerged or its head moved; a required resume condition
  is absent or ambiguous.
- Any batch state command refuses a transition. Report the refusal and ask;
  never work around a denial, missing grant, missing field, held slot or
  missing resume condition by guessing or widening scope.
