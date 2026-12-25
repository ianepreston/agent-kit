#!/usr/bin/env python3
"""Write error text as one sanitized line.

Every error a script reports or records is one line of at most 200
characters with a short error class. Home paths become `~`, temporary paths
become `<tmp>`, and tokens, keys, URL credentials and account ids are
replaced with `<redacted>`.
"""

import os
import re
import sys
import tempfile
from pathlib import Path

MAX_ERROR_CHARS = 200
MAX_CLASS_CHARS = 40
REDACTED = "<redacted>"

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_SPACE_RE = re.compile(r"\s+")

_URL_CREDENTIAL_RE = re.compile(
    r"(?i)([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@"
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(authorization)\s*([=:])\s*(?:bearer\s+)?\S+"
)
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{3,}")
_TOKEN_PREFIX_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{10,}|"
    r"sk-(?:ant-)?[A-Za-z0-9_-]{8,}|xox[abprs]-[A-Za-z0-9-]{8,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})\b"
)
_SECRET_PAIR_RE = re.compile(
    r"(?i)\b((?:[a-z0-9]+[_-])*"
    r"(?:token|key|secret|password|passwd|credential))"
    r"\s*([=:])\s*(?!(?:value|none|null)\b)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;)]+)"
)
_ACCOUNT_ID_RE = re.compile(
    r"(?i)\b(account[ _-]?id|user[ _-]?id|owner[ _-]?id|"
    r"installation[ _-]?id)\s*([=:]|\s+)\s*"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;)]+)"
)
_GENERIC_HOME_RE = re.compile(
    r"(?<![\w.\\-])/(?:home|Users)/[^/\\\s'\"`<>|,;:)\]}]+"
)
_ROOT_HOME_RE = re.compile(
    r"(?<![\w.\\-])/(?:root)(?=$|[/\\\s'\"`<>|,;:)\]}])"
)
_WINDOWS_HOME_RE = re.compile(
    r"(?i)(?<![\w.\\-])[A-Za-z]:\\Users\\[^\\\s'\"`<>|,;:)\]}]+"
)


def _roots():
    home = []
    temp = []
    try:
        actual_home = str(Path.home())
    except (KeyError, RuntimeError):
        actual_home = ""
    for value in (
        actual_home,
        os.path.expanduser("~"),
    ):
        if value and value not in ("~", ".", "/"):
            normalized = os.path.normpath(value).rstrip("/")
            if normalized and normalized != "/" and normalized not in home:
                home.append(normalized)
    try:
        temp.append(os.path.normpath(tempfile.gettempdir()).rstrip("/"))
    except (KeyError, OSError):
        pass
    for value in ("/tmp", "/var/tmp", "/private/tmp"):
        temp.append(value)
    for name in ("TMPDIR", "TEMP", "TMP"):
        value = os.environ.get(name)
        if value:
            normalized = os.path.normpath(value).rstrip("/")
            if normalized and normalized not in ("/", "."):
                temp.append(normalized)
    temp = [value for value in dict.fromkeys(temp) if len(value) > 1]
    return home, temp


def _replace_paths(text):
    home, temp = _roots()
    entries = [(value, "home") for value in home] + [
        (value, "temp") for value in temp
    ]
    entries.sort(key=lambda item: len(item[0]), reverse=True)
    for root, kind in entries:
        escaped = re.escape(root)
        if kind == "home":
            pattern = (
                r"(?<![\w.\\-])"
                + escaped
                + r"(?=$|[/\\\s'\"`<>|,;:)\]}])"
            )
            text = re.sub(pattern, "~", text)
        else:
            pattern = (
                r"(?<![\w.\\-])"
                + escaped
                + r"(?:[/\\][^\s'\"`<>|,;:)\]}]*)?"
            )
            text = re.sub(pattern, "<tmp>", text)
    text = _GENERIC_HOME_RE.sub("~", text)
    text = _ROOT_HOME_RE.sub("~", text)
    text = _WINDOWS_HOME_RE.sub("~", text)
    return text


def _redact(text):
    text = _URL_CREDENTIAL_RE.sub(r"\1" + REDACTED + "@", text)
    text = _AUTH_HEADER_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", text
    )
    text = _BEARER_RE.sub(lambda match: f"{match.group(1)} {REDACTED}", text)
    text = _TOKEN_PREFIX_RE.sub(REDACTED, text)
    text = _SECRET_PAIR_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", text
    )
    text = _ACCOUNT_ID_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", text
    )
    return text


def sanitize_text(text):
    """Return sanitized text on one line, with secrets and paths replaced."""
    text = _CONTROL_RE.sub(" ", str(text))
    text = _SPACE_RE.sub(" ", text).strip()
    text = _replace_paths(text)
    text = _redact(text)
    return _SPACE_RE.sub(" ", text).strip()


def error_line(error, prefix=None, error_class=None, max_chars=MAX_ERROR_CHARS):
    """Return one sanitized error line of at most `max_chars` characters."""
    if max_chars is None or max_chars < 1:
        raise ValueError("max_chars must be a positive integer")
    if isinstance(error, BaseException):
        default_class = type(error).__name__
        message = str(error)
    else:
        default_class = "Error"
        message = str(error)
    cls = str(error_class or default_class)
    cls = _SPACE_RE.sub(" ", cls).strip()[:MAX_CLASS_CHARS] or default_class
    parts = []
    if prefix:
        parts.append(sanitize_text(prefix))
    parts.append(cls)
    message = sanitize_text(message)
    if message:
        parts.append(message)
    line = ": ".join(part for part in parts if part)
    line = _SPACE_RE.sub(" ", line).strip()
    if len(line) <= max_chars:
        return line
    if max_chars <= 3:
        return line[:max_chars]
    return line[: max_chars - 3].rstrip() + "..."


sanitize_error = error_line


if __name__ == "__main__":
    for argument in sys.argv[1:]:
        print(error_line(argument, error_class="Error"))
