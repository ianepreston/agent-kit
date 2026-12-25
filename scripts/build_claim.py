#!/usr/bin/env python3
"""Read a repo manifest's `claims.build` rules and match commands.

`claims.build` is a mapping with:

  commands: shell-style globs matched against the bare command string
  exclude:  shell-style globs excluded even when a command pattern matches

A command is matched with `fnmatchcase` (`*` matches any characters,
including spaces and slashes; `?` one character; `[seq]` a set) on the bare
command after stripping allowed leading wrappers: one `cd <dir> &&` first,
then `timeout <seconds>` (positive integer) and the manifest's
`dev_environment.command_prefix`, in either order. Outer whitespace of a
command is trimmed and inner whitespace is kept. Excludes win. With no
`claims.build` section no command is covered.

A compound command (`&&`, `||`, `;`, `|`, `&`, newlines, groups, loops) is
split at its unquoted operators and each part is judged on its own: it is
covered when any part is. It is not `grantable`, because one grant is for one
simple command; `covered_parts` lists the parts to request instead. A covered
command under another form of `timeout` is not `grantable` either. Quoted
strings (`sh -c "..."`) and substitutions are not looked into.

CLI: build_claim.py check --manifest PATH --command CMD
Prints one JSON object (`command` bare, `run` exact input, coverage result,
`grantable` with the `refusal` reason, `cwd`/`timeout`/`prefix` wrappers when
present) and exits 0 when covered, 1 when outside or excluded, 2 on bad
arguments or an invalid manifest.
"""

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402


class BuildClaimError(Exception):
    pass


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
        raise BuildClaimError("empty YAML scalar in claims.build")
    if text[0] == '"':
        if len(text) < 2 or text[-1] != '"':
            raise BuildClaimError(f"unterminated double-quoted scalar: {text!r}")
        try:
            value = json.loads(text)
        except json.JSONDecodeError as error:
            raise BuildClaimError(
                f"bad double-quoted scalar {text!r}: {error}"
            )
        if not isinstance(value, str):
            raise BuildClaimError(f"expected a string scalar, got {text!r}")
        return value
    if text[0] == "'":
        if len(text) < 2 or text[-1] != "'":
            raise BuildClaimError(f"unterminated single-quoted scalar: {text!r}")
        return text[1:-1].replace("''", "'")
    if text[0] in "[{":
        raise BuildClaimError(f"unexpected flow collection {text!r}")
    return text


def parse_flow_list(text):
    text = text.strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise BuildClaimError(f"expected a YAML list, got {text!r}")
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
            raw = "".join(buffer).strip()
            buffer = []
            if raw:
                items.append(parse_scalar(raw))
            else:
                if not body[index + 1 :].strip() and items:
                    index += 1
                    break
                raise BuildClaimError(f"empty item in YAML list: {text!r}")
        elif char in "[]{}":
            raise BuildClaimError(f"nested collection in claims.build list: {text!r}")
        else:
            buffer.append(char)
        index += 1
    if quote:
        raise BuildClaimError(f"unterminated quote in YAML list: {text!r}")
    raw = "".join(buffer).strip()
    if raw:
        items.append(parse_scalar(raw))
    elif not items:
        raise BuildClaimError(f"empty item in YAML list: {text!r}")
    return items


def flow_depth(text):
    """Count open flow brackets outside quotes."""
    depth = 0
    quote = None
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if quote == '"' and char == "\\" and index + 1 < len(text):
                index += 2
                continue
            if char == quote:
                if quote == "'" and index + 1 < len(text) and text[index + 1] == "'":
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in "'\"":
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth = max(0, depth - 1)
        index += 1
    return depth


def starts_flow_collection(content):
    return content.startswith("[") or bool(re.match(r"^[^:]+:\s*\[", content))


def clean_manifest_lines(text):
    entries = []
    pending = None
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = strip_comment(raw)
        if not stripped.strip():
            continue
        if "\t" in stripped[: len(stripped) - len(stripped.lstrip())]:
            raise BuildClaimError(f"tab indentation in manifest line {number}")
        indent = len(stripped) - len(stripped.lstrip(" "))
        content = stripped.strip()
        if indent == 0 and content in ("---", "..."):
            continue
        if pending is not None:
            pending_indent, pending_content = pending
            indent = pending_indent
            content = pending_content + " " + content
        depth = flow_depth(content)
        if depth > 0 and (pending is not None or starts_flow_collection(content)):
            pending = (indent, content)
            continue
        pending = None
        entries.append((indent, content))
    if pending is not None:
        raise BuildClaimError("unterminated flow collection in claims section")
    return entries


def parse_mapping(entries, start, indent):
    mapping = {}
    index = start
    while index < len(entries):
        line_indent, content = entries[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise BuildClaimError(
                f"unexpected indentation in claims section: {content!r}"
            )
        if content == "-" or content.startswith("- "):
            break
        if ":" not in content:
            raise BuildClaimError(
                f"expected `key: value` in claims section, got {content!r}"
            )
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
                    raise BuildClaimError(
                        f"flow mappings are not supported in claims section: {rest!r}"
                    )
            elif rest in ("~", "null", "Null", "NULL"):
                mapping[key] = None
                index += 1
            else:
                mapping[key] = parse_scalar(rest)
                index += 1
            continue
        if index + 1 < len(entries):
            next_indent, next_content = entries[index + 1]
            is_list_item = next_content == "-" or next_content.startswith("- ")
            if is_list_item and next_indent >= indent:
                items, index = parse_list(entries, index + 1, next_indent)
                mapping[key] = items
                continue
            if next_indent > indent:
                value, index = parse_mapping(entries, index + 1, next_indent)
                mapping[key] = value
                continue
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
            raise BuildClaimError(
                f"nested list items are not supported: {content!r}"
            )
        if not (content == "-" or content.startswith("- ")):
            break
        rest = content[1:].strip()
        if not rest:
            raise BuildClaimError("empty item in claims.build list")
        if rest.startswith("["):
            items.append(parse_flow_list(rest))
        else:
            items.append(parse_scalar(rest))
        index += 1
    return items, index


def extract_top_section(text, name):
    """Return the top-level mapping or scalar for `name`, or None."""
    entries = clean_manifest_lines(text)
    found = None
    found_value = None
    for index, (indent, content) in enumerate(entries):
        if indent != 0 or ":" not in content:
            continue
        key, _, rest = content.partition(":")
        if key.strip() == name:
            if found is not None:
                raise BuildClaimError(f"manifest has more than one top-level {name} key")
            found = index
            found_value = rest.strip()
    if found is None:
        return None
    if found_value:
        if found_value in ("~", "null", "Null", "NULL"):
            return None
        if found_value == "{}":
            return {}
        if found_value.startswith("{"):
            raise BuildClaimError(
                f"flow mapping is not supported for {name}: {found_value!r}"
            )
        raise BuildClaimError(f"{name}: must be a mapping block, got {found_value!r}")
    children = []
    for indent, content in entries[found + 1 :]:
        if indent == 0:
            break
        children.append((indent, content))
    if not children:
        return {}
    mapping, consumed = parse_mapping(children, 0, children[0][0])
    if consumed != len(children):
        raise BuildClaimError(f"could not parse the whole {name} section")
    return mapping


def string_list(value, label):
    if value is None:
        return []
    if not isinstance(value, list):
        raise BuildClaimError(f"claims.build.{label} must be a list of strings")
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise BuildClaimError(
                f"claims.build.{label} must contain non-empty strings"
            )
        result.append(item)
    return result


def parse_command_prefix(manifest_text):
    if manifest_text is None:
        return None
    dev = extract_top_section(manifest_text, "dev_environment")
    if dev is None:
        return None
    if not isinstance(dev, dict):
        raise BuildClaimError("dev_environment must be a mapping")
    prefix = dev.get("command_prefix")
    if prefix is None:
        return None
    if not isinstance(prefix, str) or not prefix.strip():
        raise BuildClaimError("dev_environment.command_prefix must be a non-empty string")
    return prefix.strip()


def parse_build_claim_config(manifest_text):
    """Return claims.build rules and the allowed command prefix."""
    if manifest_text is None:
        return {"commands": [], "exclude": [], "command_prefix": None}
    claims = extract_top_section(manifest_text, "claims")
    command_prefix = parse_command_prefix(manifest_text)
    if claims is None:
        return {
            "commands": [],
            "exclude": [],
            "command_prefix": command_prefix,
        }
    if not isinstance(claims, dict):
        raise BuildClaimError("claims must be a mapping")
    build = claims.get("build")
    if build is None:
        return {
            "commands": [],
            "exclude": [],
            "command_prefix": command_prefix,
        }
    if not isinstance(build, dict):
        raise BuildClaimError("claims.build must be a mapping")
    unknown = sorted(set(build) - {"commands", "exclude"})
    if unknown:
        raise BuildClaimError(
            "claims.build has unknown key(s): " + ", ".join(unknown)
        )
    if "commands" not in build:
        raise BuildClaimError("claims.build needs a commands list")
    commands = string_list(build.get("commands"), "commands")
    exclude = string_list(build.get("exclude"), "exclude")
    return {
        "commands": commands,
        "exclude": exclude,
        "command_prefix": command_prefix,
    }


def load_manifest(path):
    if path == "-":
        return sys.stdin.read()
    manifest = Path(path)
    try:
        return manifest.read_text(encoding="utf-8")
    except OSError as error:
        raise BuildClaimError(f"cannot read manifest {path}: {error}")


TIMEOUT_WRAPPER_RE = re.compile(r"^timeout\s+([1-9][0-9]*)\s+")
# Any other `timeout [options] <duration>`: recognized for coverage only.
TIMEOUT_OTHER_RE = re.compile(
    r"^timeout\s+(?:(?:-[ks]|--kill-after|--signal)\s+\S+\s+|-\S+\s+)*[^\s-]\S*\s+"
)
CD_RE = re.compile(
    r"""^cd\s+("(?:(?!\$\()[^"`])*"|'[^']*'|[^\s"'`;&|<>()]+)$"""
)
SHELL_KEYWORD_RE = re.compile(
    r"^(?:(?:[{!]|if|then|elif|else|while|until|do)\s+)+"
)


def split_operators(text):
    """Split at unquoted control operators; return (part, operator, end) tuples.

    `end` is the offset after the operator; the last operator may be None.
    Text inside quotes, backticks or parentheses is kept whole.
    """
    segments = []
    start = 0
    index = 0
    quote = None
    depth = 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\" and quote != "'":
                index += 1
            elif char == quote:
                quote = None
            index += 1
            continue
        if char == "\\":
            index += 2
            continue
        if char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and char in "&|;\n":
            operator = text[index : index + 2]
            if operator not in ("&&", "||", "|&", ";;"):
                operator = char
            before = text[index - 1] if index else ""
            redirect = (char in "&|" and before in ("<", ">")) or (
                operator == "&" and text[index + 1 : index + 2] == ">"
            )
            if not redirect:
                end = index + len(operator)
                segments.append((text[start:index].strip(), operator, end))
                start = index = end
                continue
        index += 1
    tail = text[start:].strip()
    if tail:
        segments.append((tail, None, len(text)))
    return segments


def split_compound(text):
    """Return (simple command parts, whether `text` is more than one)."""
    segments = split_operators(text)
    compound = len(segments) != 1 or segments[0][1] is not None
    parts = []
    for part, _, _ in segments:
        bare = SHELL_KEYWORD_RE.sub("", part)
        compound = compound or bare != part
        if bare.startswith("("):
            compound = True
            inner, _, _ = bare[1:].rpartition(")")
            parts.extend(split_compound(inner.strip())[0])
        elif bare:
            parts.append(bare)
    return parts, compound


def unwrap_cd(command):
    """Split one leading `cd <dir> &&` from the command."""
    value = command.strip()
    segments = split_operators(value)
    if segments and segments[0][1] == "&&":
        match = CD_RE.match(segments[0][0])
        if match:
            directory = match.group(1)
            if directory[0] in "'\"":
                directory = directory[1:-1]
            return value[segments[0][2] :].strip(), directory
    return value, None


def unwrap_command(command, command_prefix):
    """Split leading timeout/command_prefix wrappers from the command.

    The last value returned is False when a `timeout` is not the one
    grantable form, `timeout <seconds>`.
    """
    value = command.strip()
    prefix_used = None
    timeout = None
    standard = True
    while value:
        if command_prefix:
            match = re.match(re.escape(command_prefix) + r"\s+", value)
            if match:
                value = value[match.end() :].strip()
                prefix_used = command_prefix
                continue
        match = TIMEOUT_WRAPPER_RE.match(value)
        if match and timeout is None:
            timeout = int(match.group(1))
            value = value[match.end() :].strip()
            continue
        match = TIMEOUT_OTHER_RE.match(value)
        if match:
            standard = False
            value = value[match.end() :].strip()
            continue
        break
    return value, timeout, prefix_used, standard


def match_patterns(config, bare):
    """Return (matched commands glob, excluding glob) for one simple command."""
    found = []
    for key in ("commands", "exclude"):
        found.append(
            next((p for p in config[key] if fnmatch.fnmatchcase(bare, p)), None)
        )
    return tuple(found)


def check_command(config, command):
    if not isinstance(command, str) or not command.strip():
        raise BuildClaimError("--command must not be empty")
    normalized = command.strip()
    command_prefix = config.get("command_prefix")
    inner, cwd = unwrap_cd(normalized)
    bare, timeout, prefix_used, standard = unwrap_command(inner, command_prefix)
    if not bare:
        raise BuildClaimError(
            "--command has no command after cd/timeout/command_prefix wrappers"
        )
    parts, compound = split_compound(bare)
    covered_parts = []
    matched = None
    excluded_by = None
    for part in parts:
        simple = unwrap_command(part, command_prefix)[0] if compound else part
        part_matched, part_excluded = match_patterns(config, simple)
        if part_matched is not None and part_excluded is None:
            covered_parts.append(simple)
            matched = matched or part_matched
        excluded_by = excluded_by or part_excluded
    covered = bool(covered_parts)
    refusal = None
    if not covered:
        refusal = "not covered by claims.build"
    elif compound:
        refusal = "compound command; request each covered part alone"
    elif not standard:
        refusal = "timeout must be `timeout <seconds>`"
    return {
        "command": bare,
        "run": normalized,
        "covered": covered,
        "matched": matched,
        "excluded_by": None if covered else excluded_by,
        "compound": compound,
        "covered_parts": covered_parts,
        "grantable": refusal is None,
        "refusal": refusal,
        "cwd": cwd,
        "timeout": timeout,
        "prefix": prefix_used,
    }


def value_check(args):
    config = parse_build_claim_config(load_manifest(args.manifest))
    result = check_command(config, args.command)
    print(json.dumps(result, indent=2))
    return 0 if result["covered"] else 1


def build_parser():
    parser = argparse.ArgumentParser(
        description="Check commands against a manifest's claims.build rules."
    )
    sub = parser.add_subparsers(dest="command_name", required=True)
    check = sub.add_parser("check", help="check one command against claims.build")
    check.add_argument("--manifest", required=True, help="manifest path or - for stdin")
    check.add_argument(
        "--command",
        required=True,
        help="exact command as it will run (allowed cd/timeout/prefix wrappers stripped before matching)",
    )
    check.set_defaults(handler=value_check)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (BuildClaimError, OSError) as error:
        print(error_text.error_line(error, prefix="build_claim"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
