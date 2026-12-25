import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("build_claim.py").resolve()


class BuildClaimTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def manifest(self, text):
        path = self.root / "factory.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def run_check(self, manifest, command, expect):
        process = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "check",
                "--manifest",
                str(manifest),
                "--command",
                command,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            process.returncode,
            expect,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        return process

    def test_globs_and_excludes_match_the_full_command(self):
        manifest = self.manifest(
            """\
version: 2
claims:
  build:
    commands:
      - "nix build*"
      - "task check*"
    exclude:
      - "task check:quick*"
      - "git diff --check*"
"""
        )
        result = json.loads(
            self.run_check(manifest, "nix build .#checks.x --no-link", 0).stdout
        )
        self.assertTrue(result["covered"])
        self.assertEqual(result["matched"], "nix build*")
        self.assertIsNone(result["excluded_by"])

        result = json.loads(
            self.run_check(manifest, "  task check  ", 0).stdout
        )
        self.assertEqual(result["command"], "task check")
        self.assertEqual(result["matched"], "task check*")

        result = json.loads(
            self.run_check(manifest, "task check:quick", 1).stdout
        )
        self.assertFalse(result["covered"])
        self.assertEqual(result["excluded_by"], "task check:quick*")

        result = json.loads(
            self.run_check(manifest, "git diff --check", 1).stdout
        )
        self.assertFalse(result["covered"])
        self.assertEqual(result["excluded_by"], "git diff --check*")

        for command in ("nix flake check", "echo nix build", "task checkx"):
            with self.subTest(command=command):
                result = json.loads(
                    self.run_check(manifest, command, 0 if command == "task checkx" else 1).stdout
                )
                self.assertEqual(result["covered"], command == "task checkx")

    def test_flow_lists_quotes_comments_and_absent_section(self):
        manifest = self.manifest(
            """\
version: 2
claims:
  build:
    commands: ["make build*", 'just test?'] # inline comment
    exclude: []
"""
        )
        result = json.loads(
            self.run_check(manifest, "make build-release", 0).stdout
        )
        self.assertEqual(result["matched"], "make build*")
        result = json.loads(self.run_check(manifest, "just test1", 0).stdout)
        self.assertEqual(result["matched"], "just test?")

        no_claims = self.manifest("version: 2\ncheck:\n  command: test\n")
        result = json.loads(
            self.run_check(no_claims, "make build-release", 1).stdout
        )
        self.assertFalse(result["covered"])

        other_claims = self.manifest("version: 2\nclaims:\n  other: {}\n")
        result = json.loads(
            self.run_check(other_claims, "make build-release", 1).stdout
        )
        self.assertFalse(result["covered"])

    def test_wrapped_commands_match_the_bare_command_and_report_run(self):
        manifest = self.manifest(
            """\
version: 2
dev_environment:
  command_prefix: nix develop -c
  apply_to_check: false
claims:
  build:
    commands:
      - "nix build*"
    exclude:
      - "nix build --fast*"
"""
        )
        cases = [
            ("nix build .#x", None, None),
            ("timeout 600 nix build .#x", 600, None),
            ("nix develop -c nix build .#x", None, "nix develop -c"),
            (
                "nix develop -c timeout 600 nix build .#x",
                600,
                "nix develop -c",
            ),
            (
                "timeout 600 nix develop -c nix build .#x",
                600,
                "nix develop -c",
            ),
        ]
        for command, timeout, prefix in cases:
            with self.subTest(command=command):
                result = json.loads(
                    self.run_check(manifest, command, 0).stdout
                )
                self.assertTrue(result["covered"])
                self.assertEqual(result["command"], "nix build .#x")
                self.assertEqual(result["run"], command)
                self.assertEqual(result["matched"], "nix build*")
                self.assertEqual(result["timeout"], timeout)
                self.assertEqual(result["prefix"], prefix)

        result = json.loads(
            self.run_check(
                manifest, "timeout 600 nix build --fast .#x", 1
            ).stdout
        )
        self.assertFalse(result["covered"])
        self.assertEqual(result["command"], "nix build --fast .#x")
        self.assertEqual(result["excluded_by"], "nix build --fast*")

        no_prefix = self.manifest(
            """\
version: 2
claims:
  build:
    commands: ["nix build*"]
"""
        )
        result = json.loads(
            self.run_check(no_prefix, "nix develop -c nix build .#x", 1).stdout
        )
        self.assertFalse(result["covered"])
        result = json.loads(
            self.run_check(no_prefix, "timeout 600 nix build .#x", 0).stdout
        )
        self.assertEqual(result["command"], "nix build .#x")
        self.assertEqual(result["timeout"], 600)

    def grammar_manifest(self):
        return self.manifest(
            """\
version: 2
dev_environment:
  command_prefix: nix develop -c
claims:
  build:
    commands: ["nix build*"]
    exclude: ["shellcheck *", "nix build --dry-run*"]
"""
        )

    def test_leading_cd_is_a_grantable_wrapper(self):
        manifest = self.grammar_manifest()
        cases = [
            ("cd .worktrees/issue-1 && timeout 600 nix build .#x",
             ".worktrees/issue-1", 600, None),
            ("cd '/a b/c' && nix build .#x", "/a b/c", None, None),
            ('cd "$PWD/w" && nix develop -c timeout 600 nix build .#x',
             "$PWD/w", 600, "nix develop -c"),
        ]
        for command, cwd, timeout, prefix in cases:
            with self.subTest(command=command):
                result = json.loads(self.run_check(manifest, command, 0).stdout)
                self.assertTrue(result["grantable"])
                self.assertIsNone(result["refusal"])
                self.assertEqual(result["command"], "nix build .#x")
                self.assertEqual(result["run"], command)
                self.assertEqual(result["cwd"], cwd)
                self.assertEqual(result["timeout"], timeout)
                self.assertEqual(result["prefix"], prefix)
        for command in (
            "cd w && git status",
            "cd w && timeout 60 nix build --dry-run .#x",
        ):
            with self.subTest(command=command):
                result = json.loads(self.run_check(manifest, command, 1).stdout)
                self.assertFalse(result["covered"])
                self.assertFalse(result["grantable"])

    def test_compound_commands_are_judged_by_part_and_not_grantable(self):
        manifest = self.grammar_manifest()
        x, y = "nix build .#x", "nix build .#y"
        cases = [
            ("shellcheck a && nix build .#x", [x]),
            ("nix build .#x && shellcheck a", [x]),
            ("cd w && git status && timeout 600 nix build .#x", [x]),
            ("cd a && cd b && nix build .#x", [x]),
            ("cd w; nix develop -c timeout 600 nix build .#x", [x]),
            ("nix build .#x || true", [x]),
            ("nix build .#x | tail -5", [x]),
            ("nix build .#x &", [x]),
            ("git status\nnix build .#x", [x]),
            ("nix build .#x; nix build .#y", [x, y]),
            ("(cd w && nix build .#x)", [x]),
            ("if true; then nix build .#x; fi", [x]),
        ]
        for command, parts in cases:
            with self.subTest(command=command):
                result = json.loads(self.run_check(manifest, command, 0).stdout)
                self.assertEqual(result["covered_parts"], parts)
                self.assertTrue(result["compound"])
                self.assertFalse(result["grantable"])
                self.assertIn("compound", result["refusal"])
                # The documented recovery: each part alone is grantable.
                for part in result["covered_parts"]:
                    alone = json.loads(
                        self.run_check(
                            manifest, f"cd w && timeout 600 {part}", 0
                        ).stdout
                    )
                    self.assertTrue(alone["grantable"])
        for command in (
            "shellcheck a && git status",
            "shellcheck a; nix build --dry-run .#x",
            "echo 'a && nix build .#x'",
        ):
            with self.subTest(command=command):
                result = json.loads(self.run_check(manifest, command, 1).stdout)
                self.assertFalse(result["covered"])
        for command in (
            "nix build .#x > log 2>&1",
            "nix build .#x &> log",
            "nix build --expr 'a: b; c && d'",
            "nix build $(cat a; cat b)",
        ):
            with self.subTest(command=command):
                result = json.loads(self.run_check(manifest, command, 0).stdout)
                self.assertFalse(result["compound"])
                self.assertTrue(result["grantable"])

    def test_other_timeout_forms_are_covered_but_not_grantable(self):
        manifest = self.grammar_manifest()
        for wrapper in (
            "timeout 0",
            "timeout 10m",
            "timeout -k 5 600",
            "timeout --signal=INT 600",
        ):
            with self.subTest(wrapper=wrapper):
                result = json.loads(
                    self.run_check(manifest, f"{wrapper} nix build .#x", 0).stdout
                )
                self.assertEqual(result["command"], "nix build .#x")
                self.assertTrue(result["covered"])
                self.assertFalse(result["grantable"])
                self.assertIn("timeout <seconds>", result["refusal"])
        self.run_check(manifest, "timeout 10m shellcheck a", 1)

    def test_valid_yaml_indentless_lists_trailing_comma_and_multiline_flow(self):
        indentless = self.manifest(
            """\
version: 2
claims:
  build:
    commands:
    - "nix build*"
    - "make build*"
    exclude:
    - "git diff --check*"
"""
        )
        result = json.loads(
            self.run_check(indentless, "nix build .#x", 0).stdout
        )
        self.assertEqual(result["matched"], "nix build*")
        result = json.loads(
            self.run_check(indentless, "git diff --check", 1).stdout
        )
        self.assertEqual(result["excluded_by"], "git diff --check*")

        trailing = self.manifest(
            """\
version: 2
claims:
  build:
    commands: ["nix build*", "make build*",]
"""
        )
        result = json.loads(
            self.run_check(trailing, "make build-release", 0).stdout
        )
        self.assertEqual(result["matched"], "make build*")

        multiline = self.manifest(
            """\
version: 2
claims:
  build:
    commands: [
      "nix build*",
      "make build*",
    ]
    exclude: [
      "git diff --check*",
    ]
"""
        )
        result = json.loads(
            self.run_check(multiline, "nix build .#x", 0).stdout
        )
        self.assertEqual(result["matched"], "nix build*")
        result = json.loads(
            self.run_check(multiline, "git diff --check", 1).stdout
        )
        self.assertEqual(result["excluded_by"], "git diff --check*")

    def test_bad_manifest_and_command_are_refused(self):
        bad_manifests = [
            "version: 2\nclaims:\n  build: nope\n",
            "version: 2\nclaims:\n  build:\n    exclude:\n      - x\n",
            "version: 2\nclaims:\n  build:\n    commands: nope\n",
            "version: 2\nclaims:\n  build:\n    commands:\n      - [1]\n",
            "version: 2\nclaims:\n  build:\n    commands:\n      - ''\n",
            "version: 2\nclaims:\n  build:\n    commands: []\n    extra: x\n",
        ]
        for text in bad_manifests:
            with self.subTest(text=text):
                path = self.manifest(text)
                process = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPT),
                        "check",
                        "--manifest",
                        str(path),
                        "--command",
                        "x",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(process.returncode, 2, process.stderr)
                self.assertIn("build_claim:", process.stderr)
        good = self.manifest(
            "version: 2\nclaims:\n  build:\n    commands: ['x*']\n"
        )
        process = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "check",
                "--manifest",
                str(good),
                "--command",
                "  ",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(process.returncode, 2)
        missing = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "check",
                "--manifest",
                str(self.root / "missing.yaml"),
                "--command",
                "x",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
