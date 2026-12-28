"""Check the shipped role configs: conductor policies, workers and skills."""

import os
import re
import unittest
from pathlib import Path

import celpy
import yaml

KIT = Path(__file__).resolve().parent.parent
AGENTS = KIT / "agents"
READ_ONLY_ROLES = ("critic", "scout", "specifier")


def config(role):
    return yaml.safe_load((AGENTS / role / "config.yaml").read_text(encoding="utf-8"))


def policies(role):
    return {
        name: policy["function"]
        for name, policy in config(role)["guardrails"]["policies"].items()
    }


def tiers():
    text = (KIT / "tiers.env").read_text(encoding="utf-8")
    return dict(re.findall(r"^([A-Za-z0-9_]+)=(.*)$", text, re.MULTILINE))


def role_and_vendor(agent):
    role, tier = tiers()[f"AGENT_{agent}"].split(":")
    return role, tiers()[tier.upper().replace("-", "_") + "_VENDOR"]


class OutwardGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        environment = celpy.Environment()
        expression = policies("conductor")["outward_gate"]["arguments"]["expression"]
        cls.program = environment.program(environment.compile(expression))

    def decide(self, command, tool="shell", event_type="tool_call"):
        event = {
            "type": event_type,
            "data": {"name": tool, "arguments": {"command": command}},
        }
        result = self.program.evaluate({"event": celpy.json_to_cel(event)})
        return None if result is None else str(result["result"])

    def assert_decisions(self, commands, expected):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.decide(command), expected)

    def test_asks_on_issue_create_and_edit(self):
        self.assert_decisions(
            [
                "gh issue create --title x --body y",
                "gh issue new --title x",
                "gh issue edit 5 --add-label bug",
                "gh  issue \\\n  edit 5 --body-file -",
                "gh issue -R o/r create --title x",
                "gh -R o/r issue edit 5",
                "gh issue --repo=o/r edit 5",
                'title="$(a)" && body="$(b)" && gh issue create --repo o/r '
                '--title "$title" --body "$body"',
            ],
            "ASK",
        )

    def test_asks_on_issue_writes_through_gh_api(self):
        self.assert_decisions(
            [
                "gh api repos/o/r/issues -f title=x -f body=y",
                "gh api -X POST repos/o/r/issues --input -",
                "gh api --method PATCH /repos/o/r/issues/5 -f title=x",
                "gh api --method=patch repos/o/r/issues/5",
                "gh api -XPATCH 'repos/o/r/issues/5'",
                'gh api -X "$method" "repos/$repo/issues/$n"',
                'gh api repos/"$repo"/issues/"$n" -f state=closed',
                "gh api repos/{owner}/{repo}/issues/5 -F milestone=1",
                "gh api \\\n  repos/o/r/issues \\\n  --raw-field title=x",
                "gh api -f body='a; b | c' repos/o/r/issues",
                "gh api repos/o/r/issues/5 --jq '.a | .b' -X PATCH",
                "gh api https://api.github.com/repos/o/r/issues/5 -X PATCH",
                "url=$(gh api repos/o/r/issues -f title=x)",
                "gh api repos/o/r/issues/5/labels -f 'labels[]=bug'",
                "gh api -X DELETE repos/o/r/issues/5/labels/bug",
                "gh api -X POST repos/o/r/issues/5/assignees -f 'assignees[]=u'",
                "gh api graphql -f query='mutation { createIssue(input: {}) { x } }'",
                "gh api graphql -f query='mutation($i: UpdateIssueInput!) "
                "{ updateIssue(input: $i) { issue { id } } }'",
            ],
            "ASK",
        )

    def test_abstains_on_issue_reads_and_comments(self):
        self.assert_decisions(
            [
                "gh issue view 5 --json title,body",
                "gh issue list --search 'create in:title' --state all",
                "gh issue comment 5 --body-file -",
                "gh issue -R o/r comment 5 --body edit",
                "gh api repos/o/r/issues",
                "gh api 'repos/o/r/issues?state=all&per_page=100' --paginate",
                "gh api repos/o/r/issues/5 --jq .body | grep -F x",
                "gh api -X GET repos/o/r/issues/5",
                "gh api repos/o/r/issues/5/comments",
                "gh api repos/o/r/issues/5/comments -f body='see issues'",
                'gh api repos/o/r/issues/"$n"/comments -f body=x',
                "gh api -X PATCH repos/o/r/issues/comments/9 -f body=x",
                "gh api graphql -f query='mutation { addComment(input: {}) { x } }'",
                "gh api graphql -f query='mutation { updateIssueComment { x } }'",
                "python3 kit/scripts/spec_draft.py print --draft d --sha256 s",
            ],
            None,
        )

    def test_other_outward_commands_are_unchanged(self):
        self.assert_decisions(
            [
                "gh pr merge 5 --squash",
                "gh release create v1",
                "gh repo delete o/r",
                "gh api -X PUT repos/o/r/pulls/5/merge",
                "kubectl apply -f x.yaml",
            ],
            "ASK",
        )
        self.assert_decisions(
            [
                "git push origin HEAD:refs/heads/issue-5",
                "gh pr create --title x --body-file -",
                "gh pr edit 5 --add-label backup-verification",
                "gh api --hostname github.com repos/o/r/commits/abc --jq .sha",
                "ls",
            ],
            None,
        )

    def test_only_shell_tool_calls_are_judged(self):
        command = "gh issue create --title x"
        for tool in ("sys_os_shell", "Bash", "bash", "shell"):
            self.assertEqual(self.decide(command, tool=tool), "ASK")
        self.assertIsNone(self.decide(command, tool="sys_session_send"))
        self.assertIsNone(self.decide(command, event_type="tool_result"))


class RoleTests(unittest.TestCase):
    def test_purposes(self):
        self.assertEqual(
            policies("conductor")["purpose_guard"]["arguments"]["allowed_purposes"],
            ["implement", "review", "validate", "explore", "search", "spec"],
        )

    def test_only_the_conductor_can_spawn(self):
        for path in sorted(AGENTS.glob("*/config.yaml")):
            role = path.parent.name
            with self.subTest(role=role):
                self.assertEqual("spawn" in config(role), role == "conductor")

    def test_report_only_roles_deny_file_writes_and_risky_shell(self):
        for role in READ_ONLY_ROLES:
            with self.subTest(role=role):
                functions = policies(role)
                self.assertTrue(
                    functions["read_only_os"]["path"].endswith(".read_only_os")
                )
                self.assertEqual(
                    functions["blast_radius"]["arguments"],
                    {"gate_pushes": True, "risky_action": "DENY"},
                )

    def test_every_agent_has_a_role_and_complete_tier(self):
        values = tiers()
        for key, value in values.items():
            if not key.startswith("AGENT_"):
                continue
            with self.subTest(agent=key):
                role, tier = value.split(":")
                self.assertTrue((AGENTS / role / "config.yaml").is_file())
                self.assertTrue((AGENTS / role / "prompt.md").is_file())
                prefix = tier.upper().replace("-", "_")
                for field in ("HARNESS", "MODEL", "EFFORT", "VENDOR"):
                    self.assertTrue(values.get(f"{prefix}_{field}"))

    def test_spec_critic_differs_in_vendor_from_the_scope_workers(self):
        critic_role, critic_vendor = role_and_vendor("critic_alt")
        self.assertEqual(critic_role, "critic")
        for agent, expected in (
            ("specifier", "specifier"),
            ("scout", "scout"),
            ("scout_strong", "scout"),
        ):
            with self.subTest(agent=agent):
                role, vendor = role_and_vendor(agent)
                self.assertEqual(role, expected)
                self.assertNotEqual(vendor, critic_vendor)

    def test_every_kit_skill_is_linked_into_the_conductor(self):
        links = AGENTS / "conductor" / "skills"
        names = sorted(path.parent.name for path in (KIT / "skills").glob("*/SKILL.md"))
        self.assertEqual(sorted(path.name for path in links.iterdir()), names)
        self.assertIn("scope", names)
        prompt = (AGENTS / "conductor" / "prompt.md").read_text(encoding="utf-8")
        for name in names:
            with self.subTest(skill=name):
                self.assertEqual(os.readlink(links / name), f"../../../skills/{name}")
                self.assertIn(f"`{name}` skill", prompt)


if __name__ == "__main__":
    unittest.main()
