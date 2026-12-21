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

from omnigent.cli import _load_existing_host_id
from omnigent.smart_routing_cli import _get_json


def main() -> int:
    host_id = _load_existing_host_id()
    if not host_id:
        print("harness_ready: this machine has no Omnigent host id", file=sys.stderr)
        return 2
    server = subprocess.run(
        ["omnigent", "config", "server"], capture_output=True, text=True, check=False
    ).stdout.strip()
    if not server:
        print("harness_ready: no Omnigent server configured", file=sys.stderr)
        return 2
    payload = _get_json(base_url=server, path="/v1/hosts", host_id=host_id)
    for host in payload.get("hosts") or []:
        if isinstance(host, dict) and host.get("host_id") == host_id:
            harnesses = host.get("configured_harnesses")
            if isinstance(harnesses, dict):
                json.dump(harnesses, sys.stdout)
                print()
                return 0
    print(f"harness_ready: server {server} reports no harness map for host {host_id}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
