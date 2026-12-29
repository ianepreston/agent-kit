# agent-kit

Generic role agents and orchestration skills, installed on an Omnigent
server. Repo-specific procedures stay in each repo; this kit only names a
phase and reads the repo's `AGENTS.md` and the procedure its manifest maps
that phase to.

Design and order of work: ianepreston/nixos#1491.

## Layout

- `agents/<role>/config.yaml` + `prompt.md`: one role. Model-independent:
  name, harness, model and effort are `${AK_*}` placeholders that `install`
  renders.
  - `conductor`: dispatches to the workers, publishes and merges a PR the
    user approves; writes no code (`read_only_os`, `blast_radius` DENY of
    catastrophic commands, `outward_gate` CEL ASK on merges, releases, repo
    deletion, creating or editing an issue (`gh issue create|edit` and the
    same through `gh api`), infra changes and recursive-force `rm`, purpose
    guard, `spawn_bounds`).
  - `builder`: implements one packet, leaves edits uncommitted
    (`worktree_guard`, `blast_radius` DENY); for a `validate` packet it
    runs the repo's validate procedure on a reviewed snapshot instead,
    editing nothing. It writes its report file in
    `.worktrees/<task>.inputs/<session>-report.md` with a prompt-scoped
    shell heredoc, its only write outside the worktree.
  - `critic`: report-only reviewer (`read_only_os`, `blast_radius` DENY),
    installed as `critic` on the default `review` tier and as `critic-strong`
    on `review-strong` for high-risk routes. For a packet marked as a `spec`
    review it judges an issue draft, identified by its sha256, instead of a
    change. Its prompt allows exactly one write, the report file under
    `.worktrees/<task>.inputs/`, via shell quoted heredoc; that one-path limit
    is enforced by the prompt, not by `read_only_os` (which denies
    file-writing tools and does not cover shell redirection).
  - `scout`: read-only explorer (`read_only_os`, `blast_radius` DENY). It
    does exactly the packet's question and reports every factual claim with
    a short verbatim excerpt and locator (`path:line` at the stated SHA, a
    command and its output, or a URL), inferences labelled as inference, and
    empty, missing or unreadable sources stated explicitly. When the
    manifest's optional `inspect` section grants a host (listed, allowed by
    repo authorization, named in the packet, and after the conductor's
    bounded non-interactive access check), it may run read-only host queries
    with timeouts and bounded output, no `sudo`, writes, restarts,
    activation, forwarding or secret reads, and reports host evidence
    (host, exact command, UTC time, query window, deployed revision and
    difference from the researched SHA). That read-only boundary is
    enforced by the prompt, not by policy. Its prompt
    allows exactly one write, the report file under
    `.worktrees/<task>.inputs/`, via shell quoted heredoc; that one-path
    limit is enforced by the prompt, not by `read_only_os` (which denies
    file-writing tools and does not cover shell redirection).
  - `specifier`: read-only author of one issue spec (`read_only_os`,
    `blast_radius` DENY). It writes the spec into its report file, its only
    write, enforced by its prompt as for `scout`. It stops with questions
    instead of settling a material choice.
  - Only the conductor sets `spawn: true`. Without it Omnigent registers no
    `sys_session_create`/`send`, so workers have no tool to delegate with.
- `agents/_shared/worker-guardrails.yaml`: canonical worker `tool_groups` and
  guardrail policy definitions, plus the policies each worker role receives
  (shared `blast_radius`, `read_only_os` for report-only roles and
  `worktree_guard` for `builder`). Each worker role config contains those
  entries; a role may add its own entries, and `scripts/render_roles.py
  --check` fails when a committed worker config is missing or differs from
  one.
- `tiers.env`: the only place a model id appears. A tier is
  `<TIER>_HARNESS`, `<TIER>_MODEL`, `<TIER>_EFFORT`, `<TIER>_VENDOR`. An
  agent is a role on a tier: `AGENT_<name>=<role>:<tier>`. For `claude-sdk`,
  `<TIER>_EFFORT` is rendered to `executor.reasoning_effort` and applied by
  the Claude Agent SDK. For `opencode-native`, OpenCode ignores
  `reasoning_effort`, so `install` appends the effort to the model as
  OpenCode's `#<variant>` suffix; `default` sends the plain model and is
  reported as `default` instead of an applied effort. The default
  `review` tier runs Claude Sonnet for `critic`; `review-strong` runs Claude
  Opus for `critic-strong` on high-risk routes. `builder-strong` is the
  builder role on a Claude tier, escalated to for a second fix cycle and the
  start tier for a task marked `hard` at intake; `builder-fallback` is the
  builder role on `build-fallback` (Kimi on OpenCode Go), used when a
  Claude-tier builder dispatch fails on the exhausted usage window.
  `critic-alt` is the critic on `review-alt` (Moonshot), for when the
  implementer shares the default critic's vendor; it is excluded for a
  Kimi-built change. `scout-strong` is the scout role on Claude Sonnet, for
  comparing designs or tracing behaviour across modules; `scout` is the
  default for lookups. `specifier` runs on the `spec` tier (Claude Opus), and
  `critic-alt` reviews its drafts.
- `skills/<name>/`: orchestration skills. `delegate` (one task, one worker),
  `issue-pipeline` (one GitHub issue end to end: intake, worktree, builder,
  checks, deterministic risk route and cross-vendor review, fix cycles,
  escalation to `builder-strong` or the quota fallback, validate, publish)
  `factory` (a bounded batch of issues looping over `issue-pipeline`,
  serial by default or with user-paired parallel issues, with one `build` and
  one `validation` slot across the batch) and `scope` (an idea or rough issue
  to a published issue: frozen request, scout research, user decisions,
  specifier draft, cross-vendor review, publication of the exact text the user
  approved) are bundled into the conductor
  through the symlinks `agents/conductor/skills/<name>`, so a candidate
  conductor carries its own copies.
- `skills/delegate/references/manifest.md`: schema version 2 of a repo's
  `.agents/factory.yaml`: phase procedures (including `publish` and the
  optional `scope`), the
  check command and timeout, the dev-environment prefix for commits,
  the validation host, a `grants` pointer into `AGENTS.md`, the optional
  `inspect` host-inspection procedure and host list for scouts, the optional
  `risk` routing rules for security and backup changes, and optional fields
  `readiness`, `repo`, `publish.account`, `labels.operator_required`,
  `preflight` and `claims.build` for `factory`. Version 1 manifests still
  work for `delegate`.
- `skills/issue-pipeline/references/`: publication rules and base freshness
  (`publishing.md`), risk routing, review packet and delta-review rules
  (`review.md`), and task state layout, CLI and prep helpers (`state.md`).
- `skills/factory/references/`: batch state, claims, slots, pairing, caps
  and queued stops for unmerged batch PR dependencies (`queue.md`), the
  `build` slot, covered-command grant and the build-claim
  section of every worker packet (`build-claim.md`),
  the serialized `validation` slot, current preflight and release rule
  (`validation.md`), statuses, decision packets, resume and PR-state reconcile
  (`resume.md`), the ready-to-merge gate and manifest `readiness` conditions
  (`ready-to-merge.md`), and the retrospective metrics recipe
  (`retrospective.md`) with conductor vs worker usage per task and batch.
- `install`: preflights every tier the selected agents use, then installs.
  For `opencode-native` it resolves a non-`default` effort into the model's
  `#<variant>` suffix and omits `reasoning_effort` for `default`; `claude-sdk`
  keeps the plain model and `reasoning_effort`. The rendered description,
  conductor roster and install log report the resolved model and applied
  effort (or `default`). It renders `${AK_KIT}` (this checkout's absolute
  path) into the conductor's prompt so the conductor can run
  `scripts/task_state.py` from any target repo. `--remove --suffix NAME` and
  `--list-suffixes` hand off to `scripts/uninstall.py` without preflighting
  or installing. `scripts/install_test.py` tests preflight, suffixed and
  `default` rendering and the roster with stubbed Omnigent, OpenCode and
  Claude commands.
- `scripts/uninstall.py`: removes a suffix's candidate agents, or lists
  installed suffixes and undeclared leftovers. `--remove --suffix NAME`
  matches only exact `<agent>-NAME` names for agents declared in `tiers.env`
  (an overlap such as `critic` + `strong-x` and `critic-strong` + `x` names
  the same agent), never removes a live unsuffixed agent, reports agents of
  the suffix whose role was removed from `tiers.env` without removing them,
  and reports a suffix with no installed agents. `--dry-run` prints names
  and ids and changes nothing. Without `--yes` it runs `omnigent agent
  remove <name>` with its confirmation prompt intact; `--yes` passes
  `--yes` to skip it. `--list-suffixes` prints each installed suffix with
  its agents and ids, marks a name that also reads as a shorter agent with a
  longer suffix as an alternate reading rather than a separate install, and
  lists installed agents not declared in `tiers.env`.
  `scripts/uninstall_test.py` tests it with the Omnigent CLI stubbed.
- `scripts/risk_route.py`: deterministic review-risk router. Reads the
  optional `risk:` section of the target repo's `.agents/factory.yaml` at the
  base commit, diffs base against snapshot, and prints JSON with `level`
  (`standard` or `high`), `backup`, matched rule names and matched path or
  keyword entries. Matches repo-relative globs, added and removed line
  keywords, renames and deletes on the old path too, binary files by path,
  and skips an optional `ignore:` list of generated-file globs. With no
  `risk:` section every change is `standard`. `scripts/risk_route_test.py`
  tests it.
- `scripts/task_state.py`: records issue-pipeline task state (frozen issue
  text and sha256 with `intake` or `freeze-issue` and `inputs`, base SHA,
  procedures (`procedure`/`procedures`), risk-route results
  (`risk`), checks with exit statuses,
  operator-run validation events with role `operator`, command, exit status,
  head SHA and optional note, base syncs (`base-sync` events with fetched
  base, previous/head commits, tree and whether updated), every dispatched
  worker session and its run record (including the
  `closed: yes|no (<reason>)` session-close outcome) and verdict with its
  optional `cause`
  (`boot-failure` for a worker that could not boot, `quota-exhausted` for an
  implementer turn that failed on the Claude usage window; from a report
  file with `run --from-report` or `record-turn`, optionally importing its
  `checks:` lines), escalations
  (also with `dispatch --escalate-*`), shared-hook outcomes, the task's
  share of the conductor session usage (the session snapshot minus its
  latest earlier snapshot in the repo's task logs) with the conductor share
  split from the worker run records where possible, final head/tree,
  publication and tree match; close outcomes are recorded as `close` events
  by the `close` subcommand without replacing the run record) in an
  append-only log under `state/tasks/<owner>/<repo>/<task>/`, with `show`,
  `close` and `missing`
  subcommands (`missing` also checks that every session has its run record,
  the last review approved the final change, each escalation's trigger is on
  record, a base sync precedes the final review and review/check/validation
  evidence follows any sync that updated the tree, and a published task has
  a usage event).
  `scripts/task_state_test.py` tests it.
- `scripts/batch_state.py`: records factory batch state (plan metadata, batch
  and child caps, user-recorded parallel pairs, `issue:<n>` claims and task
  names, the one `build` and one `validation` slot claims with their release
  rules and covered-command grants, per-issue statuses with resume
  conditions (including stopping a `queued` issue for a dependency on an
  unmerged batch PR and resuming it to `queued`), supervisor takeover, `gh`
  PR-state reconcile input,
  ready-to-merge evidence per head SHA, gate evaluation including the task's
  risk-route backup verification flag and note, conductor usage with
  the conductor share split from the claimed tasks' worker run records where
  possible, and completeness check) in an append-only log under
  `state/batches/<owner>/<repo>/<batch>/`, with `claim`, `slot-claim`,
  `slot-release`, `build-grant`, `stop`, `resume`, `publish`, `done`, `skip`,
  `takeover`, `pr-state`, `evidence`, `ready`, `usage`, `show` and `missing`
  subcommands. `scripts/batch_state_test.py` tests it.
- `scripts/build_claim.py`: reads the manifest's `claims.build` command globs
  and exclude globs plus `dev_environment.command_prefix`, strips allowed
  leading `cd <dir> &&`, `timeout <seconds>` and prefix wrappers, matches
  shell-style `fnmatchcase` globs on the bare command, judges a compound
  command by its parts, and checks one command, exiting 0 when covered, 1 when
  outside or excluded and 2 on invalid input; `batch_state.py build-grant`
  uses it to refuse uncovered commands and ones not in the one-command
  grantable form, and prints
  the bare `command` and exact wrapped `run`. `scripts/build_claim_test.py`
  tests it.
- `scripts/factory_e2e_test.py`: end-to-end state test of a two-issue paired
  batch in a temporary test-repo manifest with `claims.build` and `preflight`:
  build grant and refusal, serialized validation slot, both issues published
  with open PR state, and an `awaiting_decision` stop resumed after a
  supervisor takeover.
- `scripts/error_text.py`: sanitizes error text to one line of at most 200
  characters with a short error class, replacing home paths with `~`, temp
  paths with `<tmp>` and tokens, keys and account ids with `<redacted>`.
  `scripts/error_text_test.py` tests it; `task_state.py`, `batch_state.py`,
  `pipeline.py`, `risk_route.py`, `harness_ready.py` and `agent_ids.py` use
  it for errors they report or record.
- `scripts/pipeline.py`: composite prep helpers the conductor runs from its
  shell: `task-prep` (task and procedure worktrees, base record, task
  worktree warm-up), `base-sync` (fetch `origin/<default>`, fast-forward or
  merge it into the task branch and integrate uncommitted work by a
  three-way merge without rewriting commits, recording a `base-sync`
  event), `warm-up` (shared-hooks hash before/after, dev-env
  entry, hooks record), `snapshot` (snapshot SHA and tree of a worktree's
  uncommitted work), `review-prep` (review worktree at a snapshot, warm-up,
  snapshot SHA and tree) and `validate-prep` (detached validate worktree,
  warm-up, approved tree). It writes only worktrees/git objects and task
  state under `state/`, takes input on stdin and records hook outcomes with
  the shared-hooks recipe. `scripts/pipeline_test.py` tests it.
- `scripts/spec_draft.py`: draft helper for the `scope` skill. `freeze` writes
  the frozen request from stdin, `extract` copies the spec out of a
  specifier's report into a file named by its sha256, `print` returns a draft
  or its title or body, and `verify` compares the published issue with it.
  `print` and `verify` refuse a draft that does not match the approved sha256.
  `scripts/spec_draft_test.py` tests it.
- `scripts/guardrails_test.py`: checks the shipped role configs: evaluates the
  conductor's `outward_gate` expression with cel-python (the engine Omnigent
  uses) on commands that must and must not ask, and checks the allowed
  purposes, that only the conductor can spawn, the read-only roles' policies,
  that every agent has a role and tier, and the skill symlinks.
- `scripts/render_roles.py`: checks every worker role config against
  `agents/_shared/worker-guardrails.yaml`. `--check` fails with one line per
  missing or changed `tool_groups` or policy entry (extra role entries are
  allowed), and fails when the canonical `roles` list and the shipped worker
  roles differ. `scripts/render_roles_test.py` tests its CLI.
- `scripts/skill_frontmatter_test.py`: every `SKILL.md` frontmatter must parse
  as strict YAML with string `name` and `description` (pi rejects what
  Claude Code tolerates). `scripts/check` runs it under the dev shell.
- `scripts/check`: the single check entry point, run as
  `nix develop -c scripts/check`. It runs every `scripts/*_test.py`,
  `scripts/render_roles.py --check`, `bash -n install`, `shellcheck install`
  and `shellcheck scripts/check`, and checks that `.agents/factory.yaml` is
  valid v2 with existing phase paths.
- `flake.nix`, `flake.lock`: `devShells.default` with python3, PyYAML and
  cel-python, shellcheck and git. It installs no git hooks and writes nothing
  into `.git/`; `result` is git-ignored.
- `.agents/factory.yaml`: this repo's v2 manifest: `AGENTS.md`,
  `grants: AGENTS.md#authorization`, phases mapped to `docs/procedures/*.md`,
  `check` = `scripts/check` (timeout 600), and dev environment prefix
  `nix develop -c` applied to checks. No `validation_host`: validation is
  local only.
- `docs/procedures/{implement,review,validate,publish,scope}.md`: this repo's
  phase procedures; `scope.md` is how its issues are written. They stay
  outside `skills/` so they are not mistaken for kit orchestration skills or
  bundled into the conductor.
- `AGENTS.md`, `CLAUDE.md` (`@AGENTS.md`): rules for agents working on
  agent-kit, including conventions, the self-hosting hazard, PII and
  **Authorization**.
- `.github/workflows/check.yml`: CI on `pull_request` and push to `main`:
  installs Nix and runs `nix develop -c scripts/check`, with read-only
  permissions and SHA-pinned actions.
- `scripts/opencode_variants.py`: prints the variant ids OpenCode offers for
  one `provider/model` by starting a private loopback `opencode serve` with
  temporary data/state/cache directories and reading `/api/model`; it never
  prints provider settings. `install` preflight uses it to check an
  `opencode-native` effort against the model's variants separately from the
  base model check. `scripts/opencode_variants_test.py` tests its catalog
  lookup and CLI results.
- `scripts/harness_ready.py`, `scripts/agent_ids.py`: read this host's
  `configured_harnesses` and the installed agents' ids from the server (run
  by `install` with the omnigent CLI's Python, through private helpers:
  recheck them when omnigent is bumped).
- `state/installs.jsonl` (git-ignored): one line per install.
- `state/tasks/<owner>/<repo>/<task>/` (git-ignored): one directory per
  issue-pipeline task, with `events.jsonl` and the frozen `issue.md`.
- `state/batches/<owner>/<repo>/<batch>/` (git-ignored): one directory per
  factory batch, with its append-only `events.jsonl`.

## Running the conductor

Start the conductor in the target repo's own checkout, from that directory:
its workspace is the base checkout, and only tasks about that repo run there.
`delegate` handles one task in one worker; `issue-pipeline` takes one issue
from intake to an open PR (using the repo's manifest for commands, hosts and
procedures, and recording state under agent-kit's `state/tasks/`); `factory`
supervises a bounded batch of issues, serial by default or with user-paired
parallel issues within the child cap, driving them through `issue-pipeline`
with one `build` and one `validation` slot across the batch, and recording
stopped statuses and resume conditions in `state/batches/`. `scope` turns an
idea or rough issue into a reviewed issue and publishes the text the user
approved, without starting its implementation; it keeps its request, reports
and drafts in `<checkout>/.worktrees/<task>.inputs/` and no task state. Workers
are child sessions that run in that directory, in worktrees under
`<checkout>/.worktrees/<task>`. The target repo should git-ignore
`.worktrees/`; when it does not, the directory shows as untracked in the base
checkout and the base-checkout check ignores paths under it. Review,
validate and explore worktrees are removed once their report is collected;
implement worktrees stay. `issue-pipeline` also puts the workers' copy of the
frozen issue in `<checkout>/.worktrees/<task>.inputs/`; each worker writes
its full report to `<checkout>/.worktrees/<task>.inputs/<session>-report.md`
and ends its turn with a short final message (verdict, report path, summary),
so the conductor reads the full report only when the verdict is not
`DONE`/`APPROVE` or it needs finding details for a fix packet. It keeps a
read-only procedure worktree at the base commit,
`<checkout>/.worktrees/<task>-base`, from which every worker reads
`AGENTS.md` and its phase procedure, so a change that edits them cannot
change the rules it is reviewed or validated by.

## Working on agent-kit itself

Start the conductor in this checkout (`issue-pipeline` applies here too). The
repo's `.agents/factory.yaml` maps phases to `docs/procedures/`, the check is
`nix develop -c scripts/check`, and validation is local only (no
`validation_host`); `./install` without `--dry-run` changes the live server
and is never part of validation. The installed agents are the ones that run
the task, not the files in a worktree, so edits here take effect for later
tasks only when someone runs `./install` (see `AGENTS.md`).

## Install

```sh
./install
./install --suffix cand-$(git rev-parse --short HEAD)
./install --tier critic=review-alt critic
./install --dry-run
./install --list-suffixes
./install --remove --suffix cand-$(git rev-parse --short HEAD) --dry-run
./install --remove --suffix cand-$(git rev-parse --short HEAD)
./install --remove --suffix cand-$(git rev-parse --short HEAD) --yes
```

The first form installs or replaces every agent. The second installs
`<agent>-cand-<sha>` beside each live one, and that candidate conductor
dispatches to the candidate workers. The third overrides one agent's tier
for one run. `--dry-run` runs only the preflight.

`--list-suffixes` lists each installed suffix with the agents and ids under
it, marks an overlapping name's shorter-agent/longer-suffix reading as an
alternate reading instead of a separate installed suffix, and reports any
installed agents not declared in `tiers.env`, so abandoned candidates can be
found. `--remove --suffix NAME` removes the candidate
agents of that suffix. It requires a non-empty suffix and matches only the
exact `<agent>-NAME` names of agents declared in `tiers.env`, never
substrings and never a live unsuffixed agent; because agent names overlap,
`critic` with suffix `strong-x` and `critic-strong` with suffix `x` name the
same installed agent. Installed names that end with the suffix but whose
agent is no longer declared in `tiers.env` are reported, not removed. A
suffix with no installed agents is reported and removes nothing.
`--dry-run` prints the names and ids that would be removed and changes
nothing. Otherwise each agent is removed with `omnigent agent remove
<name>`, keeping its confirmation prompt (sessions on a removed agent must
be forked to continue); `--yes` passes `--yes` to skip the prompt. The
standalone helper is `scripts/uninstall.py --suffix NAME` or `--list-suffixes`.

The optional `conduct-fallback` conductor tier in `tiers.env` is not used by
any agent by default. It is the fallback conductor tier for when the default
conductor model is unavailable or misbehaves; select it for an install with
`./install --tier conductor=conduct-fallback`, for example
`./install --suffix cand-$(git rev-parse --short HEAD) --tier conductor=conduct-fallback`.

The preflight checks, for each tier in use, that:

- the harness is `true` in the server's `configured_harnesses` for this host;
- the effort is in Omnigent's vocabulary, with `default` also allowed on
  `opencode-native` (meaning no variant);
- the base model resolves: it must be listed by `opencode models
  --standalone` for opencode harnesses, or pass a one-turn `claude -p
  --model` smoke run for Claude harnesses. `--standalone` runs a private
  server instead of using the managed opencode background service, so a
  host-level service port conflict does not block preflight;
- on `opencode-native`, a non-`default` effort is separately checked against
  the variants OpenCode offers for that model. If the model has no matching
  variant, the tier fails preflight; use an offered variant or `default`.
  The installed model is then `<model>#<effort>`, while `claude-sdk` keeps
  the plain model and `executor.reasoning_effort`.

Any other harness fails closed. If any tier fails, `install` exits non-zero
before any `omnigent agent add`, so installed agents are left as they were.
On a real install (not `--dry-run`), `state/` is created and
`state/installs.jsonl` is opened for append before the first
`omnigent agent add`, so a kit checkout whose log cannot be created or
written fails with the server untouched; `--dry-run` writes nothing.

`install` renders the `${AK_*}` placeholders into a staged copy of the role
directory itself, because `omnigent agent add DIR` expands `${VAR}` only in
secret-bearing fields. Re-adding an agent of the same name keeps its id and
bumps its version. When the content is unchanged, it is a no-op.

Workers are installed before the conductor. Agents added with `omnigent
agent add` are not listed by `sys_agent_list`, so the conductor's prompt
gets a roster table with each worker's agent id, tier, harness, resolved
model, applied effort (or `default`) and vendor, and it launches workers by
id.

Each installed agent's description records the agent-kit commit, the dirty
flag, the role and the resolved tier; `state/installs.jsonl` adds the agent
id and version. For `opencode-native`, the resolved model carries the
`#<effort>` variant suffix when an effort was applied; for `default` the
model has no suffix and the effort field says `default`. What a session
actually ran on is read from the session itself, not from these (see
`delegate`, step 7).
