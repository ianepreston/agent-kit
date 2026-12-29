import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).with_name("render_roles.py").resolve()
SHARED = Path("agents/_shared/worker-guardrails.yaml")


class RenderRolesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.reset_kit()

    def reset_kit(self):
        if hasattr(self, "kit"):
            shutil.rmtree(self.kit, ignore_errors=True)
        self.kit = Path(self.temp.name) / "kit"
        agents = self.kit / "agents"
        (agents / "_shared").mkdir(parents=True)
        shutil.copy2(REPO / SHARED, self.kit / SHARED)
        for path in sorted((REPO / "agents").glob("*/config.yaml")):
            target = agents / path.parent.name / "config.yaml"
            target.parent.mkdir()
            shutil.copy2(path, target)

    def config_path(self, role):
        return self.kit / "agents" / role / "config.yaml"

    def load_config(self, role):
        return yaml.safe_load(self.config_path(role).read_text(encoding="utf-8"))

    def write_config(self, role, config):
        self.config_path(role).write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )

    def run_check(self, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--check", "--kit", str(self.kit), *extra],
            capture_output=True,
            text=True,
            check=False,
        )

    def assert_clean(self):
        process = self.run_check()
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )

    def assert_drift(self, expected):
        process = self.run_check()
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertIn(expected, process.stderr)

    def test_shipped_roles_match_the_canonical_source(self):
        process = subprocess.run(
            [sys.executable, str(SCRIPT), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )

    def test_removed_role_policy_fails_the_check(self):
        for role, policy in (
            ("critic", "read_only_os"),
            ("scout", "read_only_os"),
            ("specifier", "read_only_os"),
            ("builder", "worktree_guard"),
            ("critic", "blast_radius"),
        ):
            with self.subTest(role=role, policy=policy):
                self.reset_kit()
                config = self.load_config(role)
                del config["guardrails"]["policies"][policy]
                self.write_config(role, config)
                self.assert_drift(f"missing guardrails.policies.{policy}")

    def test_changed_guardrail_value_fails_the_check(self):
        config = self.load_config("scout")
        config["guardrails"]["policies"]["blast_radius"]["function"]["arguments"][
            "risky_action"
        ] = "ASK"
        self.write_config("scout", config)
        self.assert_drift(
            "guardrails.policies.blast_radius.function.arguments.risky_action "
            "is 'ASK', expected 'DENY'"
        )

    def test_removed_tool_group_fails_the_check(self):
        config = self.load_config("builder")
        del config["tool_groups"]["memory"]
        self.write_config("builder", config)
        self.assert_drift("missing tool_groups.memory")

    def test_extra_role_entries_are_allowed_as_a_subset(self):
        config = self.load_config("critic")
        config["tool_groups"]["extra"] = False
        config["guardrails"]["policies"]["extra_policy"] = {
            "type": "function",
            "on": ["tool_call"],
            "function": {"path": "example.extra_policy"},
        }
        self.write_config("critic", config)
        self.assert_clean()

    def test_worker_role_missing_from_canonical_fails(self):
        new_role = self.kit / "agents" / "auditor"
        new_role.mkdir()
        shutil.copy2(self.config_path("scout"), new_role / "config.yaml")
        self.assert_drift("worker role 'auditor' has no entry under roles")

    def test_check_flag_is_required(self):
        process = subprocess.run(
            [sys.executable, str(SCRIPT), "--kit", str(self.kit)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("--check is required", process.stderr)


if __name__ == "__main__":
    unittest.main()
