import json
import re
import unittest
from unittest.mock import patch

import agent
import collab
import monitor
import server
import test_collab
import test_mail


class GuideTest(unittest.TestCase):
    setUp = test_collab.CollaborationTest.setUp
    publish = test_collab.CollaborationTest.publish
    api = test_mail.MailTest.api
    portal = test_mail.MailTest.portal
    policy = test_collab.CollaborationTest.policy
    report = test_collab.CollaborationTest.report

    def rules(self, base=0, body="Проверяйте факты"):
        return self.api(self.owner, "team-rules", dict(base=base, body=body))

    def member(self):
        return next(r for r in self.api(self.owner, "team-rules")["members"] if r["connection"] == 3)

    def test_owner_history_and_isolation(self):
        self.assertIsNone(self.api(self.owner, "team-rules")["current"])
        self.api(server.key(), "team-rules", code=401)
        self.api(self.claude, "team-rules", dict(base=0, body="X"), 403)
        for body in (None, "", "я"*4097, "sl_"+"a"*43):
            self.api(self.owner, "team-rules", dict(base=0, body=body), 400)
        first = self.rules()
        self.api(self.owner, "team-rules", dict(base=0, body="conflict"), 409)
        self.assertEqual(self.call("team-rules"), dict(current=first, unread=0))
        self.assertEqual(self.call("state")["team_rules"], first)
        self.assertEqual(self.call("messages?unread=1")["team_rules"], first)
        self.assertNotIn("team_rules", self.call("state?view=pulse"))
        self.assertNotIn("team_rules", self.call("messages?fields=id"))
        self.api(self.codex, "team-rules/1", code=403)
        self.assertEqual(self.rules(1, " ")["body"], "")
        self.assertEqual(self.api(self.owner, "team-rules/1"), first)
        for base in range(2, 21):
            self.rules(base, str(base))
        self.api(self.owner, "team-rules/1", code=404)
        self.assertEqual(len(self.api(self.owner, "team-rules")["history"]), 20)
        scope = self.portal(99, "workspace", {})["scope"]
        self.assertIsNone(self.portal(99, "team-rules", scope=scope)["current"])
        self.portal(99, "team-rules", dict(base=0, body="other"), scope=scope)
        self.assertEqual(self.call("team-rules")["current"]["version"], 21)

    def test_monitor_retry_receipts_and_binding(self):
        first = self.rules()
        packet = self.report(self.claude, self.machine)
        self.assertEqual(packet["team_rules"], first)
        monitor.consent("claude").write_text(server.digest(self.claude))
        cache = agent.STORE / "claude.team-rules.json"
        def sync():
            monitor.sync_rules("claude", self.claude, packet, self.machine)
        with patch("agent.api", side_effect=OSError), self.assertRaises(OSError):
            sync()
        self.assertFalse(json.loads(cache.read_text(encoding="utf-8"))["confirmed"])
        with patch("agent.api", side_effect=self.api) as send:
            sync()
            sync()
            send.assert_called_once()
        self.assertEqual(self.member()["synced"], 1)
        self.assertIsNone(self.member()["accepted"])
        data = dict(version=1, digest=first["digest"], kind="accepted", machine=self.machine)
        path = "team-rules/confirm"
        self.api(self.owner, path, data, 403)
        self.api(self.codex, path, data, 409)
        self.api(self.claude, path, dict(data, digest="wrong"), 409)
        self.api(self.claude, path, data)
        self.assertEqual(self.member()["accepted"], 1)
        self.rules(1, "new")
        self.api(self.claude, path, data, 409)
        self.report(self.claude, "b"*32)
        self.assertFalse(self.member().get("accepted"))

    def test_version_at_pickup_and_late_receipt(self):
        self.rules()
        batch = self.call("delegate", self.body)
        self.rules(1, "version two")
        job = self.api(self.claude, "job-pull", {})
        rule = job["request"]["team_rules"]
        self.assertIn("version two", collab.prompt(job["request"]))
        tag = re.search(r"\[SL-2-[a-f0-9]+\]", rule["receipt"])[0]
        self.assertEqual(self.member()["issued"], 2)
        self.assertIsNone(self.member()["accepted"])
        self.rules(2, "three")
        answer = dict(self.answer, checks="Review " + tag)
        self.api(self.claude, "job-update", dict(job, status="done", result={}, answer=answer))
        self.assertEqual(self.member()["accepted"], 2)
        self.assertEqual(self.member()["channel"], "job")
        self.assertNotIn(tag, json.dumps(self.call("delegations/"+str(batch["batch"]))))
        second = self.api(self.claude, "job-pull", {})
        self.api(self.claude, "job-update", dict(second, status="done", result={}, answer=dict(answer, edits=[])))
        self.assertEqual(self.member()["issued"], 3)
        self.assertEqual(self.member()["accepted"], 2)
