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
   covers it, stop and ask. Never merge or post comments unasked.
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

After the commit:

- `git -C <worktree> status --porcelain=v1 --untracked-files=all` must be
  clean; a pre-commit hook that modifies files changes the tree, so stop,
  re-snapshot, review and validate the new tree before publishing.
- Record the final head and its tree:
  `task_state head --sha <sha> --tree <tree>`.
- The committed tree must equal the reviewed tree. If not, stop and report.

If the repo's publish procedure requires the branch to contain freshly
fetched `origin/<default>`, do that before review, checks and validation
(the affected review, check and validation evidence must be for the final
tree). Never rewrite a commit that is already published.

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
PR URL, reviewed head/tree, published head/tree and whether they match, the
checks and validation evidence, review verdicts, remaining limits and any
conditions the repo requires before merge (CI, generated files, affected
Linux checks, pending live validation). Human merging is the default; the
pipeline never merges.
