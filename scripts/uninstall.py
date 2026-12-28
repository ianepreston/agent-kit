#!/usr/bin/env python3
"""Remove or list the agents of a suffixed candidate install.

A suffix installs `<agent>-<suffix>` beside each live `<agent>`. Removal
matches only the exact names `<agent>-<suffix>` for agents declared in
`tiers.env` (and never removes a live agent); dry-run prints the names and
ids without changing anything; otherwise each agent is removed through
`omnigent agent remove`, which keeps its confirmation prompt unless `--yes`
is passed. Installed agents that look like the suffix but whose agent is no
longer declared in `tiers.env` are reported, not removed.

`--list-suffixes` derives the installed suffixes from the server's installed
names and reports installed agents that no longer match a declared agent.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
SUFFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
AGENT_RE = re.compile(r"^AGENT_([A-Za-z0-9_]+)=(.+)$")


class UninstallError(Exception):
    """A user-facing uninstall failure."""


def declared_agents(tiers_file: Path) -> list[str]:
    if not tiers_file.is_file():
        raise UninstallError(f"no tiers file {tiers_file}")
    agents: list[str] = []
    seen: set[str] = set()
    for line in tiers_file.read_text(encoding="utf-8").splitlines():
        match = AGENT_RE.match(line)
        if not match:
            continue
        agent = match.group(1).replace("_", "-")
        if agent not in seen:
            agents.append(agent)
            seen.add(agent)
    if not agents:
        raise UninstallError(f"no AGENT_<name> entries in {tiers_file}")
    return agents


def cli_python() -> Path:
    cli = shutil.which("omnigent")
    if not cli:
        raise UninstallError("cannot find the omnigent CLI")
    try:
        with Path(cli).resolve().open("r", encoding="utf-8") as handle:
            first = handle.readline().strip()
    except OSError as exc:
        raise UninstallError(f"cannot read the omnigent CLI: {exc}") from exc
    if not first.startswith("#!"):
        raise UninstallError("the omnigent CLI has no #! interpreter line")
    parts = first[2:].strip().split()
    if not parts:
        raise UninstallError("the omnigent CLI has no #! interpreter line")
    python = Path(parts[0])
    if python.name == "env" and len(parts) > 1:
        found = shutil.which(parts[1])
        if not found:
            raise UninstallError(f"cannot find {parts[1]} for the omnigent CLI")
        python = Path(found)
    if not python.is_file() or not os.access(python, os.X_OK):
        raise UninstallError(
            f"the omnigent CLI's python '{python}' is not executable"
        )
    return python


def load_installed(python: Path) -> dict[str, dict[str, object]]:
    script = KIT / "scripts" / "agent_ids.py"
    process = subprocess.run(
        [str(python), "-I", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0:
        detail = process.stderr.strip() or f"exit status {process.returncode}"
        raise UninstallError(f"cannot list installed agents: {detail}")
    try:
        data = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise UninstallError(
            f"cannot parse installed agents from agent_ids.py: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise UninstallError("agent_ids.py did not return a JSON object")
    installed: dict[str, dict[str, object]] = {}
    for name, entry in data.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise UninstallError("agent_ids.py returned an unexpected entry")
        installed[name] = entry
    return installed


def entry_id(entry: dict[str, object]) -> str:
    value = entry.get("id")
    return str(value) if value is not None else "?"


def match_suffix(
    declared: list[str],
    installed: dict[str, dict[str, object]],
    suffix: str,
) -> tuple[list[tuple[str, dict[str, object]]], list[tuple[str, dict[str, object]]]]:
    live = set(declared)
    selected: list[tuple[str, dict[str, object]]] = []
    seen: set[str] = set()
    for agent in declared:
        name = f"{agent}-{suffix}"
        # A live agent wins over an ambiguous suffixed name that collides with it.
        if name in live or name in seen or name not in installed:
            continue
        selected.append((name, installed[name]))
        seen.add(name)
    stragglers: list[tuple[str, dict[str, object]]] = []
    ending = f"-{suffix}"
    for name in sorted(installed):
        if name in seen or name in live:
            continue
        if name.endswith(ending):
            stragglers.append((name, installed[name]))
    return selected, stragglers


def remove_suffix(
    declared: list[str],
    installed: dict[str, dict[str, object]],
    suffix: str,
    *,
    dry_run: bool,
    yes: bool,
) -> int:
    selected, stragglers = match_suffix(declared, installed, suffix)
    for name, entry in stragglers:
        print(
            f"uninstall: warning: {name} id {entry_id(entry)} has suffix "
            f"'{suffix}' but its agent is not declared in tiers.env; not removed",
            file=sys.stderr,
        )
    if not selected:
        print(
            f"uninstall: no installed agents for suffix '{suffix}' "
            "declared in tiers.env"
        )
        return 0
    if dry_run:
        for name, entry in selected:
            print(f"dry-run: would remove {name} id {entry_id(entry)}")
        return 0
    for name, entry in selected:
        command = ["omnigent", "agent", "remove"]
        if yes:
            command.append("--yes")
        command.append(name)
        print(f"removing {name} id {entry_id(entry)}")
        try:
            process = subprocess.run(command, check=False)
        except OSError as exc:
            print(
                f"uninstall: cannot run omnigent agent remove {name}: {exc}",
                file=sys.stderr,
            )
            return 1
        if process.returncode != 0:
            print(
                f"uninstall: omnigent agent remove {name} exited "
                f"{process.returncode}",
                file=sys.stderr,
            )
            return process.returncode or 1
    return 0


def list_suffixes(
    declared: list[str],
    installed: dict[str, dict[str, object]],
) -> int:
    if not installed:
        print("uninstall: no installed agents")
        return 0
    live = set(declared)
    by_suffix: dict[
        str,
        list[
            tuple[
                str,
                str,
                dict[str, object],
                list[tuple[str, str]],
            ]
        ],
    ] = {}
    leftovers: list[tuple[str, dict[str, object]]] = []
    for name in sorted(installed):
        if name in live:
            continue
        readings: list[tuple[str, str]] = []
        for agent in declared:
            prefix = f"{agent}-"
            if name.startswith(prefix) and len(name) > len(prefix):
                readings.append((agent, name[len(prefix) :]))
        if not readings:
            leftovers.append((name, installed[name]))
            continue
        # The longest matching agent name is the primary reading; the others
        # are alternate readings caused by overlapping agent names.
        readings.sort(key=lambda item: len(item[0]), reverse=True)
        primary_agent, primary_suffix = readings[0]
        by_suffix.setdefault(primary_suffix, []).append(
            (
                primary_agent,
                name,
                installed[name],
                readings[1:],
            )
        )
    if by_suffix:
        print("installed suffixes:")
        for suffix in sorted(by_suffix):
            print(f"  {suffix}")
            for agent, name, entry, alternates in sorted(
                by_suffix[suffix], key=lambda item: item[1]
            ):
                print(
                    f"    {name} id {entry_id(entry)} (agent {agent})"
                )
                for alt_agent, alt_suffix in alternates:
                    print(
                        "      alternate reading: "
                        f"agent {alt_agent} with suffix {alt_suffix}"
                    )
    else:
        print("uninstall: no installed suffixes")
    if leftovers:
        print("installed agents not declared in tiers.env:")
        for name, entry in sorted(leftovers, key=lambda item: item[0]):
            print(f"  {name} id {entry_id(entry)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uninstall.py",
        description="Remove or list the agents of a suffixed candidate install.",
    )
    parser.add_argument("--suffix", help="the suffix to remove")
    parser.add_argument(
        "--remove",
        action="store_true",
        help="remove the agents of --suffix (the default when --suffix is given)",
    )
    parser.add_argument(
        "--list-suffixes",
        action="store_true",
        help="list installed suffixes and undeclared installed agents",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the agents that would be removed, changing nothing",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="pass --yes to omnigent agent remove, skipping its confirmation",
    )
    parser.add_argument(
        "--tiers",
        type=Path,
        default=KIT / "tiers.env",
        help="tiers file declaring AGENT_<name> entries (default: kit tiers.env)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_suffixes:
        if args.remove or args.suffix is not None:
            parser.error("--list-suffixes cannot be combined with --remove or --suffix")
    else:
        if args.remove and args.suffix is None:
            parser.error("--remove requires a non-empty --suffix NAME")
        if args.suffix is None:
            parser.error("choose --suffix NAME to remove or --list-suffixes")
        if not args.suffix:
            parser.error("--suffix must not be empty")
        if not SUFFIX_RE.match(args.suffix):
            parser.error(f"bad --suffix '{args.suffix}'")
    try:
        declared = declared_agents(args.tiers)
        installed = load_installed(cli_python())
        if args.list_suffixes:
            return list_suffixes(declared, installed)
        return remove_suffix(
            declared,
            installed,
            args.suffix,
            dry_run=args.dry_run,
            yes=args.yes,
        )
    except UninstallError as exc:
        print(f"uninstall: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
