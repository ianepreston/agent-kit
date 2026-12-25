# Ready-to-merge gate

The [factory hub](../SKILL.md) points here for the gate that runs after
`issue-pipeline` publishes a PR and again on takeover reconciliation. The gate
itself merges nothing: it decides whether an issue may move from `published`
to `done` and what conditions remain before a merge. A passed gate is what
lets the conductor merge the PR (see [Merging](#merging)).

Conditions and evidence are per head SHA. Evidence recorded at one head does
not satisfy another; when the PR head moves, the old evidence is stale.

## The five conditions

All five must hold at the published head before the issue is marked `done`.

1. **PR open at the published head.** Read the PR from GitHub and record it
   with `batch_state.py pr-state`:

   ```sh
   gh pr view <pr-url-or-branch> --repo <owner>/<repo> \
     --json url,state,headRefOid,mergeStateStatus
   python3 "<kit>/scripts/batch_state.py" pr-state --repo <owner>/<repo> \
     --batch <batch> --issue <N> \
     --pr <url> --state open --head <headRefOid>
   ```

   The latest `pr-state` must be `open` with the head equal to the issue's
   recorded published head. A moved head or a closed PR stops the gate; follow
   [resume](resume.md#takeover-and-reconciliation) (stop the issue with a
   resume condition or record `done` if merged). Resuming an issue stopped
   while `published` returns it to `published` and to this gate.

2. **Required CI checks green at that head.** Read the checks for that head
   from GitHub (`gh pr checks` or `gh api` status/check runs). Every required
   check at the published head must have passed; a pending, missing or failed
   required check fails the condition. Only when GitHub reports no CI checks
   are configured, and the user confirms that, may you record a `pass` with a
   qualifier saying so; never assume green from an empty or unread result.
   Record the result with evidence condition `ci`:

   ```sh
   python3 "<kit>/scripts/batch_state.py" evidence --repo <owner>/<repo> \
     --batch <batch> --issue <N> \
     --head <published-head> --condition ci --status pass|fail \
     --detail "<checks read and their conclusions>" [--qualifier "<note>"]
   ```

3. **Generated files current.** Read `readiness.generators` from the repo
   manifest ([schema](../../delegate/references/manifest.md)). If it lists
   generator commands, run each exact command in a throwaway detached worktree
   at the published head (create it under `<checkout>/.worktrees/<task>-ready-<n>`,
   remove it after per `delegate` step 8, and never commit or revert its
   output). All generator commands must exit 0 and leave
   `git status --porcelain=v1 --untracked-files=all` clean. A nonzero exit or a
   diff fails the condition and is reported, not fixed in the gate. If
   `readiness` is absent or declares no `generators`, record `pass` with a
   qualifier that no generator commands are declared. Record condition
   `generated` with the commands and result in `--detail`.

4. **Affected checks pass.** Apply the manifest's `readiness.affected_checks`
   rule to the diff from the base to the published head to select the checks a
   diff affects, and run those check commands at the published head worktree
   (each in the foreground, recording its real exit status). All must exit 0.
   Any selected command covered by the manifest's `claims.build` runs under
   the batch's one `build` slot: claim it for the issue, obtain
   `batch_state.py build-grant` for that exact run command, and release it only
   after exit per [build claim](build-claim.md). If the manifest declares no
   `readiness.affected_checks` rule, the manifest
   `check` at the reviewed tree is the check; record that absence as a
   qualifier. Record condition `affected` with the selected commands and exit
   statuses in `--detail`:

   ```sh
   python3 "<kit>/scripts/batch_state.py" evidence --repo <owner>/<repo> \
     --batch <batch> --issue <N> \
     --head <published-head> --condition affected --status pass|fail \
     --detail "<selected checks and exit statuses>" [--qualifier "<rule/absence>"]
   ```

5. **Publication, review and validation evidence cover the reviewed tree.**
   Check the issue's task state, not just batch state:

   ```sh
   python3 "<kit>/scripts/task_state.py" missing --repo <owner>/<repo> --task <task>
   python3 "<kit>/scripts/task_state.py" show --repo <owner>/<repo> --task <task>
   ```

   `missing` must exit 0 (complete) and `show` must record a publication with
   `tree_match: true` whose reviewed tree equals the final head tree. Review
   approval must cover the reviewed head, the manifest check must have passed
   at that tree, and required validation must have passed: a worker validate
   check with exit 0 or an `operator-validation` record with exit 0 (role
   `operator`, command, head; see
   [task state](../../issue-pipeline/references/state.md#operator-validation)).
   A missing or failed publication/review/check/validation condition keeps the
   issue `published`; record or ask for the missing evidence rather than
   waiving it.

   If `show`'s latest `risk` has `backup: true`, also verify the PR carries
   the `backup-verification` label and the verification note `after merge,
   confirm a dry-run restore or snapshot listing` in its body. A missing
   label or note keeps the issue `published` until fixed; report the
   post-merge verification in the gate report and handoff rather than treating
   it as pre-merge evidence.

## Evaluate and record

The batch-side conditions (1-4, with `pr-state` and evidence at the published
head) are evaluated by:

```sh
python3 "<kit>/scripts/batch_state.py" ready --repo <owner>/<repo> \
  --batch <batch> --issue <N> \
  --head <published-head>
```

It exits 0 only when the PR is open at that head and the required evidence
conditions (`ci`, `generated`, `affected` by default; `--require` names custom
or repo-specific conditions) exist with the latest status `pass`. A missing
condition, a `fail` or a moved/closed PR makes it exit 1 and list each gap.
Qualifiers are reported with the evidence but never satisfy a missing or
failed condition. It also reads the issue's task state under the sibling
`tasks` root (or `--tasks-root`) and reports the latest `risk` result plus
`backup`, `labels` (`backup-verification` when backup is true) and
`verification` (the post-merge note), so the gate report and handoff surface
them.

**Refusal.** If `ready` exits 1, or condition 5 fails, the issue is not
ready-to-merge: do not mark it `done`. Keep `published`, record the failing or
missing evidence, and report the gaps and remaining conditions in the handoff
(or stop the issue with a resume condition when it needs a user decision or
operator action). A task lacking CI or generated-file evidence required by the
manifest's `readiness` is refused until that evidence is recorded as `pass` at
the published head.

When all five conditions hold, mark the issue complete:

```sh
python3 "<kit>/scripts/batch_state.py" done --repo <owner>/<repo> \
  --batch <batch> --issue <N> \
  --note "ready-to-merge gate passed"
```

Report the PR URL, reviewed/published head and tree, each condition with its
evidence and qualifier, validation outcome, the risk route result and any
backup verification remaining after merge, and any remaining limits.

## Merging

Once the gate has passed for a PR at its published head, the conductor may
merge that PR, under the repo's `AGENTS.md` authorization (a repo whose rules
forbid agent merges keeps the merge with the user). Merge it with
`gh pr merge <pr-url> --repo <owner>/<repo>` and the merge method the repo
uses. The conductor's `outward_gate` guardrail asks the user before the
merge runs; that approval is the user's approval, and a refused prompt leaves
the PR open for the user. Never merge a PR whose gate is pending or failing
or whose head has moved since the gate ran, and never bypass branch
protection (no `--admin`). After the merge, read the PR from GitHub and
record its state:

```sh
gh pr view <pr-url> --repo <owner>/<repo> --json state,headRefOid
python3 "<kit>/scripts/batch_state.py" pr-state --repo <owner>/<repo> \
  --batch <batch> --issue <N> \
  --pr <url> --state merged --head <headRefOid>
```

Report the merge (PR URL, merged head) in the handoff.
