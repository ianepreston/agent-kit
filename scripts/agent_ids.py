"""Print the caller's installed Omnigent agents as JSON: {name: {id, version}}.

Run with the Python that runs the `omnigent` CLI, so the CLI's own server
and auth apply. `install` uses it to record each agent's id and version and
to render the conductor's roster: agents installed with `omnigent agent add`
are not listed by `sys_agent_list`, so the conductor launches them by id.

Uses private helpers of omnigent 0.25.0 (`_agent_api_client`,
`_list_agents`); a CLI upgrade that renames them fails here, loudly.
"""

import json
import sys

from omnigent.cli import _agent_api_client, _list_agents


def main() -> int:
    with _agent_api_client(None) as client:
        rows = _list_agents(client)
    out: dict[str, dict[str, object]] = {}
    for row in rows:
        name = row.get("name")
        if not isinstance(name, str):
            continue
        if name in out:
            print(f"agent_ids: two agents are named {name!r}", file=sys.stderr)
            return 2
        out[name] = {"id": row["id"], "version": row.get("version")}
    json.dump(out, sys.stdout)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
