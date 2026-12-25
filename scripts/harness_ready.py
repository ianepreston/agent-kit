"""Print this host's harness readiness, as the Omnigent server reports it.

Run with the Python that runs the `omnigent` CLI, so the CLI's own auth
headers and host identity apply. Prints the `configured_harnesses` map of
this machine's host as JSON. Exits non-zero when the map cannot be read
(no host id, server unreachable, host unknown to the server): unknown is
not ready.

Uses private helpers of omnigent 0.25.0 (`_load_existing_host_id`,
`_get_json`); a CLI upgrade that renames them fails here, loudly.
"""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402


def main() -> int:
    try:
        from omnigent.cli import _load_existing_host_id
        from omnigent.smart_routing_cli import _get_json

        host_id = _load_existing_host_id()
        if not host_id:
            print(
                error_text.error_line(
                    "this machine has no Omnigent host id",
                    prefix="harness_ready",
                    error_class="HarnessError",
                ),
                file=sys.stderr,
            )
            return 2
        server = subprocess.run(
            ["omnigent", "config", "server"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if not server:
            print(
                error_text.error_line(
                    "no Omnigent server configured",
                    prefix="harness_ready",
                    error_class="HarnessError",
                ),
                file=sys.stderr,
            )
            return 2
        payload = _get_json(base_url=server, path="/v1/hosts", host_id=host_id)
        for host in payload.get("hosts") or []:
            if isinstance(host, dict) and host.get("host_id") == host_id:
                harnesses = host.get("configured_harnesses")
                if isinstance(harnesses, dict):
                    json.dump(harnesses, sys.stdout)
                    print()
                    return 0
        print(
            error_text.error_line(
                f"server {server} reports no harness map for host {host_id}",
                prefix="harness_ready",
                error_class="HarnessError",
            ),
            file=sys.stderr,
        )
        return 2
    except Exception as error:  # noqa: BLE001 - report one sanitized error line
        print(
            error_text.error_line(error, prefix="harness_ready"),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
