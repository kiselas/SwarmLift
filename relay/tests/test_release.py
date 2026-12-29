import runpy
import os
import subprocess
import sys
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import release


class ReleaseTest(unittest.TestCase):
    def test_isolated_origins(self):
        with tempfile.TemporaryDirectory() as tmp:
            stores = set()
            for i, origin in enumerate([release.LOCAL, "https://team.lan:8443", "https://relay.example.com", release.KISEL]):
                dest = Path(tmp) / str(i)
                hosted = origin == release.KISEL
                release.build(dest, origin, hosted)
                for module in ("mail_launch.py","mail_progress.py","session_hub.py","usage_limits.py",
                               "static/sessions.js","static/sessions.css"):
                    self.assertTrue((dest / module).is_file())
                self.assertEqual((dest / "kisel-portal.enabled").exists(), hosted)
                self.assertEqual('data-portal="kisel"' in (dest / "static/index.html").read_text(encoding="utf-8"), hosted)
                client = runpy.run_path(str(dest / "agent.py"))
                self.assertEqual(client["BASE"], origin + "/agents/")
                self.assertEqual(client["HOSTED"], hosted)
                for file in ("attention.py","static/attention.js","static/attention.css"):
                    self.assertTrue((dest / file).is_file())
                stores.add(client["STORE"])
                with ZipFile(dest / "chat.zip") as z:
                    self.assertEqual(z.read("LICENSE"), (dest / "LICENSE").read_bytes())
                    self.assertEqual(z.read("agent.py"), (dest / "agent.py").read_bytes())
                    self.assertNotIn("server.py", z.namelist())
                    self.assertTrue({"usage_limits.py","claude_sessions.py","harnesses.py","master.py","MASTER.md"} <= set(z.namelist()))
            self.assertEqual(len(stores), 4)
            self.assertIn(Path.home() / ".swarmlift", stores)

    def test_bootstrap_new_relay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "app"
            release.build(dest, release.LOCAL)
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, MAIL_DB=str(root / "test.sqlite"))
            def cli(*args, data=None):
                return subprocess.run([sys.executable, "-B", *args], input=data, capture_output=True,
                                      env=env, cwd=dest)
            initial = cli("agent.py", "setup")
            self.assertEqual(initial.returncode, 0, initial.stderr)
            self.assertEqual(set(json.loads(initial.stdout)), {"owner", "codex"})
            self.assertNotIn(b"sl_", initial.stdout)
            self.assertEqual(cli("server.py", "init", data=initial.stdout).returncode, 0)
            self.assertNotEqual(cli("server.py", "init", data=initial.stdout).returncode, 0)
            self.assertNotEqual(cli("agent.py", "setup").returncode, 0)

    def test_reject_unsafe_destinations(self):
        for origin in ("http://example.org", "https://a@b", "https://a.example/agents/",
                       "https://host:99999", "https://host?x", "https://host#x", "https://host\n"):
            with self.assertRaises(ValueError):
                release.validate_origin(origin)
        with self.assertRaises(ValueError):
            release.build(Path("unused"), "https://local.example", True)
