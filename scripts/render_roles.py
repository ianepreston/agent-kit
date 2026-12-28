#!/usr/bin/env python3
"""Check worker role configs against the canonical shared guardrails.

`agents/_shared/worker-guardrails.yaml` defines the worker `tool_groups`, the
guardrail policy definitions and the policies each worker role receives. With
`--check`, every committed worker role config must contain those entries; extra
role-specific `tool_groups` or policies are allowed. On drift, print each
missing or changed entry and exit 1.
"""

import argparse
import sys
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parent.parent
SHARED_PATH = Path("agents/_shared/worker-guardrails.yaml")


def load_yaml(path):
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as error:  # noqa: BLE001 - report any parse failure
        raise ValueError(f"{path}: cannot parse YAML: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{path}: top level must be a mapping")
    return value


def is_worker(config):
    return config.get("spawn") is not True


def compare(expected, actual, path, problems, label):
    """Record every canonical entry missing from or different in actual."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            problems.append(f"{label}: {path} must be a mapping")
            return
        for key, value in expected.items():
            child = f"{path}.{key}" if path else str(key)
            if key not in actual:
                problems.append(f"{label}: missing {child}")
            else:
                compare(value, actual[key], child, problems, label)
        return
    if isinstance(expected, list):
        if not isinstance(actual, list):
            problems.append(f"{label}: {path} must be a list")
            return
        for item in expected:
            if not any(is_subset(item, candidate) for candidate in actual):
                problems.append(f"{label}: {path} is missing {item!r}")
        return
    if type(actual) is not type(expected) or actual != expected:
        problems.append(f"{label}: {path} is {actual!r}, expected {expected!r}")


def is_subset(expected, actual):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and is_subset(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and all(
            any(is_subset(item, candidate) for candidate in actual)
            for item in expected
        )
    return type(actual) is type(expected) and actual == expected


def check_kit(kit):
    problems = []
    shared_path = kit / SHARED_PATH
    if not shared_path.is_file():
        return [f"{SHARED_PATH}: missing canonical worker guardrails"]
    try:
        shared = load_yaml(shared_path)
    except ValueError as error:
        return [str(error)]

    tool_groups = shared.get("tool_groups")
    policy_defs = shared.get("policies")
    role_policies = shared.get("roles")
    if not isinstance(tool_groups, dict) or not tool_groups:
        problems.append(f"{SHARED_PATH}: tool_groups must be a non-empty mapping")
    if not isinstance(policy_defs, dict) or not policy_defs:
        problems.append(f"{SHARED_PATH}: policies must be a non-empty mapping")
    if not isinstance(role_policies, dict) or not role_policies:
        problems.append(f"{SHARED_PATH}: roles must be a non-empty mapping")
    if problems:
        return problems

    configs = {}
    for path in sorted((kit / "agents").glob("*/config.yaml")):
        role = path.parent.name
        try:
            config = load_yaml(path)
        except ValueError as error:
            problems.append(str(error))
            continue
        if is_worker(config):
            configs[role] = (path, config)

    listed = set(role_policies)
    workers = set(configs)
    for role in sorted(workers - listed):
        problems.append(
            f"{SHARED_PATH}: worker role {role!r} has no entry under roles"
        )
    for role in sorted(listed - workers):
        problems.append(
            f"{SHARED_PATH}: roles lists {role!r}, which is not a shipped worker role"
        )

    for role in sorted(workers & listed):
        path, config = configs[role]
        label = str(path.relative_to(kit))
        entry = role_policies[role]
        names = entry.get("policies") if isinstance(entry, dict) else None
        if not isinstance(names, list) or not all(
            isinstance(name, str) for name in names
        ):
            problems.append(
                f"{SHARED_PATH}: roles.{role}.policies must be a list of policy names"
            )
            continue
        unknown = [name for name in names if name not in policy_defs]
        if unknown:
            problems.append(
                f"{SHARED_PATH}: roles.{role}.policies names unknown polic"
                f"{'y' if len(unknown) == 1 else 'ies'}: "
                + ", ".join(unknown)
            )
            continue
        if "blast_radius" not in names:
            problems.append(
                f"{SHARED_PATH}: roles.{role}.policies must include blast_radius"
            )
        expected = {
            "tool_groups": tool_groups,
            "guardrails": {
                "policies": {name: policy_defs[name] for name in names}
            },
        }
        compare(expected, config, "", problems, label)

    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify every worker role config contains the canonical entries",
    )
    parser.add_argument(
        "--kit",
        type=Path,
        default=KIT,
        help="agent-kit checkout to check (default: this script's checkout)",
    )
    args = parser.parse_args(argv)
    if not args.check:
        parser.error("--check is required")
    problems = check_kit(args.kit)
    for problem in problems:
        print(f"render_roles: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
