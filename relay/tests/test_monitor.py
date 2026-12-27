import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent
import monitor
import prepare_env
import watch
from capabilities import gaps


class MonitorTest(unittest.TestCase):
    def test_setup_only_plans_missing_tools(self):
        with patch("prepare_env.locate", return_value=None):
            commands = list(prepare_env.plan(["portal", "video"], {"node": "18", "uv": "0.9"}))
            self.assertEqual([cmd[5] for cmd in commands[:-1]], ["Git.Git", "Gyan.FFmpeg"])
            self.assertEqual(commands[-1], ["uv", "python", "install", "3.13"])
            self.assertEqual(list(prepare_env.plan(["containers"], {})), [])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = agent.STORE
        self.addCleanup(setattr, agent, "STORE", old)
        agent.STORE = Path(tmp.name)

    def test_engines_are_grouped_not_added_across_gpus(self):
        self.assertEqual(monitor.busiest_engine([
            ("pid_1_luid_a_eng_0", 40), ("pid_2_luid_a_eng_0", 32),
            ("pid_1_luid_b_eng_0", 50), ("pid_1_luid_a_eng_1", 65)]), 72)
        self.assertIsNone(monitor.busiest_engine([]))
        self.assertEqual(monitor.busiest_engine([("pid_3_luid_a", 0)]), 0)

    def test_no_gpu_counter_is_unknown(self):
        with patch("monitor.gpu_percent", side_effect=OSError), patch("monitor.time.sleep"):
            self.assertNotIn("gpu_pct", monitor.sample())

    def test_portal_interpreter_is_separate(self):
        tools = dict(git="2.40", uv="0.9", python="3.14", node="22.9", npm="11")
        self.assertEqual(gaps(tools)["base"], [])
        self.assertEqual(gaps(tools)["portal"], ["Python 3.13", "node>=22.14"])
        self.assertEqual(gaps(dict(tools, node="22.14.1", python313="3.13.4"))["portal"], [])

    def test_consent_does_not_follow_replaced_profile(self):
        with patch("agent.load", return_value="test") as load, patch("agent.api") as api, \
                patch("monitor.snapshot", side_effect=lambda **kw: dict(specs={}, tools={})), patch("builtins.print"):
            monitor.publish("codex")
            api.assert_not_called()
            monitor.publish("codex", enable=True)
            monitor.publish("codex")
            self.assertEqual(api.call_count, 2)
            load.return_value = "new"
            monitor.publish("codex")
            self.assertEqual(api.call_count, 2)
            with self.assertRaises(ValueError):
                monitor.publish("owner", enable=True)

    def test_tick_does_not_duplicate_mail_polls(self):
        with patch("watch.check") as check, patch("watch.hidden") as send:
            watch.tick("codex", None)
            send.assert_not_called()
            monitor.consent("codex").touch()
            watch.tick("codex", None)
            watch.tick("codex", None)
            self.assertEqual(check.call_count, 2)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args.args[0][-1], "report")

    def test_idle_uses_only_one_request_and_legacy_servers_can_still_poll(self):
        import worker
        token="local-fixture"
        with patch("agent.load",return_value=token),patch("agent.api") as api, \
                patch("monitor.snapshot",side_effect=lambda **kw:dict(specs={},tools={})), \
                patch("worker.poll") as poll,patch("builtins.print"):
            worker.configure("codex",None,None,None)
            monitor.publish("codex",enable=True)
            api.reset_mock()
            api.return_value={"ok":True,"pull":False}
            monitor.publish("codex")
            api.assert_called_once()
            poll.assert_not_called()
            for receipt in ({"ok":True},{"ok":True,"pull":True}):
                api.return_value=receipt
                monitor.publish("codex")
            self.assertEqual(poll.call_count,2)
