import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import agent


class PairTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = agent.STORE
        self.addCleanup(setattr, agent, "STORE", old)
        agent.STORE = Path(tmp.name)

    def test_pair(self):
        responses = [
            {"token": "pending-private", "code": "00ABC123"},
            {"status": "pending", "code": "00ABC123"},
            {"status": "approved"},
            {"profiles": [{"id": 3, "token": "permanent-private"}]},
        ]
        output = io.StringIO()
        with patch("agent.api", side_effect=responses) as api, redirect_stdout(output):
            agent.join("claude", "Claude", "Laptop", agent.BASE + "#join=invite")
            api.assert_called_with("invite", "apply", {"names": ["Claude"], "device": "Laptop"})
            agent.finish("claude", 0)
            self.assertFalse(agent.file_for("claude").exists())
            agent.finish("claude", 0)
            self.assertEqual(agent.load("claude"), "permanent-private")
            self.assertFalse(agent.file_for("claude", True).exists())
            with self.assertRaises(SystemExit):
                agent.finish("claude", 0)
        self.assertIn("00ABC123", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    def test_wrong_host(self):
        with patch("agent.api") as api, self.assertRaises(SystemExit):
            agent.join("claude", "Claude", "Laptop", "https://example.org/#join=invite")
        api.assert_not_called()


    def test_only_matching_pair(self):
        import pair
        item = dict(id=7, names=["Claude"], device="Laptop-2", code="AAAABBBB", status="pending")
        data = dict(applications=[item], seats=[dict(id=3, name="Claude")])
        with patch("agent.api", return_value=data) as api:
            with self.assertRaises(SystemExit):
                pair.approve("owner", 7, "FFFFBBBB", "Laptop-2", 3)
            api.assert_called_once_with("owner", "state")
            pair.approve("owner", 7, "AAAABBBB", "Laptop-2", 3)
            api.assert_called_with("owner", "decide", {"id": 7, "action": "approve", "plan": [{"seat": 3}]})
