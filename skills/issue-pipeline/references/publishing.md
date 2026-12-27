# Publishing the reviewed tree

The [issue-pipeline hub](../SKILL.md) points here for publication. Only the
conductor publishes. Workers never commit, push or open a PR unless their
packet explicitly grants a commit; by default they hand off uncommitted
edits.

## Preconditions

Do not publish until all of these hold:

1. The manifest resolves the repo's `phases.publish` procedure (or the user
   accepted publishing without one) and the commit prefix:
   `dev_environment.command_prefix`, or plain `git commit` when a v2
   manifest omits `dev_environment` (the schema's default). A v1 manifest
   says nothing about it: ask.
2. The critic approved the reviewed tree at the reviewed head, and every
   blocking finding from earlier cycles is resolved.
3. The manifest's `check` passed at that tree, and required validation
   passed (or the user accepted its absence in writing).
4. The user's request covers publication (commit, push of the task branch,
   PR) under the target repo's rules: its `AGENTS.md`, reached through the
   manifest's `grants` pointer, and the procedures that `AGENTS.md` or the
   phase procedures delegate that authority to (for example, a repo's
   issue-resolution procedure may state that a request to resolve an issue
   authorizes the push and PR). Read them at the base commit; do not infer
   authority the text does not give. A request only to inspect or take a
   look does not cover publication. When it is unclear whether the request
   covers it, stop and ask. Post comments only as those rules allow, and
   merge only as [Merging](#merging) describes.
5. Every new file in the reviewed diff is tracked (`git add -N` at least);
   no stray untracked file is in the worktree.

Record the repo commit the `publish` procedure was read at with
`task_state procedure`.

## Commit in the repo's dev environment

Stage only the reviewed paths, then commit from the worktree with the
manifest's `dev_environment.command_prefix`, the message on stdin (you
cannot write a message file):

```sh
(cd <worktree> && <command_prefix> git commit -F - <<'EOF'
<area>: <subject>

<body>
EOF
)
```

Quote the heredoc delimiter (`<<'EOF'`) so the shell expands nothing in
the message, and choose a delimiter that does not occur in it. The prefix
runs `git` with the same stdin; if a prefix does not pass stdin through
(the commit fails with an empty message), stop and ask rather than
writing a file.

The prefix from the manifest prepares the fresh worktree's environment
(for example, materialises ignored hook configuration): never skip it, set a
hook-bypass variable, use `git stash`, amend, rebase or reset a published
commit, or commit with plain `git commit` when the manifest names a prefix.
Follow the repo's `phases.publish` procedure for the message and PII rules,
read from the procedure worktree at the base commit
([hub step 2.3](../SKILL.md#2-worktree-and-procedures)), not from the
changed tree.

### Dev-environment hook rewrites

`dev_environment.command_prefix` is never skipped. Entering that environment
can run a hook installer (for example, a dev shell's git-hooks.nix hook) that
rewrites the **shared** git hooks directory resolved from the checkout —
normally `<checkout>/.git/hooks/`, even when the commit runs in a linked task
worktree — or `core.hooksPath` when it is set. It can also point the base
checkout's hooks at the worktree's hook configuration. That rewrite is an
accepted side effect of the manifest prefix; the conductor reports it and
never reverts it or edits the shared hooks itself.

Up to and including the commit, the conductor itself runs the prefix in
exactly two steps, each a command in a worktree rather than code it writes: the
[warm-up](#warm-up-each-fresh-worktree) of each fresh worktree before a
worker runs in it, and the [commit](#around-the-commit). It hashes the
shared hooks directory immediately before and after each. The hash recipe
is read-only, resolves the directory from the linked worktree and respects
`core.hooksPath`, and prints to stdout: never write its output to a file.
A missing or empty hooks directory still exits 0:

```sh
cd <worktree> &&
hooks="$(git rev-parse --path-format=absolute --git-path hooks)" &&
if [ -d "$hooks" ]; then
  printf 'hooks-dir: %s\n' "$hooks" &&
  find "$hooks" -mindepth 1 -maxdepth 1 -type f -print0 |
    LC_ALL=C sort -z | xargs -0 -r sha256sum --
else
  printf 'hooks-dir-missing: %s\n' "$hooks"
fi
```

Compare the before and after stdout listings of a step and record the
outcome in task state right away, unchanged ones too, with
[`task_state hooks`](state.md#hooks): `--unchanged` when they match, or one
`--changed <path>` per hook path whose hash changed, appeared or
disappeared:

```sh
python3 "<kit>/scripts/task_state.py" hooks --repo <owner>/<repo> \
  --task <task> --step warm-up|commit --worktree .worktrees/<name> \
  --unchanged
```

The [warm-up helper](#warm-up-each-fresh-worktree) runs this recipe and
records its outcome itself; the commit step records with the command above.

Task state is the record: the final report and PR body's hooks field (see
[After publication](#after-publication) and [Open the PR](#open-the-pr))
are built from `task_state show`'s `hooks` list, so a conductor that
resumes the task reports what an earlier one saw. A rewrite by either step
is reported as `changed (<paths>)`, not reverted, and does not undo the
step.

#### Warm up each fresh worktree

When the manifest has `dev_environment.command_prefix`, a worker can enter
the dev environment (for example, the check runs under the prefix when
`apply_to_check` is `true`), and the first entry in a fresh worktree is the
one likely to rewrite the shared hooks. So the conductor makes that first
entry itself, before the first send to a worker in each worktree it creates
for the task: the task worktree
([hub step 2.5](../SKILL.md#2-worktree-and-procedures)), before the
implement packet, and each review and validate worktree, before that
worker's packet, by `pipeline.py task-prep`, `review-prep` or
`validate-prep` (or `pipeline.py warm-up` for an existing worktree). In
that worktree they:

1. Run the hash recipe (before).
2. Enter the dev environment once and leave it:
   `(cd <worktree> && <command_prefix> true)`.
   A non-zero exit is a broken dev environment: stop and report the exact
   command and its output as a blocker; do not dispatch into that worktree.
3. Run the hash recipe again (after), compare, and record the outcome
   (`--step warm-up --worktree <worktree>`). A change is the accepted side
   effect: record and report it as above, never revert it.
4. Only then take `delegate`'s
   [base-checkout snapshot](../../delegate/SKILL.md#5-dispatch) for the
   worker, so it already holds the warmed-up hooks. A hooks change during a
   worker turn after the warm-up still fails that turn, as the base-checkout
   check says.

#### Around the commit

Run the hash recipe immediately before the commit and again after it.

After the commit:

- `git -C <worktree> status --porcelain=v1 --untracked-files=all` must be
  clean; a pre-commit hook that modifies files changes the tree, so stop,
  re-snapshot, review and validate the new tree before publishing.
- Compare the before/after [shared hooks hash](#dev-environment-hook-rewrites)
  and record the outcome (`--step commit --worktree <worktree>`); report any
  change as `changed (<paths>)`, do not revert it.
- Record the final head and its tree:
  `task_state head --sha <sha> --tree <tree>`.
- The committed tree must equal the reviewed tree. If not, stop and report.

## Base freshness

Before the final review, final checks and any live validation, the task
branch contains a freshly fetched `origin/<default>`, synced with
`pipeline.py base-sync`
([base freshness](../SKILL.md#base-freshness)). Published commits are never
amended, rebased, reset or force-pushed: a task branch with no commits beyond
its base fast-forwards, and one with commits merges `origin/<default>` as a
new merge commit. Evidence from before a sync that updated the tree
(snapshots, checks, risk route, review, validation) is not reused for the new
tree; rerun it, and stop and ask on a conflict rather than rewriting commits.
A no-op sync (`updated: false`) does not stale evidence. `task_state.py
missing` requires a base sync before the final review, and review, check and
validation evidence after the latest sync that updated the tree.

## Check the SSH channel

Before the first `git fetch` when `origin` is an SSH remote on
`github.com` ([hub step 2.1](../SKILL.md#2-worktree-and-procedures)), and
before **any** push, check that an operator-opened SSH master to GitHub is
live:

```sh
ssh -o BatchMode=yes -O check git@github.com
```

Inspect the exit status. If it is non-zero (no master open), stop and ask
the operator to open one in their terminal. Never fall back to another key,
another SSH option, HTTPS/token transport, another host or another
approach. Do not retry a denied or failed fetch or push some other way.

## Push

Push the non-default task branch, foreground, no force:

```sh
git -C <worktree> push origin HEAD:refs/heads/<branch>
```

Check the exit status. A failed push stops publication; report the exact
command and error and ask.

## Open the PR

Only after the push succeeds, create the PR:

```sh
gh pr create --repo <owner>/<repo> --base <default-branch> \
  --head <branch> --title '<title>' --body-file - <<'EOF'
Closes #<N>.
...
EOF
```

The body goes in on stdin with a quoted heredoc, for the same reasons as
the commit message. It follows `phases.publish`; at minimum it names
`Closes #<N>.`, what changed, design calls made, what is out of scope,
validation commands and outcomes (including failed, skipped and deferred
checks), and remaining limits. It also carries the run evidence, so the
PR reports how the change was made:

- **Escalations**: each `from -> to` with its trigger, or "none".
- **Run records**: every worker session's `AGENT-KIT-RUN` block verbatim
  (implementer, critic and validate sessions), for example in a collapsed
  `<details>` section, followed by the task state path in the form
  `<agent-kit>/state/tasks/<owner>/<repo>/<task>/`. Check each block
  against the repo's PII rules first; where a field would break them (for
  example an absolute home-directory path), replace only that field's
  value with a neutral form (a path relative to the checkout) and say so.
  Never drop the resolved models, mismatches, corrections or escalations.
- **Dev-environment hooks**: built from `task_state show`'s `hooks`
  records of the [warm-ups](#warm-up-each-fresh-worktree) and the
  [commit](#around-the-commit). `none` when the commit and every warm-up
  that ran have an `unchanged` record; otherwise `changed (<paths>)` for
  each step recorded as changed, naming the step (warm-up of which
  worktree, or commit). A step that ran with no record (for example the
  commit after a takeover) is `not recorded`, never `none`. Report a
  rewrite without reverting it.
- **Backup verification**: when `task_state show`'s latest `risk` has
  `backup: true`, include a `## Backup verification` section in the body
  with the note `after merge, confirm a dry-run restore or snapshot
  listing`, and add the `backup-verification` label with
  `gh pr edit <pr-url> --repo <owner>/<repo> --add-label
  backup-verification` (or `--label backup-verification` on `gh pr
  create`). The factory ready-to-merge gate surfaces the note and checks the
  PR carries the label and note.

The draft body the critic privacy-scans includes the run records known at
review time; after review, add only the later `AGENT-KIT-RUN` blocks, the
validation outcome and the critic's non-blocking notes, each checked
against the PII rules. Check the active `gh` account and repository before
writing. If a PR
for the branch already exists on a rerun, verify it is open, same branch,
same base and same repo; otherwise stop and ask instead of creating a
duplicate.

## Verify by tree, not by SHA

A rebased or re-headed publication is valid when the published content is
the reviewed tree. Verify from GitHub:

```sh
gh pr view <pr> --repo <owner>/<repo> --json url,headRefOid,headRefName,baseRefName,state
gh api --hostname github.com repos/<owner>/<repo>/commits/<published-head> --jq .commit.tree.sha
git -C <worktree> rev-parse <reviewed-head>^{tree}
```

Compare the published head's `.commit.tree.sha` with the reviewed tree SHA.
They must be equal; the published head SHA may differ (for example after an
operator rebase). Do not require head SHAs to match and do not write to
GitHub to make them match.

Record the result:

```sh
python3 <kit>/scripts/task_state.py publish --repo <owner>/<repo> --task <task> \
  --pr <url> --published-head <sha> --published-tree <tree> \
  --reviewed-head <sha> --reviewed-tree <tree>
```

If the trees differ, do not report a successful publication: report the
mismatch, keep the worktree and ask. Never force-push, amend or revert to
change the published tree unasked.

## After publication

Delete nothing. Leave the worktree in place and report its path. Report the
PR URL, reviewed head/tree, published head/tree and whether they match,
shared-hook changes from the warm-ups and the commit as the PR body's
hooks field gives them (from task state), the checks and validation
evidence, review verdicts, the risk route result and its backup
verification note when `backup` is true, remaining limits and any
conditions the repo requires before merge (CI, generated files, affected
Linux checks, pending live validation). Publication itself merges nothing.

## Merging

The conductor may merge the task's PR with `gh pr merge <pr-url> --repo
<owner>/<repo>` (the repo's merge method) when the user asks it to, or, in a
factory batch, once the ready-to-merge gate has passed for the PR
([ready-to-merge](../../factory/references/ready-to-merge.md#merging)),
unless the repo's rules forbid agent merges. The conductor's `outward_gate`
guardrail asks the user before the merge runs; that approval is the user's
approval. Never merge a PR whose ready-to-merge gate is pending or failing
or whose head differs from the verified published head, never bypass branch
protection (no `--admin`), and never push to the default branch. Report the
merge with the PR URL and merged head.
