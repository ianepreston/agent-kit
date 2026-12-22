---
name: issue-pipeline
description: Take one GitHub issue in the target repo from intake to an open PR: freeze the issue text and design-changing comments, make a worktree off origin/<default>, dispatch builder on the repo's implement phase, record the repo's check, review cross-vendor with a critic, handle fix cycles and escalation to builder-strong, run the validate phase under the repo's grant, publish and verify the published tree. Use when asked to implement or resolve one GitHub issue end to end; not for a single review, exploration or bounded change (delegate) or a batch (factory).
---

# issue-pipeline: one issue to an open PR

One issue, one PR. You (the conductor) intake the issue, prepare its
worktree, dispatch the repo's phases to workers, record state, and publish.
You write no code; workers never commit, push or open a PR. Reuse
[`delegate`](../delegate/SKILL.md) for choosing workers, packets, dispatch,
waiting, report collection, run records and per-turn reporting; this skill
adds the issue-to-PR flow, checks, escalation, validation, publication and
task state.

## Where you run

Your workspace must be the target repo's base checkout. If the task is
about another repo, stop and ask the user to start you in that repo's
checkout.

Read the target repo's `.agents/factory.yaml` manifest
([schema](../delegate/references/manifest.md)) and `AGENTS.md`. `delegate`
and this skill use the manifest's `agents_md`, `grants` pointer and
`phases`; this skill also needs `check`, `dev_environment`,
`validation_host` and `phases.publish`. A version 1 manifest still works
for `delegate`; ask the user for any v2 field this skill needs that it
lacks instead of guessing.

Your prompt names the agent-kit checkout path (`Agent-kit checkout: ...`).
Call it `<kit>`. Record task state only by running
`python3 "<kit>/scripts/task_state.py"` from your shell: your file-writing
tools are denied, and the script writes under
`<kit>/state/tasks/<owner>-<repo>/<task>/` outside the target repo and
worktree. The CLI and layout are in [task state](references/state.md).

## Dispatch budget

The conductor's `spawn_bounds` guardrail allows at most three dispatches per
turn (`sys_session_create` or `sys_session_send`); a sub-agent completion
notice starts a new turn and resets the bound. Run one worker turn at a
time: creating and sending one worker uses two dispatches, leaving room for
at most one continuation or correction in that turn. After the worker's
turn ends, wait for the completion notice per `delegate`'s
[Wait for the turn](../delegate/SKILL.md#wait-for-the-turn) before the next
dispatch instead of launching another worker in the same turn. If the bound
refuses a dispatch, report the error and wait for the next completion notice
or ask the user; never work around it by launching another agent or doing
the worker's job yourself.

## 1. Intake

1. Resolve the issue's repo `<owner>/<repo>`, number and URL. Read the issue
   body and all comments:

   ```sh
   gh issue view <N> --repo <owner>/<repo> \
     --json number,title,body,comments,url,labels
   ```

   Read the comments too: the design is often renegotiated there. Note
   what the issue asks for, what it rules out (binding), open choices,
   linked issues/PRs, and whether the issue is stale or already satisfied
   (then report and stop; do not manufacture a diff). A request that is
   only to inspect ("take a look at #N") authorizes reading and reporting
   only: stop with the report; no implementation, worktree, publish or
   PR.
2. Freeze the issue text. Select the comments that change the design,
   scope or acceptance criteria; exclude discussion that does not. Assemble
   the title, body and each included comment (id, author, body verbatim)
   into one file outside the target repo and its worktree. Then record it:

   ```sh
   python3 "<kit>/scripts/task_state.py" init --repo <owner>/<repo> --task <task>
   python3 "<kit>/scripts/task_state.py" freeze-issue --repo <owner>/<repo> \
     --task <task> --input <frozen-file> --source <issue-url> --comment <id>...
   ```

   Give `<task>` a short stable name (for example `issue-<N>`). One
   `--comment` per included comment id (none if none). The command copies
   the file to the task state's `issue.md` and records its sha256 and the
   included ids. Use the frozen text, not a fresh issue fetch, as the
   acceptance criteria for the rest of the task. Include its state path
   and sha256 in every worker packet; quote it when short.
3. If the issue leaves a material design choice open that `AGENTS.md` and
   the repo's guides do not settle, ask the user before dispatch. If the
   user marked the task or issue `hard` at intake, start implementation on
   `builder-strong` and record that escalation (step 5).

## 2. Worktree and procedures

1. Refresh the base branch from the target checkout. Check the fetch's exit
   status every time; on failure stop and report it as a blocker (do not
   build on stale refs or switch transport yourself):

   ```sh
   git -C <checkout> fetch origin <default>
   git -C <checkout> rev-parse origin/<default>
   ```

   Determine `<default>` from `origin/HEAD` or `gh repo view`; do not guess.
2. Create the task worktree off `origin/<default>` under the checkout:

   ```sh
   git -C <checkout> worktree add .worktrees/<task> -b <branch> origin/<default>
   ```

   `<branch>` follows the repo's branch naming; never the default or a
   protected branch. Confirm the worktree root is the task worktree, the
   branch is checked out and HEAD is the freshly fetched base SHA. Never
   use the base checkout as the task worktree.

   Record the base:

   ```sh
   python3 "<kit>/scripts/task_state.py" base --repo <owner>/<repo> \
     --task <task> --branch <default> --sha <base-sha>
   ```
3. Resolve each phase's procedure from the manifest at the base commit
   (`implement`, `review`, `validate`, `publish`; `phases.<phase>`). Record
   its path and the target repo commit it was read at:

   ```sh
   python3 "<kit>/scripts/task_state.py" procedure --repo <owner>/<repo> \
     --task <task> --phase <phase> --path <path> --repo-commit <base-sha>
   ```

   Read the repo's `agents_md` and the `grants` pointer at the base commit.
   A missing phase or missing field: ask the user, do not guess.

## 3. Implement

1. Choose the implementer from the roster (`delegate`
   [Choose the worker](../delegate/SKILL.md#choose-the-worker)): `builder`,
   or `builder-strong` when the task was marked `hard` or after an
   escalation. Use `purpose: implement` on every dispatch.
2. Write the implement packet per
   [`delegate` step 4](../delegate/SKILL.md#write-the-packet): worktree
   path relative and absolute, branch, base SHA, frozen acceptance
   criteria (path + sha256, and text when short), permitted files or
   scope boundaries, the repo `implement` procedure path, and the git
   policy: edits stay uncommitted; no commit, push, PR or issue comment
   (workers never publish). Add the exact check command:
   `timeout <timeout> <command>` from the manifest's `check`, prefixed by
   `dev_environment.command_prefix` when `dev_environment.apply_to_check`
   is true. Say that the check must run in the worktree in the foreground and
   be reported in `checks:` with its real exit status. State the required
   output: the worker's report body and `FACTORY-REPORT` block per
   [the report contract](../delegate/references/report.md).
3. Dispatch, wait and collect per `delegate`:
   [Dispatch](../delegate/SKILL.md#dispatch),
   [Wait for the turn](../delegate/SKILL.md#wait-for-the-turn),
   [Collect the report](../delegate/SKILL.md#collect-the-report), and
   [Record what it ran on](../delegate/SKILL.md#record-what-it-ran-on).
   Do not restate or bypass `delegate`'s wait rule.
4. Build the turn's `AGENT-KIT-RUN` block per `delegate` step 7 (its
   `resolved` line comes from `sys_session_get_info`, not the tier file),
   record it in task state, and record each escalation before dispatch:

   ```sh
   python3 "<kit>/scripts/task_state.py" run --repo <owner>/<repo> \
     --task <task> --input <run-record-file or ->
   python3 "<kit>/scripts/task_state.py" escalation --repo <owner>/<repo> \
     --task <task> --from builder --to builder-strong --trigger <trigger>
   ```

   `run` validates all `AGENT-KIT-RUN` fields and that `resolved` gives
   harness, model and effort (`sys_session_get_info`, not the tier file).
5. If the report is missing or incomplete, follow `delegate` step 6 (one
   continuation on the same child, only after
   [Wait for the turn](../delegate/SKILL.md#wait-for-the-turn)). If
   `verdict: BLOCKED` names a packet mistake, fix the packet on the same
   child per `delegate`; if it names an unresolved design choice, missing
   access or a denied command, stop and ask the user with the exact
   command and blocker; never work around a denial.

### Checks

The `builder` runs the manifest's check command, not you: it has the
worktree, can fix a failure in the same turn, and reports each command's
real exit status; you are the read-only conductor and would add only a
second long run. The packet still names the exact command and timeout.
Record every check in every worker report (and any check you run, such as
`git diff --check`) as it is collected:

```sh
python3 "<kit>/scripts/task_state.py" check --repo <owner>/<repo> \
  --task <task> --phase implement --command '<command>' --exit <n> \
  [--timeout <s>] [--agent <role>] [--head <sha>]
```

A nonzero exit or timeout (124) is a failed check. A check line reported as
`deferred` is not a pass. A failed check blocks review: go to step 5. If
the manifest check is missing from the implementer's report, ask the same
child once for it per `delegate`; if still missing, stop and ask.

## 4. Review

1. Snapshot the uncommitted edits into a reviewable commit with the repo's
   review procedure recipe or the recipe in
   [review](references/review.md#snapshot-the-uncommitted-work); note the
   snapshot head SHA and its tree.
2. Choose the critic whose vendor differs from **every** vendor that has
   implemented the change so far (after an escalation to `builder-strong`,
   both implementer vendors count). Use the roster rows; if a run record
   reports a model/harness `mismatch`, its vendor is not established, so
   stop and ask instead of risking same-vendor review. No differing row:
   stop and ask. Never review same-vendor.
3. Write the review packet per
   [`delegate` step 4](../delegate/SKILL.md#write-the-packet) and
   [review](references/review.md#packet): the repo `review` procedure path,
   worktree, base SHA, snapshot head SHA and tree, frozen acceptance
   criteria path + sha256, the acceptance bar (criteria plus correctness,
   security or data-loss defects reachable in normal use), the draft
   commit message and PR body for the privacy scan, and the required
   report. The review is read-only.
4. Dispatch the critic (`purpose: review`), wait, collect, record the run
   and any checks it reports (`--agent critic`). Check the run record
   against the roster; report any mismatch first.
5. Act on the `FACTORY-REPORT` verdict:
   - `APPROVE`: go to step 6 (validation). Carry non-blocking notes into
     the PR body or final report.
   - `BLOCKED`: a packet mistake is fixed on the same critic per `delegate`
     step 6; missing access or an unresolved choice: ask the user.
   - `REQUEST_CHANGES`: any blocking finding starts a fix cycle (step 5).
     The next review cycle is a delta review per
     [review](references/review.md#verdict-and-fix-cycles).

## 5. Fix cycles and escalation

Start on `builder`. Escalate the implementer to `builder-strong`, in a
**new** session, and record the escalation with its trigger
(`task_state escalation --from builder --to builder-strong --trigger …`),
on the first of:

- the manifest check still failing after the builder's own fix attempt in
  its implement turn (`check-failing`);
- a blocking critic finding (`blocking-finding`);
- a second fix cycle is needed on the worker's own output
  (`second-fix-cycle`);
- the user marked the task `hard` at intake (`hard-at-intake`) — this
  starts on `builder-strong`.

If already on `builder-strong`, stay on it: there is no further escalation
target, so make no new escalation record; the earlier escalation and its
trigger stay recorded.

For each fix turn (check failure or blocking findings):

1. Write a packet with the same worktree, base SHA, frozen criteria,
   acceptance bar and implement procedure path, plus the exact failing
   check command/output or the critic's blocking findings with their
   `path:line` evidence. Do not ask the implementer to satisfy
   non-blocking notes. It leaves edits uncommitted.
2. Send it to the same implementer session when the worker is unchanged,
   or dispatch `builder-strong` in a new session on escalation; wait and
   collect per `delegate` `Wait for the turn` / `Collect the report`.
   Record the run and each check in task state; record the escalation.
3. Re-snapshot, rerun the manifest check in the worker, then review again
   (delta review from cycle 2). Record checks before relying on them.

At most **two** fix cycles per task. After the second fix turn and review,
if a check is still failing or a blocking finding remains, stop and ask
the user (report the findings and checks); do not propose or start a third
cycle unless the user asks. Never loop on a failing check or a blocking
finding.

## 6. Validate

There is no validator role. Dispatch the repo's `validate` phase to the
`builder` worker row in a new session (`purpose: validate`): it has the
worktree and shell, while the critic and scout are read-only report-only.
The worker follows the repo `validate` procedure path; it does not edit
the repo and reports `DONE` or `BLOCKED` plus its `FACTORY-REPORT`.

1. Resolve `phases.validate` and `validation_host` from the manifest, and
   read the repo's `grants` pointer at the base commit. A v1 manifest or
   missing field: ask the user. If the change needs no live host (the
   validate procedure says so), local validation may run without host
   authority; if it activates or deploys to `validation_host`, the user's
   request must cover that deployment and non-destructive validation under
   the repo's grants (for example, an `AGENTS.md` grant that asking to
   resolve an issue authorizes deploying to the dev host with no per-switch
   confirmation). If the grant covers the request, dispatch automatically
   with no per-switch confirmation. Anything it does not cover — another
   host, a destructive step, a request only to take a look — stops and
   asks the user before dispatch. Never infer a grant; read the pointer.
2. Packet: worktree, base SHA, snapshot head SHA/tree, frozen criteria,
   `validate` procedure path, `validation_host`, and the scope of the
   user's grant read through `AGENTS.md` (the worker also reads
   `AGENTS.md`). Record the procedure path/repo commit if used. Dispatch,
   wait, collect, record the run and its checks/evidence. Do not let the
   worker publish or edit the repo.
3. If the validate worker reports `verdict: BLOCKED` (for example a
   guardrail such as `blast_radius` DENY refuses a deploy), record the
   run/checks, stop, and ask the user with the exact denied command and
   what they need to run. Never work around it: do not reword the command,
   retry with another worker, harness, key or transport, or run the denied
   action yourself. If the user runs it and reports the result, record it
   and continue only if it passed.
4. Any failed or degraded validation, host error and activation error stops
   the pipeline: report it and ask; do not retry, roll back or publish. A
   missing access preflight is reported with the operator action; ask.

## 7. Publish

Follow [publish](references/publishing.md). In short:

- Preconditions: critic approved the reviewed tree, checks pass at that
  tree, required validation passed, the user's request read through the
  manifest's `grants` pointer covers commit, push and PR, and the manifest
  resolves `dev_environment` and `phases.publish` (ask if v1/missing).
- Commit inside the repo's dev environment using
  `dev_environment.command_prefix` from the manifest, never a hardcoded
  command: `<command_prefix> git commit -F <message-file>` from the
  worktree. Stage only reviewed paths; no stash, amend, rebase or
  force-push. Record `head --sha <sha> --tree <tree>`; the committed tree
  must equal the reviewed tree.
- Before any push, run `ssh -o BatchMode=yes -O check git@github.com`. If
  it fails (no operator-opened master), stop and ask the operator to open
  one; never fall back to another key or transport. Then push the
  non-default branch and create the PR with `gh pr create` only when the
  request covers it and the push succeeded.
- Verify publication by comparing the published head's commit tree from
  GitHub (`gh api --hostname github.com repos/<owner>/<repo>/commits/<sha>
  --jq .commit.tree.sha`) with the reviewed tree, not by comparing SHAs.
  Record it with `task_state publish ...`; a tree mismatch is an unverified
  publication — report it and ask, do not claim done.
- Only the conductor publishes; workers never push or open PRs. Never
  merge, close, or comment unasked. Leave the worktree in place.

## 8. Report

Report each worker turn as `delegate` step 8 requires (its report,
`FACTORY-REPORT` verbatim, and the `AGENT-KIT-RUN` block). At the end give
the user: the task and PR URL (or where it stopped), reviewed head/tree and
published head/tree with the match result, checks with exit statuses,
review verdicts and models, validation outcome and limits, every escalation
with its trigger, remaining conditions (CI, generated files, affected
checks, deferred validation), the worktree path, and the task state path.
Run `task_state missing --repo <owner>/<repo> --task <task>` for a task
that reached a PR and report any missing Evaluability fields.

## Where this stops and asks

- The request is inspection only; or the issue is stale / already satisfied.
- The manifest is v1 or lacks a field this skill needs; a phase procedure
  is missing; the issue leaves a material choice open.
- A fetch, check, report or worker fails after its allowed continuation;
  a worker reports `BLOCKED` from missing access or a denied command.
- No critic row has a vendor differing from every implementer vendor, or a
  run record's `mismatch` leaves its vendor unknown.
- A check still fails or a blocking finding remains after the fix-cycle
  limit.
- The repo's `grants` pointer does not cover the validation host/action or
  publication (commit/push/PR); a guardrail denies a deploy or publish
  command.
- Validation fails or is degraded; host access or operator action is
  missing.
- The ControlMaster check before a push fails; push or PR creation is
  refused; publication tree verification mismatches.
- Any auth/budget/gateway failure or a missing report after the one
  continuation: report the error and ask; never treat it as no findings.

Never work around a denial, missing grant, missing master or missing field
by guessing, switching keys/transports/harnesses, or widening scope.
