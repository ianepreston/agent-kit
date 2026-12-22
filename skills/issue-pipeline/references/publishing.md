# Publishing the reviewed tree

The [issue-pipeline hub](../SKILL.md) points here for publication. Only the
conductor publishes. Workers never commit, push or open a PR unless their
packet explicitly grants a commit; by default they hand off uncommitted
edits.

## Preconditions

Do not publish until all of these hold:

1. The manifest resolves the repo's `phases.publish` procedure (or the user
   accepted publishing without one) and `dev_environment` (a v1 manifest
   with no answer: ask).
2. The critic approved the reviewed tree at the reviewed head, and every
   blocking finding from earlier cycles is resolved.
3. The manifest's `check` passed at that tree, and required validation
   passed (or the user accepted its absence in writing).
4. The user's request, read through the manifest's `grants` pointer in the
   repo's `AGENTS.md`, covers knocking out a commit, pushing the branch and
   opening a PR. A request only to inspect or take a look does not. Not
   covered: stop and ask. Never merge or post comments unasked.
5. Every new file in the reviewed diff is tracked (`git add -N` at least);
   no stray untracked file is in the worktree.

Record the repo commit the `publish` procedure was read at with
`task_state procedure`.

## Commit in the repo's dev environment

Stage only the reviewed paths, then commit from the worktree with the
manifest's `dev_environment.command_prefix`:

```sh
(cd <worktree> && <command_prefix> git commit -F <message-file>)
```

The prefix from the manifest prepares the fresh worktree's environment
(for example, materialises ignored hook configuration): never skip it, set a
hook-bypass variable, use `git stash`, amend, rebase or reset a published
commit, or commit with plain `git commit` when the manifest names a prefix.
Follow the repo's `phases.publish` procedure for the message and PII rules.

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

## Check the push channel, then push

Before **any** push, check that an operator-opened SSH master to GitHub is
live:

```sh
ssh -o BatchMode=yes -O check git@github.com
```

Inspect the exit status. If it is non-zero (no master open), stop and ask
the operator to open one in their terminal. Never fall back to another key,
another SSH option, HTTPS/token transport, another host or another
approach. Do not retry a denied or failed push some other way.

Then push the non-default task branch, foreground, no force:

```sh
git -C <worktree> push origin HEAD:refs/heads/<branch>
```

Check the exit status. A failed push stops publication; report the exact
command and error and ask.

## Open the PR

Only after the push succeeds, create the PR:

```sh
gh pr create --repo <owner>/<repo> --base <default-branch> \
  --head <branch> --title <title> --body-file <body-file>
```

The body follows `phases.publish`; at minimum it names `Closes #<N>.`, what
changed, design calls made, what is out of scope, validation commands and
outcomes (including failed, skipped and deferred checks), and remaining
limits. Check the active `gh` account and repository before writing. If a PR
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
