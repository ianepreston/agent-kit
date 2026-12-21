# agent-kit

Generic role agents and (later) orchestration skills, installed on an
Omnigent server. Repo-specific procedures stay in each repo; this kit only
names a phase and reads the repo's `AGENTS.md` and procedure skill.

Design and order of work: ianepreston/nixos#1491. This is the step 1 spike:
the `critic` role, `tiers.env` and `install`.

## Layout

- `agents/<role>/config.yaml` + `prompt.md`: one Omnigent agent per role.
  Model-independent: harness, model and effort are `${AK_*}` placeholders
  that `install` renders.
- `tiers.env`: the only place a model id appears. A tier is
  `<TIER>_HARNESS`, `<TIER>_MODEL`, `<TIER>_EFFORT`; a role picks one with
  `ROLE_<role>=<tier>`.
- `install`: preflights every tier the selected roles use, then installs.
- `scripts/harness_ready.py`: reads this host's `configured_harnesses` from
  the server (run by `install` with the omnigent CLI's Python).
- `state/installs.jsonl` (git-ignored): one line per install.

## Install

```sh
./install
./install --suffix cand-$(git rev-parse --short HEAD)
./install --tier critic=review-alt
./install --dry-run
```

The first form installs or replaces every role. The second installs
`critic-cand-<sha>` next to the live `critic`. The third overrides a role's
tier for one run. `--dry-run` runs only the preflight.

The preflight checks, for each tier in use, that:

- the harness is `true` in the server's `configured_harnesses` for this host;
- the effort is in Omnigent's vocabulary;
- the model resolves: it must be listed by `opencode models` for opencode
  harnesses, or pass a one-turn `claude -p --model` smoke run for Claude
  harnesses.

Any other harness fails closed. If any tier fails, `install` exits non-zero
before any `omnigent agent add`, so installed agents are left as they were.

`install` renders the `${AK_*}` placeholders into a staged copy of the agent
directory itself. `omnigent agent add DIR` only expands `${VAR}` in
secret-bearing fields, not in `name`, `description` or `executor.*`.
Re-adding an agent of the same name keeps its id and bumps its version. When
the content is unchanged, it is a no-op.

Each installed agent's description records the agent-kit commit, the dirty
flag, and the resolved tier.
