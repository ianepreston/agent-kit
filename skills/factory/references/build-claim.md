# Build claim

The [factory hub](../SKILL.md#build-claim) points here. This is the one
definition of the `build` slot and the covered-command grant issued under it.

## What the manifest covers

The commands one `build` slot covers come from the repo manifest's
`claims.build` field ([schema](../../delegate/references/manifest.md)), not
from prose in agent-kit:

```yaml
claims:
  build:
    commands:
      - "nix build*"
      - "make build*"
    exclude:
      - "git diff --check*"
      - "shellcheck *"
```

`commands` holds shell-style globs matched against the bare command string;
`exclude` removes cheap checks even when a `commands` glob matches. A pattern
can describe a command family without agent-kit knowing that tool. A command
outside `claims.build`, or matched by `exclude`, is not covered and is refused
the build-claim grant. With no `claims.build` no command is covered.

The matched string is the bare command (outer whitespace trimmed, inner
whitespace kept). The allowed leading wrappers are one `cd <dir> &&` in front,
then `timeout <seconds> ` and, when the manifest sets
`dev_environment.command_prefix`, that exact prefix followed by whitespace.
The last two may appear in either order. All are stripped before matching: a
worker's `cd .worktrees/<task> && timeout 600 nix build .#x` matches as `nix
build .#x`, and the grant's `run` keeps the whole string. With `commands:
["nix build*"]` and no prefix, `timeout 600 nix build .#x` matches the bare
command `nix build .#x`; with `command_prefix: "nix develop -c"`, `nix develop
-c timeout 600 nix build .#x` also matches. Any other wrapper or prefix is
part of the bare command and normally does not match. A `timeout` wrapper is
one positive integer number of seconds (`timeout <seconds>`).

### Compound commands and the grantable form

Coverage is judged per simple command. A compound command is split at its
unquoted `&&`, `||`, `;`, `|`, `&` and newlines, and inside groups, `if` and
loops; it is covered when any part is, and an `exclude` match removes only its
own part. So with exclude `shellcheck *`, `shellcheck a && nix build .#x` is
covered because of `nix build .#x`. Write each manifest pattern for one simple
command.

A grant is always for one simple command, in the **grantable form**
(the prefix and `timeout` may be swapped):

```
[cd <worktree> &&] [<command_prefix>] timeout <seconds> <command>
```

A covered command in another form is not granted as written. `build-grant`
refuses a compound, naming its covered parts, and any other `timeout` form
such as `timeout 10m` or `timeout -k 5 600`. The recovery is the same for
every role and for the supervisor, including commands quoted from a packet,
the manifest or a repo procedure:

1. Restate each covered part alone in the grantable form, and request or
   issue one grant for each. For the example above, that is
   `cd <worktree> && timeout 600 nix build .#x`.
2. Run the uncovered parts as separate commands without a grant, in the
   original order, stopping where the original would stop.
3. If splitting would change what the command does (for example it needs
   shell state set by an earlier part), do not run it: the worker reports
   `BLOCKED` and the supervisor asks the user.

Restating never makes a covered command run without a grant. The matcher does
not look inside quoted strings (`sh -c "..."`), substitutions or scripts, so
workers put no covered command there; they restate it the same way. What a
repo script runs internally is not judged either: a repo whose script does
covered work lists that script's command in `commands`.

## In every packet

A worker can decide mid-turn to run a build that its packet does not list, and
in paired mode another issue's worker may hold a grant at that moment. So when
the manifest sets `claims.build`, the supervisor puts this section in every
packet and every later message it sends to a worker of the batch: implement,
fix, review, validate, explore, corrections and continuations, serial or
paired. Copy the values from the manifest `build-grant` reads:

```
Build claim (never run a covered command without a grant listed here)
claims.build commands: <every glob, verbatim>
claims.build exclude: <every glob, verbatim, or none>
command_prefix: <dev_environment.command_prefix, or none>
grants for this turn: <each grant's exact `run` string and matched pattern, with "build held for issue #<N>">, or none
```

Before sending, look for covered commands among the checks the packet requires
the worker to run, and write them in the packet in the [grantable
form](#compound-commands-and-the-grantable-form), split if they are compound.
Claim `build` and grant each one first, or wait for the slot; several commands
for one issue can be granted under one claim. When none is granted, write
`none`; never leave the section out. With no `claims.build` in the manifest,
omit the section.

## Who holds `build`

Only the supervisor claims the one `build` slot across the whole batch. Claim
it immediately before a covered command, tied to the issue whose work runs
it:

```sh
python3 "<kit>/scripts/batch_state.py" slot-claim --repo <owner>/<repo> \
  --batch <batch> --slot build --issue <N> \
  --note "<exact command, timeout and log path>"
```

Record the command, timeout, expected duration and log path in the note or
task state. `slot-claim` refuses an issue that is not claimed, a second
holder, and any slot already held, including by the same supervisor. Slots
are held in the append-only batch log across sessions and supervisor
restarts; they are never reentrant.

## Covered-command grant

While the current supervisor holds `build` for the issue, ask for a grant for
the exact command as it will run, in the grantable form, including its
required timeout and any configured `command_prefix` wrapper:

```sh
python3 "<kit>/scripts/batch_state.py" build-grant --repo <owner>/<repo> \
  --batch <batch> --issue <N> --manifest <checkout>/.agents/factory.yaml \
  --command "<exact command as it will run>"
```

`build-grant` strips the allowed leading wrappers, matches the bare command
against `claims.build`, records a `build-grant` event and prints JSON with:

- `command`: the bare matched command (with `matched`: the pattern);
- `run`: the exact command string passed in, including its `cd`, timeout and
  prefix wrappers;
- `cwd`, `timeout` and `prefix` when those wrappers were present, plus the
  issue, slot and granting supervisor.

It exits 2 and records nothing when the bare command is outside
`claims.build`, is excluded by an `exclude` glob, or is covered but not in the
grantable form; and when the build slot is not held for that issue or is held
by an earlier supervisor. A supervisor taking over must release the old claim
under the release rule and claim `build` again before granting.

A worker runs no covered command without a grant. The only covered commands it
may run are the exact `run` strings the conductor put in its message, from its
worktree, and only in the turn that message starts, while the supervisor holds
`build` for its issue. A later turn has only the grants its own message lists,
because the slot may have been released in between. If the grant's `run` has a
timeout or prefix, the worker runs that exact wrapped string, not the bare
`command`; only a leading `cd <worktree> &&` may be added or left out. Any
other covered command, a different timeout or prefix, or a variant with
different flags or arguments needs its own grant. A command that is not
covered needs no grant and runs as usual; `build-grant` refuses to issue one
for it. A grant never loosens a worker's or the conductor's guardrails: a
denied command stops and is reported, never reworded or worked around. Workers
do not claim or release batch slots; only the supervisor does.

### When a worker needs a grant

A worker that needs an ungranted covered command does not run it. It leaves
out an extra check of its own and says so, or, when the task needs the
command, reports `verdict: BLOCKED` with the exact commands in the grantable
form. For that report:

1. Leave the issue `running`. If `build` is held, wait for the holder's turn
   to end and release the slot under the [release rule](#release-rule); if it
   cannot be released, stop and ask the user.
2. Claim `build` for the worker's issue and run `build-grant` for each exact
   command. If it refuses a command as covered but not grantable as written,
   restate the parts it names (`build_claim.py check` lists them in full under
   `covered_parts`) in the grantable form and grant those. Any other refusal
   is reported to the user, not worked around.
3. Send the grants to the **same** child as a packet correction per
   `delegate` [step 6](../../delegate/SKILL.md#6-collect-the-report), within
   its cap of two corrections per session, with this turn's build-claim
   section.

If a report shows a covered command that ran without a grant, tell the user
and do not treat the slot as having serialized it.

## Form and status

- Run every covered command in the foreground in the exact granted `run` form
  (for example `timeout <seconds> <command>` or the repo procedure's
  configured prefix plus timeout), with its output in a log and its real exit
  status read; never pipe it into `head` or `tail`, which masks the status.
  Report a timeout (exit 124) as a failed run.
- The runner neither chooses to background a covered command nor ends its
  turn while it runs, and it sets the shell tool timeout explicitly rather
  than relying on the 120-second default. On opencode-native, run it in
  `shell` with `timeout: 600000` ms; if a command that reaches that cap is
  moved to the background, the worker keeps the turn open: it does not start
  a second copy, finds the command's PID, and blocks on it in bounded waits
  repeated until it exits (for example `timeout 590 tail --pid=<pid> -f
  /dev/null`, each wait with `timeout: 600000` ms), then takes the real exit
  status from the completion notice. On claude-sdk, `sys_os_shell` takes
  `timeout` in seconds and kills the command on expiry, so its timeout must
  be larger than the command's own `timeout` wrapper (for example `timeout:
  2760` for `timeout 2700`); the call blocks until exit and returns the real
  status, with no wait loop needed (a wait call, if used, uses `timeout: 600`
  seconds, above 590). The wait is a separate command, not a covered command,
  so it needs no grant and leaves the granted `run` string unchanged. A
  worker may not hand off a covered command still running: anything left
  running belongs in `still-running` with where its result appears.
- While a covered command runs, status updates name the command, elapsed time
  against the expected duration and the log path. Past the expected duration,
  say so and read the latest log lines before calling it hung.
- A covered command that may still be running after its runner's turn ended
  is a recovery case, not a permitted way to run one. Keep `build` (and the
  worker claim) until the command has exited or an operator confirms it
  stopped.

## Release rule

Release `build` only after the command has exited and the exit is known: the
supervisor saw its exit status, or the worker's report lists it under
`checks:` and names nothing covered under `still-running`. Record what
confirms that:

```sh
python3 "<kit>/scripts/batch_state.py" slot-release --repo <owner>/<repo> \
  --batch <batch> --slot build --issue <N> \
  --evidence "<command exited and how that was observed>"
```

A claim is never released by age. On takeover, inspect the old session's
runtime and the recorded command or report before releasing; if its end
cannot be established, keep the claim and ask the user.
