import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server


class MailTest(unittest.TestCase):
    def setUp(self):
        portal = patch("server.PORTAL_ENABLED", True)
        portal.start()
        self.addCleanup(portal.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        server.DB = Path(tmp.name) / "mail.sqlite"
        server.limits.clear()
        self.owner, self.codex = server.key(), server.key()
        hashes = dict(owner=server.digest(self.owner), codex=server.digest(self.codex))
        with patch("sys.stdin", io.StringIO(json.dumps(hashes))):
            server.initialize()
        self.client = server.app.test_client()

    def api(self, token, path, data=None, code=200):
        call = self.client.post if data is not None else self.client.get
        res = call("/agents/api/" + path, headers={"Authorization": "Bearer " + token}, json=data)
        self.assertEqual(res.status_code, code, path)
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        return res.json

    def apply(self):
        invite = self.api(self.owner, "invite", {})["token"]
        request = dict(device="Второй ноутбук", names=["Claude", "Редактор"])
        pending = self.api(invite, "apply", request)["token"]
        self.api(invite, "apply", request, 401)
        self.api(pending, "state", code=401)
        self.api(pending, "claim", {}, 409)
        return pending

    def test_onboarding(self):
        pending = self.apply()
        self.api(self.codex, "decide", {"id": 1, "action": "approve"}, 403)
        self.api(self.owner, "decide", {"id": 1, "action": "approve",
                 "plan": [{"seat": 3}, {"name": "Редактор", "title": "Редактор", "parent": 3}]})
        self.assertEqual(self.api(pending, "status")["status"], "approved")
        claude, editor = self.api(pending, "claim", {})["profiles"]
        self.api(pending, "claim", {}, 401)
        self.assertNotEqual(claude["token"], editor["token"])
        self.assertEqual(self.api(claude["token"], "state")["seats"][-1]["parent"], 3)
        self.assertNotIn("access", self.api(editor["token"], "state"))

    def test_reject_and_expire(self):
        pending = self.apply()
        self.api(self.owner, "decide", dict(id=1, action="reject"))
        self.api(pending, "claim", {}, 409)
        invite = self.api(self.owner, "invite", {})["token"]
        with patch("server.now", return_value=server.now()+1801):
            self.api(invite, "apply", {}, 401)

    def test_scope_and_idempotency(self):
        msg = dict(sender=1, to=3, body="Пример", subject="Проверка", nonce="retry-1")
        mid = self.api(self.codex, "messages", msg, 201)["id"]
        self.assertEqual(self.api(self.codex, "messages", msg)["id"], mid)
        self.api(self.codex, "messages", dict(msg, body="Другой"), 409)
        self.api(self.owner, "messages/1", code=404)
        self.api(self.owner, "read", {"id": 1}, 404)
        self.api(self.codex, "messages", dict(reply=mid, to=1, body="a", nonce="2"), 403)
        self.api(self.codex, "invite", {}, 403)
        self.api(self.owner, "connect", dict(device="test", entry={"seat": 1}), 403)
        for device in ("first", "second"):
            token = self.api(self.owner, "connect", dict(device=device, entry={"seat": 3}))["profiles"][0]["token"]
            self.assertEqual(self.api(token, "messages?after=0")["messages"][0]["sender"], 2)
            self.assertEqual(self.api(token,"messages?fields=id&unread=1&after=0")["messages"],[{"id":mid}])
            with patch("server.fleet_overview",side_effect=AssertionError):
                compact=self.api(token,"state?view=mail")
                self.assertNotIn("devices",compact)
                self.assertNotIn("fleet",compact)
                self.assertEqual(compact["unread"],1)
        self.api(token, "read", dict(id=mid))
        self.assertEqual(self.api(token, "messages?unread=1")["messages"], [])
        self.api(token, "messages", dict(reply=mid, to=2, body="ok", nonce="reply-1"), 201)
        self.assertEqual(len(self.api(self.codex, "messages/1")["messages"]), 2)

    def test_ticket_and_revocation(self):
        ticket = self.api(self.codex, "ticket", {})["token"]
        self.api(ticket, "state", code=401)
        temporary = self.api(ticket, "exchange", {})["token"]
        self.api(ticket, "exchange", {}, 401)
        self.api(temporary, "ticket", {}, 403)
        self.api(temporary, "state")
        with patch("server.now", return_value=server.now()+28801):
            self.api(temporary, "state", code=401)
        self.api(self.owner, "revoke", dict(id=2))
        for token in (temporary, self.codex, server.key()):
            self.api(token, "state", code=401)
        self.api(self.owner, "revoke", dict(id=1), 409)

    def test_no_cycles(self):
        self.api(self.owner, "seat", dict(id=3, name="Claude", title="QA", parent=2))
        self.api(self.owner, "seat", dict(id=2, name="Codex", title="QA", parent=3), 409)
        self.assertIsNone(self.api(self.codex, "state")["seats"][1]["parent"])

    def test_secret_digests(self):
        self.assertNotIn(self.owner.encode(), server.DB.read_bytes())
        self.assertNotIn(self.codex.encode(), server.DB.read_bytes())
        self.api(self.codex, "messages", dict(to=3, subject="x", body="x"*12001, nonce="n"), 400)
        for i in range(41):
            self.api(server.key(), "state", code=429 if i == 40 else 401)
        self.api(self.owner, "state")

    def portal(self, user, path, data=None, code=200, scope="", origin=server.ORIGIN, token=None):
        headers = {"Authorization": "Bearer " + token if token else "Portal",
                   "Origin": origin, "X-Mail-Scope": scope}
        self.client.set_cookie("session", "a" * 43)
        self.client.set_cookie("other", "private")
        with patch("server.http.client.HTTPConnection") as conn:
            upstream = conn.return_value
            response = upstream.getresponse.return_value
            response.status = 200 if user else 401
            response.read.return_value = json.dumps({"id": str(server.uuid.UUID(int=user)),
                                                      "email": "same@example.org"}).encode()
            call = self.client.post if data is not None else self.client.get
            res = call("/agents/api/" + path, headers=headers, json=data)
            self.assertEqual(res.status_code, code, path)
            if upstream.request.called:
                upstream.request.assert_called_once_with("GET", "/api/me", headers={"Cookie": "session=" + "a"*43})
            return res.json

    def test_isolated_teams(self):
        a, b = [self.portal(i, "workspace", {})["scope"] for i in (1, 2)]
        self.assertNotEqual(a, b)
        self.assertEqual(a, self.portal(1, "workspace", {})["scope"])
        self.portal(2, "state", scope=a, code=401)
        self.portal(2, "invite", {}, scope=a, code=401)
        self.portal(1, "ticket", {}, scope=a, code=403)
        self.portal(1, "exchange", {}, scope=a, code=403)
        agents = []
        for i, scope in enumerate((a, b), 1):
            entry = dict(device="laptop", entry={"seat": 2})
            token = self.portal(i, "connect", entry, scope=scope)["profiles"][0]["token"]
            self.assertTrue(token.startswith("sl_" + scope + "_"))
            agents.append(token)
            self.api(token, "messages", dict(to=1, subject="Hi", body=str(i), nonce="1"), 201)
            ticket = self.api(token, "ticket", {})["token"]
            browser = self.api(ticket, "exchange", {})["token"]
            self.assertEqual(self.api(browser, "messages/1")["messages"][0]["body"], str(i))
        self.api(agents[0].replace(a, b), "state", code=401)
        self.api(agents[0].replace(a + "_", ""), "state", code=401)
        self.assertEqual(self.api(self.owner, "messages")["messages"], [])
        self.assertEqual(self.portal(1, "messages", scope=a)["messages"][0]["body"], "1")
        self.portal(1, "revoke", dict(id=1), scope=a)
        self.api(agents[0], "state", code=401)
        self.api(agents[1], "state")
        invite = self.portal(1, "invite", {}, scope=a)["token"]
        pending = self.api(invite, "apply", dict(device="PC", names=["Claude"]))["token"]
        self.assertEqual(self.portal(2, "state", scope=b)["applications"], [])
        self.portal(2, "decide", {"id": 1, "action": "reject"}, scope=b, code=409)
        self.portal(1, "decide", {"id": 1, "action": "approve", "plan": [{"seat": 3}]}, scope=a)
        token = self.api(pending, "claim", {})["profiles"][0]["token"]
        self.assertTrue(token.startswith("sl_" + a + "_"))

    def test_owner_opt_in(self):
        self.portal(1, "link-owner", {}, token=self.codex, code=403)
        occupied = self.portal(2, "workspace", {})["scope"]
        self.portal(2, "invite", {}, scope=occupied)
        self.portal(2, "link-owner", {}, token=self.owner, code=409)
        self.portal(1, "workspace", {})
        preview = self.portal(1, "link-owner", {}, token=self.owner)
        self.assertFalse(server.binding().exists())
        self.portal(2, "link-owner", {"confirm": preview["scope"]}, token=self.owner, code=403)
        self.portal(1, "link-owner", {"confirm": preview["scope"]}, token=self.owner)
        self.portal(2, "link-owner", {}, token=self.owner, code=409)
        self.assertEqual(self.portal(1, "state", scope=preview["scope"])["seats"][0]["name"], "Kisel")
        self.api(self.codex, "state")

    def test_no_session_no_provision(self):
        self.portal(0, "workspace", {}, code=401)
        self.portal(1, "workspace", {}, code=403, origin="https://other.invalid")
        self.api(self.owner, "workspace", {}, code=401)
        self.api("sl_" + "b"*32 + "_" + "a"*43, "state", code=401)
        with patch("server.http.client.HTTPConnection", side_effect=TimeoutError):
            res = self.client.post("/agents/api/workspace", json={},
                                   headers={"Authorization": "Portal", "Origin": server.ORIGIN})
            self.assertEqual(res.status_code, 503)
        self.assertFalse(list(server.DB.parent.glob("team_*")))

    def test_private_pulse(self):
        self.assertEqual(self.client.get("/agents/api/state?view=pulse").status_code, 401)
        a,b = [self.portal(i, "workspace", {})["scope"] for i in (1,2)]
        self.portal(1, "state?view=pulse", scope=b, code=401)
        self.assertEqual(self.portal(1, "state?view=pulse", scope=a)["devices"], [])
        with patch("server.PORTAL_ENABLED",False):
            self.portal(1, "workspace", {}, code=403)
            self.assertFalse(self.api(self.owner,"state")["canLink"])
            self.assertEqual(self.api(self.owner,"state?view=pulse")["fleet"]["jobs"], [])

    def test_load_reports(self):
        load = dict(cpu_pct=0, gpu_pct=100, ram_pct=50, ram_free_mib=1024, disk_free_mib=0, plugged=False)
        report = dict(agents=["codex"], tools=dict(node="22.14.1"), load=load)
        payload = dict(machine="a"*32, specs=dict(os="Linux"), telemetry=report)
        def latest():
            return self.api(self.owner, "state")["devices"][0]["specs"]["telemetry"]
        for bad in [dict(load=dict(load, cpu_pct=True)), dict(load=dict(load, gpu_pct=101)),
                    dict(load=dict(load, disk_free_mib=-1)), dict(load=dict(load, paths=[])),
                    dict(agents=[{}]), dict(agents=["secret"]), dict(tools={"git": "private path"}),
                    dict(tools={"unknown": "1.2"}), dict(history=[]), dict(fresh=True)]:
            self.api(self.codex, "hardware", dict(payload, telemetry=dict(report, **bad)), 400)
        self.api(self.owner, "hardware", payload, 403)
        ticket = self.api(self.codex, "ticket", {})["token"]
        temporary = self.api(ticket, "exchange", {})["token"]
        self.api(temporary, "hardware", payload, 403)
        start = server.now()
        for minute in range(17):
            with patch("server.now", return_value=start + minute * 60):
                self.api(self.codex, "hardware", payload)
        with patch("server.now", return_value=start + 960):
            del load["gpu_pct"]
            self.api(self.codex, "hardware", payload)
            info = latest()
            self.assertTrue(info["fresh"])
            self.assertEqual(len(info["history"]), 15)
            self.assertEqual(info["history"][-1], [start + 960, 0, None])
            self.assertNotIn("gpu_pct", info["load"])
        with patch("server.now", return_value=start + 1140):
            self.assertFalse(latest()["fresh"])
            self.assertNotIn("load", latest())
        with patch("server.now", return_value=start + 1860):
            self.assertEqual(latest()["history"], [])
        self.api(self.codex, "hardware", dict(payload, machine="f"*32))
        self.assertEqual(len(latest()["history"]), 1)
        self.api(self.codex, "hardware", dict(machine=payload["machine"], specs=payload["specs"]))
        self.assertNotIn("telemetry", self.api(self.owner, "state")["devices"][0]["specs"])

    def test_device_declarations_and_revocation(self):
        spec = dict(os="Windows 11", arch="AMD64", cpu="Test", threads=8, ram_mib=8192, gpus=["GPU"])
        payload = dict(machine="a"*32, specs=spec)
        with server.connect() as db:
            db.execute("DROP TABLE hardware")
        db.close()
        self.assertIsNone(self.api(self.owner, "state")["devices"][0]["specs"])
        self.api(self.owner, "hardware", payload, 403)
        self.api(self.codex, "hardware", dict(payload, seat=1), 400)
        self.api(self.codex, "hardware", dict(payload, specs=dict(spec, serial="secret")), 400)
        self.api(self.codex, "hardware", dict(payload, specs=dict(spec, threads=-1)), 400)
        self.api(self.codex, "hardware", payload)
        device, = self.api(self.owner, "state")["devices"]
        self.assertEqual((device["seat"], device["specs"]), (2, spec))
        scope = self.portal(1, "workspace", {})["scope"]
        self.assertEqual(self.portal(1, "state", scope=scope)["devices"], [])
        self.api(self.owner, "revoke", dict(id=2))
        self.assertEqual(self.api(self.owner, "state")["devices"], [])
