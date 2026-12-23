"""A handoff can start the next session through a `launch-handoff` skill (a layer provides it; the procedure names a
tool the public repo may not mention), and no tier pins the orchestrator to one provider."""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
HANDOFF = os.path.join(ROOT, "core", "skills", "session-handoff", "SKILL.md")
TIERS = os.path.join(ROOT, "adapters", "opencode", "tiers.json")


def flat(path):
    with open(path, encoding="utf-8") as f:
        return re.sub(r"\s+", " ", f.read()).lower()


class LaunchPointer(unittest.TestCase):
    def test_session_handoff_points_to_the_launch_skill(self):
        self.assertIn("`launch-handoff`", flat(HANDOFF))

    def test_the_balanced_tier_stays_empty_so_the_orchestrator_is_not_pinned(self):
        # install.py writes `model:` into every OpenCode agent of a tier, flow-ticket included; a public file must not
        # hardcode one provider. The launch skill does not read this file.
        with open(TIERS, encoding="utf-8") as f:
            tiers = json.load(f)
        self.assertEqual(tiers["balanced"], "")


if __name__ == "__main__":
    unittest.main()
