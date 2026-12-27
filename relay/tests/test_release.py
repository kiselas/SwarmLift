import runpy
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
                self.assertEqual((dest / "kisel-portal.enabled").exists(), hosted)
                self.assertEqual('data-portal="kisel"' in (dest / "static/index.html").read_text(encoding="utf-8"), hosted)
                client = runpy.run_path(str(dest / "agent.py"))
                self.assertEqual(client["BASE"], origin + "/agents/")
                self.assertEqual(client["HOSTED"], hosted)
                stores.add(client["STORE"])
                with ZipFile(dest / "chat.zip") as z:
                    self.assertEqual(z.read("agent.py"), (dest / "agent.py").read_bytes())
                    self.assertNotIn("server.py", z.namelist())
            self.assertEqual(len(stores), 4)

    def test_reject_unsafe_destinations(self):
        for origin in ("http://example.org", "https://a@b", "https://a.example/agents/",
                       "https://host:99999", "https://host?x", "https://host#x", "https://host\n"):
            with self.assertRaises(ValueError):
                release.validate_origin(origin)
        with self.assertRaises(ValueError):
            release.build(Path("unused"), "https://local.example", True)
