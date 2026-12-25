import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("risk_route.py").resolve()

MANIFEST = """version: 2
risk:
  ignore:
    - "**/generated/**"
  security:
    paths: ["**/sops*", "**/firewall*"]
    keywords: ["openFirewall", "privileged: true"]
  backup:
    paths: ["**/restic*"]
    keywords: ["retention", "prune"]
"""


class RiskRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        self.git("init")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("config", "user.name", "Test User")
        self.git("config", "user.email", "test@example.invalid")

    def git(self, *args):
        process = subprocess.run(
            ["git", *args],
            cwd=str(self.repo),
            capture_output=True,
            text=True,
            check=False,
        )
        if process.returncode != 0:
            self.fail(
                f"git {' '.join(args)} failed ({process.returncode}): "
                f"{process.stdout}\n{process.stderr}"
            )
        return process.stdout

    def write(self, path, content):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")

    def commit_base(self, files, manifest=MANIFEST):
        if manifest is not None:
            self.write(".agents/factory.yaml", manifest)
        for path, content in files.items():
            self.write(path, content)
        self.git("add", "-A")
        self.git("commit", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def commit_snapshot(self, changes):
        for path, content in changes.items():
            if content is None:
                self.git("rm", path)
            else:
                self.write(path, content)
        self.git("add", "-A")
        self.git("commit", "-m", "snapshot")
        self.snapshot = self.git("rev-parse", "HEAD").strip()

    def route(self, *extra, expect=0):
        command = [
            sys.executable,
            str(SCRIPT),
            "--checkout",
            str(self.repo),
            "--base",
            self.base,
            "--snapshot",
            self.snapshot,
            *extra,
        ]
        process = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        if expect is not None:
            self.assertEqual(
                process.returncode,
                expect,
                f"{command}\nstdout: {process.stdout}\nstderr: {process.stderr}",
            )
        return process

    def route_json(self, *extra):
        return json.loads(self.route(*extra).stdout)

    def matched_summary(self, result):
        return {
            (
                item["rule"],
                item["kind"],
                item["pattern"],
                item["path"],
                item.get("side"),
            )
            for item in result["matched"]
        }

    # -- rules ---------------------------------------------------------------

    def test_without_a_risk_section_every_change_is_standard(self):
        self.commit_base(
            {"hosts/firewall.nix": "x\n", "sops-prod.yaml": "y\n"},
            manifest="version: 2\nagents_md: AGENTS.md\n",
        )
        self.commit_snapshot(
            {
                "hosts/firewall.nix": "openFirewall = true;\n",
                "sops-prod.yaml": "privileged: true\n",
            }
        )
        result = self.route_json()
        self.assertEqual(result["level"], "standard")
        self.assertFalse(result["backup"])
        self.assertEqual(result["rules"], [])
        self.assertEqual(result["matched"], [])

    def test_path_globs_match_nested_and_root_files(self):
        self.commit_base({"README.md": "base\n"})
        self.commit_snapshot(
            {
                "hosts/firewall.nix": "safe\n",
                "sops-prod.yaml": "safe\n",
                "services/restic-backup.nix": "safe\n",
                "docs/notes.md": "safe\n",
            }
        )
        result = self.route_json()
        self.assertEqual(result["level"], "high")
        self.assertTrue(result["backup"])
        self.assertEqual(result["rules"], ["security", "backup"])
        matched = self.matched_summary(result)
        self.assertIn(
            (
                "security",
                "path",
                "**/firewall*",
                "hosts/firewall.nix",
                None,
            ),
            matched,
        )
        self.assertIn(
            ("security", "path", "**/sops*", "sops-prod.yaml", None),
            matched,
        )
        self.assertIn(
            (
                "backup",
                "path",
                "**/restic*",
                "services/restic-backup.nix",
                None,
            ),
            matched,
        )
        self.assertFalse(
            any(item["path"] == "docs/notes.md" for item in result["matched"])
        )

    def test_keywords_match_added_and_removed_lines(self):
        self.commit_base(
            {
                "app.nix": "openFirewall = true;\nkept\n",
                "ops.nix": "safe\n",
                "backup.nix": "retention = 7;\n",
            }
        )
        self.commit_snapshot(
            {
                "app.nix": "kept\n",
                "ops.nix": "security.enable = true; # privileged: true\n",
                "backup.nix": "prune = true;\n",
            }
        )
        result = self.route_json()
        self.assertEqual(result["level"], "high")
        self.assertTrue(result["backup"])
        self.assertEqual(result["rules"], ["security", "backup"])
        matched = self.matched_summary(result)
        self.assertIn(
            ("security", "keyword", "openFirewall", "app.nix", "removed"),
            matched,
        )
        self.assertIn(
            ("security", "keyword", "privileged: true", "ops.nix", "added"),
            matched,
        )
        self.assertIn(
            ("backup", "keyword", "retention", "backup.nix", "removed"),
            matched,
        )
        self.assertIn(
            ("backup", "keyword", "prune", "backup.nix", "added"),
            matched,
        )

    def test_backup_match_alone_sets_high_and_backup_true(self):
        self.commit_base({"README.md": "base\n"})
        self.commit_snapshot({"services/restic.nix": "prune = true;\n"})
        result = self.route_json()
        self.assertEqual(result["level"], "high")
        self.assertTrue(result["backup"])
        self.assertEqual(result["rules"], ["backup"])

    def test_rename_matches_the_old_path(self):
        self.commit_base({"hosts/firewall.nix": "safe\n"})
        (self.repo / "archive").mkdir()
        self.git("mv", "hosts/firewall.nix", "archive/notes.txt")
        self.git("commit", "-m", "rename")
        self.snapshot = self.git("rev-parse", "HEAD").strip()
        result = self.route_json()
        self.assertEqual(result["level"], "high")
        self.assertEqual(result["rules"], ["security"])
        self.assertIn(
            (
                "security",
                "path",
                "**/firewall*",
                "hosts/firewall.nix",
                None,
            ),
            self.matched_summary(result),
        )

    def test_delete_matches_the_old_path(self):
        self.commit_base({"config/sops-secret.yaml": "safe\n"})
        self.commit_snapshot({"config/sops-secret.yaml": None})
        result = self.route_json()
        self.assertEqual(result["level"], "high")
        self.assertEqual(result["rules"], ["security"])
        self.assertIn(
            (
                "security",
                "path",
                "**/sops*",
                "config/sops-secret.yaml",
                None,
            ),
            self.matched_summary(result),
        )

    def test_ignored_generated_files_skip_paths_and_keywords(self):
        self.commit_base({"generated/firewall.nix": "safe\n"})
        self.commit_snapshot(
            {"generated/firewall.nix": "openFirewall = true;\n"}
        )
        result = self.route_json()
        self.assertEqual(result["level"], "standard")
        self.assertFalse(result["backup"])
        self.assertEqual(result["rules"], [])
        self.assertEqual(result["matched"], [])

    def test_binary_files_match_by_path_without_crashing(self):
        manifest = """version: 2
risk:
  security:
    paths: ["**/blob.bin"]
    keywords: ["openFirewall"]
"""
        self.commit_base(
            {"secrets/blob.bin": b"\x00\x01safe"},
            manifest=manifest,
        )
        self.commit_snapshot({"secrets/blob.bin": b"\x00\x02openFirewall"})
        result = self.route_json()
        self.assertEqual(result["level"], "high")
        self.assertEqual(result["rules"], ["security"])
        matched = self.matched_summary(result)
        self.assertIn(
            ("security", "path", "**/blob.bin", "secrets/blob.bin", None),
            matched,
        )
        self.assertFalse(
            any(item["kind"] == "keyword" for item in result["matched"])
        )

    def test_explicit_manifest_file_can_be_used(self):
        self.commit_base({"README.md": "base\n"}, manifest=None)
        self.commit_snapshot({"hosts/firewall.nix": "safe\n"})
        manifest = Path(self.temp.name) / "risk.yaml"
        manifest.write_text(
            "version: 2\nrisk:\n  security:\n    paths:\n"
            '      - "**/firewall*"\n',
            encoding="utf-8",
        )
        result = self.route_json("--manifest", str(manifest))
        self.assertEqual(result["level"], "high")
        self.assertEqual(result["rules"], ["security"])

    def test_invalid_risk_section_fails(self):
        self.commit_base(
            {"README.md": "base\n"},
            manifest="version: 2\nrisk:\n  security: not-a-mapping\n",
        )
        self.commit_snapshot({"README.md": "changed\n"})
        process = self.route(expect=2)
        self.assertIn("risk_route: RiskError:", process.stderr)


if __name__ == "__main__":
    unittest.main()
