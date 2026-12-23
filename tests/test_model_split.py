"""`run_json.py update --session auto` across two sessions of one ticket. ticket-flow no longer calls the script
(no model switch, no run record); the script stays, so its behaviour stays tested."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
import outcomes

RUN_JSON = os.path.join(ROOT, "core", "guard", "run_json.py")


class SessionAuto(unittest.TestCase):
    def test_session_auto_in_a_new_session_adds_its_id_so_run_json_lists_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            sessions = os.path.join(tmp, "sessions")
            env = {**os.environ, "AI_SETUP_SESSIONS_DIR": sessions}
            ticket = "demo-ticket"

            def call(session_id):
                os.environ["AI_SETUP_SESSIONS_DIR"] = sessions
                try:
                    outcomes.remember_session(tmp, session_id)
                finally:
                    del os.environ["AI_SETUP_SESSIONS_DIR"]
                r = subprocess.run([sys.executable, "-I", RUN_JSON, "update", ticket, "--dev-root", tmp, "--session", "auto"],
                                   cwd=tmp, env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                with open(os.path.join(tmp, "handoffs", ticket, "run.json"), encoding="utf-8") as f:
                    return json.load(f)["sessions"]

            self.assertEqual(call("session-a"), ["session-a"])
            self.assertEqual(call("session-b"), ["session-a", "session-b"])
            self.assertEqual(call("session-b"), ["session-a", "session-b"], "a repeated session id must not be duplicated")


if __name__ == "__main__":
    unittest.main()
