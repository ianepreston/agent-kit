#!/usr/bin/env python3
"""Deterministic risk router for a change between two commits.

Reads the optional `risk:` section from the target repo's
`.agents/factory.yaml` (at the base commit unless --manifest names a file) and
compares it with the diff between --base and --snapshot. Prints one JSON
object:

  {
    "level": "standard" | "high",
    "backup": true | false,
    "rules": ["security", ...],
    "matched": [{"rule": "...", "kind": "path"|"keyword",
                 "pattern": "...", "path": "...", ...}, ...]
  }

Without a `risk` section every change is standard. Path globs use `**` across
path separators, `*` and `?` within one path segment; keywords are substrings
matched on added and removed diff lines; renames and deletes match on the old
path too; `ignore` is a list of path globs whose changes are skipped entirely.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402

MANIFEST_PATH = ".agents/factory.yaml"
DEFAULT_MANIFEST = MANIFEST_PATH


class RiskError(Exception):
    pass


# -- minimal YAML reader for the risk section ---------------------------------


def strip_comment(line):
    """Remove a YAML comment outside quotes, keeping leading indentation."""
    out = []
    quote = None
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            out.append(char)
            if quote == '"' and char == "\\" and index + 1 < len(line):
                out.append(line[index + 1])
                index += 2
                continue
            if char == quote:
                if quote == "'" and index + 1 < len(line) and line[index + 1] == "'":
                    out.append("'")
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in "'\"":
            quote = char
            out.append(char)
        elif char == "#" and (index == 0 or line[index - 1].isspace()):
            break
        else:
            out.append(char)
        index += 1
    return "".join(out).rstrip()


def parse_scalar(text):
    text = text.strip()
    if not text:
        raise RiskError("empty YAML scalar in risk section")
    if text[0] == '"':
        if len(text) < 2 or text[-1] != '"':
            raise RiskError(f"unterminated double-quoted scalar: {text!r}")
        try:
            value = json.loads(text)
        except json.JSONDecodeError as error:
            raise RiskError(f"bad double-quoted scalar {text!r}: {error}")
        if not isinstance(value, str):
            raise RiskError(f"expected a string scalar, got {text!r}")
        return value
    if text[0] == "'":
        if len(text) < 2 or text[-1] != "'":
            raise RiskError(f"unterminated single-quoted scalar: {text!r}")
        return text[1:-1].replace("''", "'")
    if text[0] in "[{":
        raise RiskError(f"unexpected flow collection {text!r}")
    return text


def parse_flow_list(text):
    text = text.strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise RiskError(f"expected a YAML list, got {text!r}")
    body = text[1:-1].strip()
    if not body:
        return []
    items = []
    buffer = []
    quote = None
    index = 0
    while index < len(body):
        char = body[index]
        if quote:
            buffer.append(char)
            if quote == '"' and char == "\\" and index + 1 < len(body):
                buffer.append(body[index + 1])
                index += 2
                continue
            if char == quote:
                if quote == "'" and index + 1 < len(body) and body[index + 1] == "'":
                    buffer.append("'")
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in "'\"":
            quote = char
            buffer.append(char)
        elif char == ",":
            items.append(parse_scalar("".join(buffer)))
            buffer = []
        elif char in "[]{}":
            raise RiskError(f"nested collection in risk list: {text!r}")
        else:
            buffer.append(char)
        index += 1
    if quote:
        raise RiskError(f"unterminated quote in YAML list: {text!r}")
    items.append(parse_scalar("".join(buffer)))
    return items


def clean_manifest_lines(text):
    entries = []
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = strip_comment(raw)
        if not stripped.strip():
            continue
        if "\t" in stripped[: len(stripped) - len(stripped.lstrip())]:
            raise RiskError(f"tab indentation in manifest line {number}")
        indent = len(stripped) - len(stripped.lstrip(" "))
        content = stripped.strip()
        if indent == 0 and content in ("---", "..."):
            continue
        entries.append((indent, content))
    return entries


def parse_mapping(entries, start, indent):
    mapping = {}
    index = start
    while index < len(entries):
        line_indent, content = entries[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise RiskError(f"unexpected indentation in risk section: {content!r}")
        if content == "-" or content.startswith("- "):
            break
        if ":" not in content:
            raise RiskError(f"expected `key: value` in risk section, got {content!r}")
        key, _, rest = content.partition(":")
        key = parse_scalar(key.strip())
        rest = rest.strip()
        if rest:
            if rest.startswith("["):
                mapping[key] = parse_flow_list(rest)
                index += 1
            elif rest.startswith("{"):
                if rest == "{}":
                    mapping[key] = {}
                    index += 1
                else:
                    raise RiskError(
                        f"flow mappings are not supported in risk section: {rest!r}"
                    )
            else:
                mapping[key] = parse_scalar(rest)
                index += 1
            continue
        if index + 1 < len(entries) and entries[index + 1][0] > indent:
            child_indent = entries[index + 1][0]
            child = entries[index + 1][1]
            if child == "-" or child.startswith("- "):
                items, index = parse_list(entries, index + 1, child_indent)
                mapping[key] = items
            else:
                value, index = parse_mapping(entries, index + 1, child_indent)
                mapping[key] = value
        else:
            mapping[key] = None
            index += 1
    return mapping, index


def parse_list(entries, start, indent):
    items = []
    index = start
    while index < len(entries):
        line_indent, content = entries[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise RiskError(f"nested list items are not supported: {content!r}")
        if not (content == "-" or content.startswith("- ")):
            break
        rest = content[1:].strip()
        if not rest:
            raise RiskError("empty item in risk list")
        if rest.startswith("["):
            items.append(parse_flow_list(rest))
        else:
            items.append(parse_scalar(rest))
        index += 1
    return items, index


def extract_risk_mapping(text):
    """Return the `risk` mapping from a manifest's YAML text, or None."""
    entries = clean_manifest_lines(text)
    risk_index = None
    risk_value = None
    for index, (indent, content) in enumerate(entries):
        if indent != 0 or ":" not in content:
            continue
        key, _, rest = content.partition(":")
        if key.strip() == "risk":
            if risk_index is not None:
                raise RiskError("manifest has more than one top-level risk key")
            risk_index = index
            risk_value = rest.strip()
    if risk_index is None:
        return None
    if risk_value:
        if risk_value in ("~", "null", "Null", "NULL"):
            return None
        if risk_value == "{}":
            return {}
        if risk_value.startswith("{"):
            raise RiskError(
                f"flow mapping is not supported for risk: {risk_value!r}"
            )
        raise RiskError(f"risk: must be a mapping block, got {risk_value!r}")
    children = []
    for indent, content in entries[risk_index + 1 :]:
        if indent == 0:
            break
        children.append((indent, content))
    if not children:
        return {}
    mapping, consumed = parse_mapping(children, 0, children[0][0])
    if consumed != len(children):
        raise RiskError("could not parse the whole risk section")
    return mapping


def string_list(value, label):
    if value is None:
        return []
    if not isinstance(value, list):
        raise RiskError(f"risk.{label} must be a list of strings")
    result = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise RiskError(f"risk.{label} must contain non-empty strings")
        result.append(item)
    return result


def parse_risk_config(manifest_text):
    if manifest_text is None:
        return {"ignore": [], "groups": []}
    mapping = extract_risk_mapping(manifest_text)
    if mapping is None:
        return {"ignore": [], "groups": []}
    if not isinstance(mapping, dict):
        raise RiskError("risk must be a mapping")
    ignore = string_list(mapping.pop("ignore", None), "ignore")
    groups = []
    for name, spec in mapping.items():
        if not isinstance(name, str) or not name:
            raise RiskError(f"bad risk rule name {name!r}")
        if not isinstance(spec, dict):
            raise RiskError(f"risk.{name} must be a mapping with paths/keywords")
        unknown = sorted(set(spec) - {"paths", "keywords"})
        if unknown:
            raise RiskError(
                f"risk.{name} has unknown key(s): " + ", ".join(unknown)
            )
        paths = string_list(spec.get("paths"), f"{name}.paths")
        keywords = string_list(spec.get("keywords"), f"{name}.keywords")
        groups.append({"name": name, "paths": paths, "keywords": keywords})
    return {"ignore": ignore, "groups": groups}


# -- git and glob matching ----------------------------------------------------


def run_git(checkout, args, text=True, check=True):
    command = ["git", *args]
    process = subprocess.run(
        command,
        cwd=str(checkout),
        capture_output=True,
        text=text,
        check=False,
    )
    if check and process.returncode != 0:
        stderr = process.stderr if text else process.stderr.decode("utf-8", "replace")
        stdout = process.stdout if text else process.stdout.decode("utf-8", "replace")
        detail = (stderr or stdout).strip()
        raise RiskError(
            f"{' '.join(command)} failed (exit {process.returncode})"
            + (f": {detail}" if detail else "")
        )
    return process


def resolve_commit(checkout, value, label):
    process = run_git(
        checkout,
        ["rev-parse", "--verify", f"{value}^{{commit}}"],
        check=False,
    )
    if process.returncode != 0:
        detail = (process.stderr or process.stdout).strip()
        raise RiskError(
            f"{label} {value!r} does not resolve to a commit"
            + (f": {detail}" if detail else "")
        )
    return process.stdout.strip().lower()


def load_manifest_text(checkout, base, manifest_arg):
    if manifest_arg:
        path = Path(manifest_arg)
        if not path.is_file():
            raise RiskError(f"manifest file does not exist: {manifest_arg}")
        return path.read_text(encoding="utf-8")
    process = run_git(
        checkout,
        ["show", f"{base}:{MANIFEST_PATH}"],
        check=False,
    )
    if process.returncode != 0:
        # A repo with no manifest at the base commit has no risk rules.
        return None
    return process.stdout


def compile_glob(pattern):
    out = ["^"]
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                index += 2
                if index < len(pattern) and pattern[index] == "/":
                    out.append("(?:.*/)?")
                    index += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
            index += 1
        elif char == "?":
            out.append("[^/]")
            index += 1
        elif char == "[":
            end = index + 1
            if end < len(pattern) and pattern[end] in "!^":
                end += 1
            if end < len(pattern) and pattern[end] == "]":
                end += 1
            while end < len(pattern) and pattern[end] != "]":
                end += 1
            if end >= len(pattern):
                out.append(r"\[")
                index += 1
            else:
                body = pattern[index + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body + "]")
                index = end + 1
        else:
            out.append(re.escape(char))
            index += 1
    out.append("$")
    try:
        return re.compile("".join(out))
    except re.error as error:
        raise RiskError(f"bad glob pattern {pattern!r}: {error}")


class GlobMatcher:
    def __init__(self, patterns):
        self.compiled = [(pattern, compile_glob(pattern)) for pattern in patterns]

    def matches(self, path):
        return any(regex.match(path) for _, regex in self.compiled)


def changed_files(checkout, base, snapshot):
    process = run_git(
        checkout,
        [
            "diff",
            "--name-status",
            "-z",
            "--find-renames",
            "--find-copies",
            base,
            snapshot,
        ],
        text=False,
    )
    tokens = process.stdout.split(b"\0")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    changes = []
    index = 0
    while index < len(tokens):
        status = tokens[index].decode("ascii", "replace")
        index += 1
        if status[:1] in ("R", "C"):
            if index + 1 >= len(tokens):
                raise RiskError("truncated git diff --name-status output")
            old = os.fsdecode(tokens[index])
            new = os.fsdecode(tokens[index + 1])
            index += 2
            changes.append({"status": status, "paths": [old, new], "old": old, "new": new})
        else:
            if index >= len(tokens):
                raise RiskError("truncated git diff --name-status output")
            path = os.fsdecode(tokens[index])
            index += 1
            old = path if status[:1] == "D" else None
            new = path if status[:1] != "D" else None
            changes.append({"status": status, "paths": [path], "old": old, "new": new})
    return changes


def content_lines(checkout, base, snapshot, paths):
    """Added and removed lines for one change, as (side, text) tuples."""
    process = run_git(
        checkout,
        [
            "diff",
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--find-renames",
            "--find-copies",
            base,
            snapshot,
            "--",
            *paths,
        ],
        text=False,
    )
    lines = []
    in_hunk = False
    for raw in process.stdout.splitlines():
        if raw.startswith(b"diff --git "):
            in_hunk = False
            continue
        if raw.startswith(b"@@"):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if raw.startswith(b"+"):
            lines.append(("added", raw[1:].decode("utf-8", "replace")))
        elif raw.startswith(b"-"):
            lines.append(("removed", raw[1:].decode("utf-8", "replace")))
    return lines


def evaluate(checkout, config, base, snapshot):
    ignore = GlobMatcher(config["ignore"])
    groups = [
        {
            "name": group["name"],
            "paths": [(p, compile_glob(p)) for p in group["paths"]],
            "keywords": group["keywords"],
        }
        for group in config["groups"]
    ]
    matched = []
    matched_rules = []
    seen_rules = set()

    def add_match(rule, entry):
        matched.append(entry)
        if rule not in seen_rules:
            seen_rules.add(rule)
            matched_rules.append(rule)

    for change in changed_files(checkout, base, snapshot):
        paths = change["paths"]
        active = [path for path in paths if not ignore.matches(path)]
        if not active:
            continue
        for group in groups:
            for pattern, regex in group["paths"]:
                for path in active:
                    if regex.match(path):
                        add_match(
                            group["name"],
                            {
                                "rule": group["name"],
                                "kind": "path",
                                "pattern": pattern,
                                "path": path,
                                "change": change["status"],
                            },
                        )
        keywords = [
            (group["name"], keyword)
            for group in groups
            for keyword in group["keywords"]
        ]
        if not keywords:
            continue
        lines = content_lines(checkout, base, snapshot, paths)
        if not lines:
            continue
        target = change["new"] or change["old"] or paths[-1]
        for rule, keyword in keywords:
            for side in ("added", "removed"):
                if any(
                    line_side == side and keyword in text
                    for line_side, text in lines
                ):
                    add_match(
                        rule,
                        {
                            "rule": rule,
                            "kind": "keyword",
                            "pattern": keyword,
                            "path": target,
                            "side": side,
                            "change": change["status"],
                        },
                    )
    if "backup" in matched_rules:
        backup = True
    else:
        backup = False
    level = "high" if matched_rules else "standard"
    return {
        "level": level,
        "backup": backup,
        "rules": matched_rules,
        "matched": matched,
    }


def build_parser():
    parser = argparse.ArgumentParser(
        description="Route a diff's review risk from the repo's risk rules."
    )
    parser.add_argument(
        "--checkout",
        default=".",
        help="git checkout or worktree to read commits from (default: .)",
    )
    parser.add_argument("--base", required=True, help="base commit SHA or ref")
    parser.add_argument(
        "--snapshot", required=True, help="snapshot commit SHA or ref"
    )
    parser.add_argument(
        "--manifest",
        help=(
            "manifest file to read directly; by default "
            f"{MANIFEST_PATH} is read from the base commit"
        ),
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        checkout = Path(args.checkout).resolve()
        if not checkout.is_dir():
            raise RiskError(f"checkout does not exist: {args.checkout}")
        base = resolve_commit(checkout, args.base, "--base")
        snapshot = resolve_commit(checkout, args.snapshot, "--snapshot")
        manifest_text = load_manifest_text(checkout, base, args.manifest)
        config = parse_risk_config(manifest_text)
        result = evaluate(checkout, config, base, snapshot)
        print(json.dumps(result, indent=2))
        return 0
    except (RiskError, OSError) as error:
        print(error_text.error_line(error, prefix="risk_route"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
