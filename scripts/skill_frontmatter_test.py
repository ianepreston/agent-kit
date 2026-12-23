import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # run with the omnigent CLI's python, which has PyYAML
    yaml = None

KIT = Path(__file__).resolve().parent.parent


def skill_files():
    return sorted(
        p for p in KIT.rglob("SKILL.md")
        if not {".git", ".worktrees", "state"} & set(p.relative_to(KIT).parts)
    )


@unittest.skipIf(yaml is None, "PyYAML not importable; use the omnigent CLI's python")
class SkillFrontmatterTests(unittest.TestCase):
    def test_found_skills(self):
        self.assertTrue(skill_files())

    def test_frontmatter_is_strict_yaml(self):
        for path in skill_files():
            with self.subTest(skill=str(path.relative_to(KIT))):
                lines = path.read_text().split("\n")
                self.assertEqual(lines[0], "---")
                end = lines.index("---", 1)
                meta = yaml.safe_load("\n".join(lines[1:end]))
                self.assertIsInstance(meta, dict)
                for key in ("name", "description"):
                    self.assertIsInstance(meta.get(key), str, key)
                    self.assertTrue(meta[key].strip(), key)
                self.assertEqual(meta["name"], path.parent.name)


if __name__ == "__main__":
    unittest.main()
