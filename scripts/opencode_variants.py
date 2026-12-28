#!/usr/bin/env python3
"""Print the variants OpenCode offers for one ``provider/model``.

Used by ``install`` preflight to check an opencode-native base model and its
requested effort variant separately. Starts a private loopback ``opencode
serve`` with temporary XDG data, state and cache directories (the user's config
still supplies providers and credentials), polls ``GET /api/model`` until the
catalog loads, prints one variant id per line, then stops the server. Provider
settings from the catalog are never printed.

Exit status: 0 when the model is found (even with no variants), 1 when the
model is absent from the catalog, 2 on an invalid argument or catalog failure.
"""

from __future__ import annotations

import base64
import json
import os
import re
import select
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 30.0
_LISTENING_RE = re.compile(r"^server listening on (http://\S+)$")
_PASSWORD_RE = re.compile(r"^server password (\S+)$")

# Session-specific variables would point the probe server at a live session's
# database or policy relay instead of the fresh temporary one.
_STRIPPED_ENV = frozenset(
    {
        "OPENCODE",
        "OPENCODE_CONFIG_CONTENT",
        "OPENCODE_DB",
        "OPENCODE_PASSWORD",
        "OPENCODE_SESSION_ID",
        "OPENCODE_TERMINAL",
    }
)


def split_model_ref(model: str) -> tuple[str, str] | None:
    """Split ``provider/model`` at the first slash, or return ``None``."""
    provider, sep, model_id = model.partition("/")
    if not sep or not provider or not model_id:
        return None
    return provider, model_id


def variants_for_model(payload: object, model: str) -> list[str] | None:
    """Return the variant ids for *model*, or ``None`` when it is not listed.

    :param payload: Decoded ``GET /api/model`` response.
    :param model: Qualified ``provider/model`` id, without a ``#`` suffix.
    :returns: Variant ids in catalog order, or ``None`` when absent.
    :raises ValueError: When *payload* has no model list.
    """
    split = split_model_ref(model)
    if split is None:
        raise ValueError(f"invalid model {model!r}: expected provider/model")
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("OpenCode /api/model response has no model list")
    provider, model_id = split
    for entry in payload["data"]:
        if not isinstance(entry, dict):
            continue
        if entry.get("providerID") != provider:
            continue
        if entry.get("id") != model_id:
            continue
        raw_variants = entry.get("variants")
        if not isinstance(raw_variants, list):
            return []
        variants: list[str] = []
        for raw in raw_variants:
            if isinstance(raw, str):
                variant = raw
            elif isinstance(raw, dict):
                variant = raw.get("id")
            else:
                variant = None
            if isinstance(variant, str) and variant and variant not in variants:
                variants.append(variant)
        return variants
    return None


def _read_server_details(proc: subprocess.Popen[bytes], timeout: float) -> tuple[str, str]:
    """Read the listening URL and password that ``opencode serve`` prints."""
    base_url: str | None = None
    password: str | None = None
    buffer = b""
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + timeout
    while base_url is None or password is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("opencode serve did not become ready before the timeout")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        chunk = os.read(fd, 4096)
        if not chunk:
            raise RuntimeError("opencode serve exited before it was ready")
        buffer += chunk
        while b"\n" in buffer:
            raw_line, buffer = buffer.split(b"\n", 1)
            line = raw_line.decode("utf-8", "replace").strip()
            listening = _LISTENING_RE.match(line)
            if listening:
                base_url = listening.group(1)
                continue
            password_match = _PASSWORD_RE.match(line)
            if password_match:
                password = password_match.group(1)
    return base_url, password


def _fetch_models(timeout: float) -> object:
    """Start a private ``opencode serve`` and return its loaded model catalog."""
    with tempfile.TemporaryDirectory(prefix="opencode-variants-") as tmp:
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in _STRIPPED_ENV and not key.startswith("OMNIGENT_")
        }
        env["XDG_DATA_HOME"] = os.path.join(tmp, "data")
        env["XDG_STATE_HOME"] = os.path.join(tmp, "state")
        env["XDG_CACHE_HOME"] = os.path.join(tmp, "cache")
        env["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
        try:
            proc = subprocess.Popen(
                ["opencode", "serve", "--hostname", "127.0.0.1", "--port", "0"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                env=env,
            )
        except OSError as exc:
            raise RuntimeError(f"cannot start opencode serve: {exc}") from exc
        try:
            base_url, password = _read_server_details(proc, timeout)
            credential = base64.b64encode(f"opencode:{password}".encode()).decode()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + timeout
            last_error = "model catalog is empty"
            while time.monotonic() < deadline:
                request = urllib.request.Request(
                    f"{base_url}/api/model",
                    headers={
                        "Authorization": f"Basic {credential}",
                        "Accept": "application/json",
                    },
                )
                remaining = max(1.0, min(5.0, deadline - time.monotonic()))
                try:
                    with opener.open(request, timeout=remaining) as response:
                        payload = json.load(response)
                    if (
                        isinstance(payload, dict)
                        and isinstance(payload.get("data"), list)
                        and payload["data"]
                    ):
                        return payload
                    last_error = "model catalog is empty"
                except (OSError, ValueError) as exc:
                    last_error = str(exc)
                time.sleep(0.2)
            raise RuntimeError(f"timed out reading OpenCode models: {last_error}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if proc.stdout is not None:
                proc.stdout.close()


def fetch_models(timeout: float = DEFAULT_TIMEOUT_SECONDS) -> object:
    """Return the OpenCode model catalog, waiting for it to load."""
    return _fetch_models(timeout)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1 or args[0].startswith("-"):
        print("usage: opencode_variants.py PROVIDER/MODEL", file=sys.stderr)
        return 2
    model = args[0]
    if split_model_ref(model) is None:
        print(
            error_text.error_line(
                f"invalid model {model!r}: expected provider/model",
                prefix="opencode_variants",
                error_class="ValueError",
            ),
            file=sys.stderr,
        )
        return 2
    try:
        payload = fetch_models()
        variants = variants_for_model(payload, model)
    except Exception as exc:  # noqa: BLE001 - report one sanitized error line
        print(
            error_text.error_line(exc, prefix="opencode_variants"),
            file=sys.stderr,
        )
        return 2
    if variants is None:
        print(
            error_text.error_line(
                f"model {model!r} is not in the OpenCode catalog",
                prefix="opencode_variants",
                error_class="LookupError",
            ),
            file=sys.stderr,
        )
        return 1
    for variant in variants:
        print(variant)
    return 0


if __name__ == "__main__":
    sys.exit(main())
