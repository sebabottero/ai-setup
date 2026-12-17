import json, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "adapters", "claude", "hooks"))
sys.path.insert(0, os.path.join(ROOT, "adapters", "claude"))
import context_notice, usage_report


def turn(context, model="claude-opus-5-5"):
    return {"type": "assistant", "message": {"model": model, "usage": {
        "input_tokens": 10, "cache_read_input_tokens": context - 10, "cache_creation_input_tokens": 0,
        "output_tokens": 5}}}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def transcript(self, *contexts):
        path = os.path.join(self.dir, "t.jsonl")
        with open(path, "w") as f:
            for c in contexts:
                f.write(json.dumps(turn(c)) + "\n")
        return path


class GuardReport(unittest.TestCase):
    def test_summary_counts_decisions_and_top_rules(self):
        path = os.path.join(tempfile.mkdtemp(), "guard.log")
        with open(path, "w") as f:
            f.write("2026-10-28T10:00:00\tbash\task\tgit push *\n2026-10-28T10:01:00\tbash\task\tgit push *\n"
                    "2026-10-28T10:02:00\tbash\tdeny\tsecret\n2026-10-28T10:03:00\tbash\tallow\t-\nnot a log line\n")
        s = usage_report.guard_summary(path)
        self.assertEqual((s["ask"], s["deny"], s["allow"]), (2, 1, 1))
        self.assertEqual(s["rules"].most_common(1), [("git push *", 2)])

    def test_missing_log_is_none(self):
        self.assertIsNone(usage_report.guard_summary(os.path.join(tempfile.mkdtemp(), "nope.log")))


class ContextNotice(Base):
    def notice(self, path, session="s1"):
        return context_notice.notice(path, session, self.dir)

    def test_silent_below_threshold(self):
        self.assertIsNone(self.notice(self.transcript(40_000, 99_000)))

    def test_warns_above_threshold_once(self):
        path = self.transcript(120_000, 160_000)
        self.assertIn("160k", self.notice(path))
        self.assertIsNone(self.notice(path))  # same band: no nagging

    def test_warns_again_after_next_step(self):
        self.assertIn("160k", self.notice(self.transcript(160_000)))
        self.assertIn("215k", self.notice(self.transcript(215_000)))

    def test_sessions_are_independent(self):
        path = self.transcript(160_000)
        self.assertIsNotNone(self.notice(path, "a"))
        self.assertIsNotNone(self.notice(path, "b"))

    def test_bad_input_is_silent(self):
        self.assertIsNone(self.notice(os.path.join(self.dir, "missing.jsonl")))
        self.assertIsNone(self.notice(None))

    def test_env_overrides_thresholds(self):
        os.environ["CLAUDE_CONTEXT_NOTICE_START"] = "50000"
        os.environ["CLAUDE_CONTEXT_NOTICE_STEP"] = "10000"
        try:
            self.assertIn("60k", self.notice(self.transcript(60_000)))
            self.assertIn("70k", self.notice(self.transcript(70_000)))
        finally:
            del os.environ["CLAUDE_CONTEXT_NOTICE_START"], os.environ["CLAUDE_CONTEXT_NOTICE_STEP"]

    def test_invalid_env_falls_back_to_defaults(self):
        os.environ["CLAUDE_CONTEXT_NOTICE_START"] = "abc"
        os.environ["CLAUDE_CONTEXT_NOTICE_STEP"] = "-5"
        try:
            self.assertEqual(context_notice.thresholds(), (100_000, 50_000))
        finally:
            del os.environ["CLAUDE_CONTEXT_NOTICE_START"], os.environ["CLAUDE_CONTEXT_NOTICE_STEP"]

    def test_band_resets_after_drop(self):
        self.assertIsNotNone(self.notice(self.transcript(160_000)))
        self.assertIsNone(self.notice(self.transcript(30_000)))  # e.g. after /compact
        self.assertIsNotNone(self.notice(self.transcript(160_000)))

    def test_reads_only_the_tail_of_a_big_transcript(self):
        path = os.path.join(self.dir, "big.jsonl")
        with open(path, "w") as f:
            f.write(json.dumps(turn(999_000)) + "\n")  # old turn, outside the tail
            for _ in range(5000):
                f.write(json.dumps({"type": "user", "message": {"content": "x" * 100}}) + "\n")
            f.write(json.dumps(turn(160_000)) + "\n")
        self.assertGreater(os.path.getsize(path), context_notice.TAIL_BYTES)
        self.assertEqual(context_notice.last_context(path), 160_000)

    def test_tail_without_usage_falls_back_to_full_read(self):
        path = os.path.join(self.dir, "big2.jsonl")
        with open(path, "w") as f:
            f.write(json.dumps(turn(170_000)) + "\n")
            for _ in range(5000):
                f.write(json.dumps({"type": "user", "message": {"content": "x" * 100}}) + "\n")
        self.assertEqual(context_notice.last_context(path), 170_000)

    def test_message_gives_the_exact_action(self):
        msg = self.notice(self.transcript(160_000))
        self.assertIn("`handoff`", msg)
        self.assertIn("/clear", msg)
        self.assertNotIn("\n", msg)

    def test_output_reaches_the_model(self):
        out = context_notice.output("Context is 160k tokens.")
        extra = out["hookSpecificOutput"]
        self.assertEqual(extra["hookEventName"], "UserPromptSubmit")
        self.assertIn("160k", extra["additionalContext"])
        self.assertIn("telling the user", extra["additionalContext"].lower())
        self.assertEqual(out["systemMessage"], "Context is 160k tokens.")


def prompt(content="hi", **extra):
    return {"type": "user", "message": {"role": "user", "content": content}, **extra}


class TurnCap(Base):
    def transcript_of(self, lines):
        path = os.path.join(self.dir, "turns.jsonl")
        with open(path, "w") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")
        return path

    def prompts(self, n):
        return self.transcript_of([prompt() for _ in range(n)])

    def notice(self, path, session="s1"):
        return context_notice.notice(path, session, self.dir)

    def test_counts_only_real_user_prompts(self):
        path = self.transcript_of([
            prompt("typed"), prompt([{"type": "text", "text": "with image"}]),
            prompt([{"type": "tool_result", "content": "ok"}]),  # tool output, not a turn
            prompt("injected", isMeta=True), prompt("subagent", isSidechain=True),
            prompt("<task-notification>", origin={"kind": "task-notification"}),
            prompt("summary", isCompactSummary=True),
            prompt("typed, new format", origin={"kind": "human"}),
            turn(50_000)])
        self.assertEqual(context_notice.user_turns(path), 3)

    def test_turn_failure_keeps_the_token_notice(self):
        bad_state = os.path.join(self.dir, "claude-context-notice-s9-turns")
        os.mkdir(bad_state)  # reading and writing it raises OSError
        path = self.transcript_of([prompt() for _ in range(100)] + [turn(160_000)])
        self.assertIn("160k", self.notice(path, "s9"))

    def test_silent_at_99(self):
        self.assertIsNone(self.notice(self.prompts(99)))

    def test_pending_at_100_once(self):
        path = self.prompts(100)
        msg = self.notice(path)
        self.assertIn("next pause", msg)
        self.assertIn("100", msg)
        self.assertIn("launch-handoff", msg)
        self.assertNotIn("\n", msg)
        self.assertIsNone(self.notice(path))  # no nagging
        self.assertIsNone(self.notice(self.prompts(119)))

    def test_hard_cap_at_120_once(self):
        self.assertIn("next pause", self.notice(self.prompts(100)))
        path = self.prompts(120)
        self.assertIn("hand off now", self.notice(path))
        self.assertIsNone(self.notice(path))

    def test_jumping_straight_to_hard_cap(self):
        self.assertIn("hand off now", self.notice(self.prompts(125)))

    def test_env_overrides_cap(self):
        os.environ["CLAUDE_TURN_CAP"] = "10"
        try:
            self.assertIsNone(self.notice(self.prompts(9)))
            self.assertIn("next pause", self.notice(self.prompts(10)))
            self.assertIn("hand off now", self.notice(self.prompts(30)))
        finally:
            del os.environ["CLAUDE_TURN_CAP"]

    def test_invalid_env_falls_back_to_100(self):
        os.environ["CLAUDE_TURN_CAP"] = "abc"
        try:
            self.assertEqual(context_notice.turn_cap(), 100)
        finally:
            del os.environ["CLAUDE_TURN_CAP"]

    def test_sessions_are_independent(self):
        path = self.prompts(100)
        self.assertIsNotNone(self.notice(path, "a"))
        self.assertIsNotNone(self.notice(path, "b"))

    def test_turns_and_tokens_give_one_line(self):
        path = self.transcript_of([prompt() for _ in range(100)] + [turn(160_000)])
        msg = self.notice(path)
        self.assertIn("next pause", msg)
        self.assertIn("160k", msg)
        self.assertNotIn("\n", msg)

    def test_token_notice_unaffected_below_cap(self):
        path = self.transcript_of([prompt() for _ in range(5)] + [turn(160_000)])
        self.assertNotIn("Turn", self.notice(path))


class UsageReport(Base):
    def test_summary(self):
        path = self.transcript(40_000, 200_000)
        s = usage_report.summarize([path])
        self.assertEqual(s["sessions"], 1)
        self.assertEqual(s["over_150k"], 1)
        self.assertEqual(s["models"]["claude-opus-5-5"], 2)
        self.assertEqual(s["max_context"], 200_000)


if __name__ == "__main__":
    unittest.main()
