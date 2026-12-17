"""Gate 1 model switch in ticket-flow: the engine only points to a `launch-handoff` skill (a layer provides it; the
procedure names a tool the public repo may not mention), keeps the manual offer once as the fallback, and honours
"keep". Wording checks only: prompt text cannot be behaviour-tested."""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
FULL_OPS = os.path.join(ROOT, "core", "skills", "ticket-flow", "full-ops.md")
HANDOFF = os.path.join(ROOT, "core", "skills", "session-handoff", "SKILL.md")
TIERS = os.path.join(ROOT, "adapters", "opencode", "tiers.json")


def flat(path):
    with open(path, encoding="utf-8") as f:
        return re.sub(r"\s+", " ", f.read()).lower()


class LaunchPointer(unittest.TestCase):
    def setUp(self):
        text = flat(FULL_OPS)
        self.models = text[text.index("## models"):text.index("## run record")]

    def test_gate_1_points_to_the_launch_skill_when_installed(self):  # criterion 1
        self.assertIn("`launch-handoff` skill is installed", self.models)
        self.assertIn("follow it", self.models)

    def test_keep_means_no_launch_and_stage_2(self):  # criterion 2
        self.assertIn("\"keep\"", self.models)
        self.assertIn("no launch", self.models)

    def test_manual_offer_is_kept_once_as_the_fallback_with_the_reason(self):  # criterion 3
        for needle in ("fallback", "/clear", "/model", "say why", "copy-paste prompt"):
            self.assertIn(needle, self.models)
        self.assertEqual(self.models.count("copy-paste prompt"), 1, "the manual text must live once, not twice")

    def test_no_offer_rules_survive(self):  # criterion 7 (stage-to-model: unsure = no switch)
        self.assertIn("unsure which model", self.models)
        self.assertIn("already on the balanced model", self.models)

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
