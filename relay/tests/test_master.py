"""No live credentials, model, email, installer or terminal."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import agent
import master
import setup_chat


class MasterTests(unittest.TestCase):
    def apply_patch(self, mock):
        result = mock.start()
        self.addCleanup(mock.stop)
        return result

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "project with spaces"
        self.project.mkdir()
        self.state = dict(owner=False, me=3, fleet=dict(connection=7), device="Untrusted text")
        self.apply_patch(patch.object(agent, "STORE", self.root))
        self.apply_patch(patch.object(agent, "load", return_value="SECRET"))
        self.api = self.apply_patch(patch.object(agent, "api", return_value=self.state))
        self.apply_patch(patch("shutil.which", side_effect=lambda name: name))
        self.run = self.apply_patch(patch("subprocess.run"))
        self.run.return_value.returncode = 0

    def test_interactive_and_resume(self):
        for _ in range(2):
            self.assertEqual(master.start("claude", "agent", self.project), 0)
        first, second = [call.args[0] for call in self.run.call_args_list]
        self.assertEqual(first[:2], ["claude", "--session-id"])
        self.assertEqual(second[:3], ["claude", "--resume", first[2]])
        self.assertIn("mail_team", first[-1])
        self.assertIn("mail_audit", first[-1])
        self.assertIn("seat 3, connection 7", first[-1])
        self.assertNotIn("Untrusted text", first[-1])
        self.assertNotIn("SECRET", str(self.run.call_args_list))
        self.assertNotIn("SECRET", (self.root / "agent.master.json").read_text())
        self.assertEqual(self.run.call_args.kwargs["cwd"], self.project.resolve())
        self.assertNotIn("-p", first)
        self.assertNotIn("--dangerously-skip-permissions", first)
        self.assertEqual(self.api.call_count, 2)

    def test_codex_requires_explicit_session_once(self):
        master.start("codex", "one", self.project)
        with self.assertRaises(SystemExit):
            master.start("codex", "one", self.project)
        sid = uuid.uuid4()
        master.start("codex", "one", self.project, resume=sid)
        master.start("codex", "one", self.project)
        self.assertEqual(self.run.call_args.args[0][:3], ["codex", "resume", str(sid)])
        self.assertEqual(self.run.call_count, 3)

    def test_reject_owner_duplicate_and_stale_binding(self):
        with self.assertRaises(SystemExit):
            master.start("claude", "owner", self.project)
        self.state["owner"] = True
        with self.assertRaises(SystemExit):
            master.start("claude", "agent", self.project)
        self.state["owner"] = False
        with master.exclusive(self.root / "agent.master.lock"), self.assertRaises(SystemExit):
            master.start("claude", "agent", self.project)
        self.run.assert_not_called()
        master.start("claude", "agent", self.project)
        self.state["fleet"]["connection"] = 8
        with self.assertRaises(SystemExit):
            master.start("claude", "agent", self.project)
        master.start("claude", "agent", self.project, new=True)
        self.assertIn("--session-id", self.run.call_args.args[0])
        self.assertEqual(self.run.call_count, 2)

    def test_installer_is_opt_in(self):
        with patch.object(setup_chat, "install_runtime", return_value="python"), \
                patch.object(setup_chat, "configure"), patch.object(setup_chat, "run") as call, \
                patch("sys.argv", ["setup_chat.py", "claude"]) as argv:
            setup_chat.main()
            call.assert_not_called()
            argv.extend(["--master", str(self.project)])
            setup_chat.main()
            self.assertEqual(call.call_args.args[2], str(setup_chat.CLIENT / "master.py"))
            self.assertEqual(call.call_args.args[-1], str(self.project.resolve()))
            self.assertEqual(call.call_count, 1)

    def test_installed_instructions_are_idempotent(self):
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root)}), \
                patch.object(setup_chat, "CLIENT", self.root / "client"):
            setup_chat.copy_client()
            self.assertTrue((setup_chat.CLIENT / "master.py").is_file())
            path = self.root / "CLAUDE.md"
            path.write_text("Personal rules\n", encoding="utf-8")
            for _ in range(2):
                setup_chat.instructions("claude", "agent")
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("Personal rules"))
            self.assertEqual(text.count("master.py"), 1)
