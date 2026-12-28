import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INSTALL = REPO / "install"
MODEL_A = "opencode-go/model-a"
MODEL_B = "opencode-go/model-b"


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.kit = self.root / "kit"
        self.bin = self.root / "bin"
        self.capture = self.root / "captured"
        self.log = self.root / "omnigent.log"
        self.opencode_log = self.root / "opencode.log"
        (self.kit / "scripts").mkdir(parents=True)
        (self.kit / "agents").mkdir()
        self.bin.mkdir()
        self.capture.mkdir()
        shutil.copy2(INSTALL, self.kit / "install")
        self.copy_role("builder")
        self.write_stubs()
        self.env = dict(os.environ)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env.get("PATH", "")
        self.env["STUB_OMNIGENT_LOG"] = str(self.log)
        self.env["STUB_OPENCODE_LOG"] = str(self.opencode_log)
        self.env["STUB_CAPTURE_DIR"] = str(self.capture)
        self.env["STUB_OPENCODE_MODELS"] = (
            MODEL_A + "\n" + MODEL_B + "\n"
        )
        self.env["STUB_READINESS"] = json.dumps(
            {"opencode-native": True, "claude-sdk": True}
        )
        self.env["STUB_VARIANTS"] = json.dumps(
            {
                MODEL_A: ["low", "high", "max"],
                MODEL_B: ["low", "high", "max"],
            }
        )
        self.env["STUB_AGENT_IDS"] = json.dumps(
            {
                "builder": {"id": "id-builder", "version": 1},
                "conductor": {"id": "id-conductor", "version": 1},
            }
        )
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=opencode-native
BUILD_MODEL=opencode-go/model-a
BUILD_EFFORT=high
BUILD_VENDOR=test-vendor
"""
        )

    def copy_role(self, role):
        target = self.kit / "agents" / role
        target.mkdir(parents=True)
        for name in ("config.yaml", "prompt.md"):
            shutil.copy2(REPO / "agents" / role / name, target / name)

    def write_stubs(self):
        omnigent = self.bin / "omnigent"
        omnigent.write_text(
            f"""#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path
args = sys.argv[1:]
log = os.environ.get("STUB_OMNIGENT_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(args) + "\\n")
if args[:2] == ["agent", "add"]:
    capture = os.environ.get("STUB_CAPTURE_DIR")
    if capture:
        dest = Path(capture) / f"agent-{{len(list(Path(capture).iterdir()))}}"
        shutil.copytree(args[2], dest)
    sys.exit(0)
sys.exit(1)
""",
            encoding="utf-8",
        )
        opencode = self.bin / "opencode"
        opencode.write_text(
            f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
log = os.environ.get("STUB_OPENCODE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(" ".join(args) + "\\n")
if args != ["models", "--standalone"]:
    print("managed opencode service unavailable", file=sys.stderr)
    sys.exit(1)
print(os.environ.get("STUB_OPENCODE_MODELS", ""))
sys.exit(0)
""",
            encoding="utf-8",
        )
        claude = self.bin / "claude"
        claude.write_text(
            f"""#!{sys.executable}
import sys
print("ok")
sys.exit(0)
""",
            encoding="utf-8",
        )
        for executable in (omnigent, opencode, claude):
            executable.chmod(0o755)
        (self.kit / "scripts" / "harness_ready.py").write_text(
            """import os
print(os.environ.get("STUB_READINESS", "{}"))
""",
            encoding="utf-8",
        )
        (self.kit / "scripts" / "agent_ids.py").write_text(
            """import os
print(os.environ.get("STUB_AGENT_IDS", "{}"))
""",
            encoding="utf-8",
        )
        (self.kit / "scripts" / "opencode_variants.py").write_text(
            """import json, os, sys
variants = json.loads(os.environ.get("STUB_VARIANTS", "{}"))
model = sys.argv[1]
if model not in variants:
    print(f"opencode_variants: LookupError: model {model!r} not found", file=sys.stderr)
    sys.exit(1)
for variant in variants[model]:
    print(variant)
""",
            encoding="utf-8",
        )

    def write_tiers(self, text):
        (self.kit / "tiers.env").write_text(text.lstrip(), encoding="utf-8")

    def run_install(self, *args):
        return subprocess.run(
            [str(self.kit / "install"), *args],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )

    def captured_agents(self):
        configs = {}
        for directory in sorted(self.capture.iterdir()):
            config = (directory / "config.yaml").read_text(encoding="utf-8")
            name_line = next(
                line for line in config.splitlines() if line.startswith("name: ")
            )
            configs[name_line.split(": ", 1)[1]] = {
                "config": config,
                "prompt": (directory / "prompt.md").read_text(encoding="utf-8"),
            }
        return configs

    def install_records(self):
        path = self.kit / "state" / "installs.jsonl"
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_opencode_effort_builds_suffixed_model_and_reports_applied_effort(self):
        process = self.run_install()
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        self.assertIn(
            f"preflight: ok   tier build: opencode-native {MODEL_A}#high effort high",
            process.stdout,
        )
        agents = self.captured_agents()
        config = agents["builder"]["config"]
        self.assertIn(f"model: {MODEL_A}#high", config)
        self.assertIn("reasoning_effort: high", config)
        self.assertIn(f"{MODEL_A}#high effort high", config)
        records = self.install_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["model"], f"{MODEL_A}#high")
        self.assertEqual(records[0]["effort"], "high")

    def test_opencode_default_sends_base_model_and_reports_default(self):
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=opencode-native
BUILD_MODEL=opencode-go/model-a
BUILD_EFFORT=default
BUILD_VENDOR=test-vendor
"""
        )
        process = self.run_install()
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        config = self.captured_agents()["builder"]["config"]
        self.assertIn(f"model: {MODEL_A}\n", config)
        self.assertNotIn(f"{MODEL_A}#", config)
        self.assertRegex(config, r"(?m)^  reasoning_effort: *$")
        self.assertIn(f"{MODEL_A} effort default", config)
        records = self.install_records()
        self.assertEqual(records[0]["model"], MODEL_A)
        self.assertEqual(records[0]["effort"], "default")

    def test_unsupported_opencode_effort_fails_preflight_before_any_change(self):
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=opencode-native
BUILD_MODEL=opencode-go/model-a
BUILD_EFFORT=medium
BUILD_VENDOR=test-vendor
"""
        )
        process = self.run_install()
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("not a variant", process.stderr)
        self.assertIn("offered: low, high, max", process.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.capture.iterdir()), [])
        self.assertFalse((self.kit / "state").exists())

    def test_opencode_preflight_uses_standalone_model_listing(self):
        process = self.run_install("--dry-run")
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        self.assertIn(
            f"preflight: ok   tier build: opencode-native {MODEL_A}#high effort high",
            process.stdout,
        )
        self.assertEqual(
            self.opencode_log.read_text(encoding="utf-8").splitlines(),
            ["models --standalone"],
        )
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.capture.iterdir()), [])
        self.assertFalse((self.kit / "state").exists())

    def test_missing_opencode_model_fails_preflight_before_any_change(self):
        self.env["STUB_OPENCODE_MODELS"] = MODEL_B + "\n"
        process = self.run_install()
        self.assertNotEqual(process.returncode, 0)
        self.assertIn(
            f"tier build: model {MODEL_A} on opencode-native: '{MODEL_A}' "
            "is not in `opencode models --standalone`",
            process.stderr,
        )
        self.assertEqual(
            self.opencode_log.read_text(encoding="utf-8").splitlines(),
            ["models --standalone"],
        )
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.capture.iterdir()), [])
        self.assertFalse((self.kit / "state").exists())

    def test_claude_sdk_keeps_plain_model_and_reports_effort(self):
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=claude-sdk
BUILD_MODEL=test-claude-model
BUILD_EFFORT=high
BUILD_VENDOR=anthropic
"""
        )
        process = self.run_install()
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        config = self.captured_agents()["builder"]["config"]
        self.assertIn("model: test-claude-model", config)
        self.assertNotIn("#high", config)
        self.assertIn("reasoning_effort: high", config)
        records = self.install_records()
        self.assertEqual(records[0]["model"], "test-claude-model")
        self.assertEqual(records[0]["effort"], "high")

    def test_claude_sdk_rejects_default_effort_before_any_change(self):
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=claude-sdk
BUILD_MODEL=test-claude-model
BUILD_EFFORT=default
BUILD_VENDOR=anthropic
"""
        )
        process = self.run_install()
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("effort 'default' is not one of", process.stderr)
        self.assertFalse(self.log.exists())
        self.assertFalse((self.kit / "state").exists())

    def test_roster_reports_suffixed_model_and_applied_effort(self):
        self.copy_role("conductor")
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=opencode-native
BUILD_MODEL=opencode-go/model-a
BUILD_EFFORT=high
BUILD_VENDOR=test-vendor
AGENT_conductor=conductor:conduct
CONDUCT_HARNESS=opencode-native
CONDUCT_MODEL=opencode-go/model-a
CONDUCT_EFFORT=low
CONDUCT_VENDOR=test-vendor
"""
        )
        process = self.run_install()
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        agents = self.captured_agents()
        roster = agents["conductor"]["prompt"]
        self.assertIn(
            f"| `builder` | `id-builder` | builder | build | opencode-native | "
            f"`{MODEL_A}#high` | high | test-vendor |",
            roster,
        )
        records = self.install_records()
        self.assertEqual(
            [(record["name"], record["model"], record["effort"]) for record in records],
            [
                ("builder", f"{MODEL_A}#high", "high"),
                ("conductor", f"{MODEL_A}#low", "low"),
            ],
        )

    def conductor_only_tiers(self):
        self.copy_role("conductor")
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=opencode-native
BUILD_MODEL=opencode-go/model-a
BUILD_EFFORT=high
BUILD_VENDOR=test-vendor
AGENT_conductor=conductor:conduct
CONDUCT_HARNESS=opencode-native
CONDUCT_MODEL=opencode-go/model-a
CONDUCT_EFFORT=low
CONDUCT_VENDOR=test-vendor
"""
        )

    def test_conductor_only_roster_uses_latest_matching_install_record(self):
        self.conductor_only_tiers()
        state = self.kit / "state"
        state.mkdir()
        records = [
            {
                "name": "builder",
                "id": "id-builder",
                "version": "1",
                "model": f"{MODEL_A}#low",
                "effort": "low",
            },
            {
                "name": "builder",
                "id": "id-builder",
                "version": "1",
                "model": f"{MODEL_B}#medium",
                "effort": "medium",
            },
            {
                "name": "builder",
                "id": "other-id",
                "version": "2",
                "model": f"{MODEL_A}#high",
                "effort": "high",
            },
        ]
        (state / "installs.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        process = self.run_install("conductor")
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        agents = self.captured_agents()
        self.assertEqual(list(agents), ["conductor"])
        roster = agents["conductor"]["prompt"]
        self.assertIn(
            f"| `builder` | `id-builder` | builder | build | opencode-native | "
            f"`{MODEL_B}#medium` | medium | test-vendor | "
            "(not reinstalled with this conductor)",
            roster,
        )

    def test_conductor_only_roster_without_record_defaults_opencode_effort(self):
        self.conductor_only_tiers()
        process = self.run_install("conductor")
        self.assertEqual(
            process.returncode,
            0,
            f"stdout: {process.stdout}\nstderr: {process.stderr}",
        )
        roster = self.captured_agents()["conductor"]["prompt"]
        self.assertIn(
            f"| `builder` | `id-builder` | builder | build | opencode-native | "
            f"`{MODEL_A}` | default | test-vendor | "
            "(not reinstalled with this conductor)",
            roster,
        )
        self.assertNotIn(
            f"| `builder` | `id-builder` | builder | build | opencode-native | "
            f"`{MODEL_A}` | high | test-vendor |",
            roster,
        )

    def roster_rows(self):
        prompt = self.captured_agents()["conductor"]["prompt"]
        rows = {}
        for line in prompt.splitlines():
            cells = [cell.strip().strip("`") for cell in line.split("|")]
            if len(cells) > 8 and cells[2].startswith("id-"):
                rows[cells[1]] = {
                    "harness": cells[5],
                    "model": cells[6],
                    "effort": cells[7],
                    "vendor": cells[8],
                }
        return rows

    def write_records(self, *records):
        state = self.kit / "state"
        state.mkdir()
        (state / "installs.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )

    def test_conductor_only_roster_reports_default_for_unsuffixed_record(self):
        self.conductor_only_tiers()
        self.write_records(
            {
                "name": "builder",
                "id": "id-builder",
                "version": "1",
                "harness": "opencode-native",
                "model": MODEL_B,
                "effort": "high",
            }
        )
        process = self.run_install("conductor")
        self.assertEqual(process.returncode, 0, process.stderr)
        row = self.roster_rows()["builder"]
        self.assertEqual((row["model"], row["effort"]), (MODEL_B, "default"))

    def multi_worker_tiers(self):
        self.copy_role("conductor")
        self.copy_role("critic")
        self.copy_role("scout")
        self.env["STUB_AGENT_IDS"] = json.dumps(
            {
                name: {"id": f"id-{name}", "version": 1}
                for name in ("builder", "critic", "scout", "conductor")
            }
        )
        self.write_tiers(
            """
AGENT_builder=builder:build
BUILD_HARNESS=opencode-native
BUILD_MODEL=opencode-go/model-a
BUILD_EFFORT=high
BUILD_VENDOR=test-vendor
AGENT_critic=critic:review
REVIEW_HARNESS=claude-sdk
REVIEW_MODEL=test-claude-model
REVIEW_EFFORT=high
REVIEW_VENDOR=anthropic
AGENT_scout=scout:explore
EXPLORE_HARNESS=opencode-native
EXPLORE_MODEL=opencode-go/model-b
EXPLORE_EFFORT=low
EXPLORE_VENDOR=test-vendor
AGENT_conductor=conductor:conduct
CONDUCT_HARNESS=opencode-native
CONDUCT_MODEL=opencode-go/model-a
CONDUCT_EFFORT=low
CONDUCT_VENDOR=test-vendor
"""
        )

    def assert_roster_values(self, expected):
        rows = self.roster_rows()
        self.assertEqual(
            {name: (row["harness"], row["model"], row["effort"]) for name, row in rows.items()},
            expected,
        )

    def test_unrecorded_workers_do_not_inherit_the_previous_roster_row(self):
        self.multi_worker_tiers()
        process = self.run_install("conductor")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assert_roster_values(
            {
                "builder": ("opencode-native", MODEL_A, "default"),
                "critic": ("claude-sdk", "test-claude-model", "high"),
                "scout": ("opencode-native", MODEL_B, "default"),
            }
        )

    def test_unrecorded_workers_do_not_inherit_a_worker_installed_in_this_run(self):
        self.multi_worker_tiers()
        process = self.run_install("builder", "conductor")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assert_roster_values(
            {
                "builder": ("opencode-native", f"{MODEL_A}#high", "high"),
                "critic": ("claude-sdk", "test-claude-model", "high"),
                "scout": ("opencode-native", MODEL_B, "default"),
            }
        )

    def test_unrecorded_worker_does_not_inherit_a_recorded_row(self):
        self.multi_worker_tiers()
        self.write_records(
            {
                "name": "critic",
                "id": "id-critic",
                "version": "1",
                "harness": "claude-sdk",
                "model": "test-claude-recorded",
                "effort": "medium",
            }
        )
        process = self.run_install("conductor")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assert_roster_values(
            {
                "builder": ("opencode-native", MODEL_A, "default"),
                "critic": ("claude-sdk", "test-claude-recorded", "medium"),
                "scout": ("opencode-native", MODEL_B, "default"),
            }
        )


if __name__ == "__main__":
    unittest.main()
