"""Exercise event dispatch against the actual relay with isolated team databases."""
import unittest
from unittest.mock import patch

from flask import abort

import server
import test_agency


class EventTest(unittest.TestCase):
    api = test_agency.AgencyTest.api
    policy = test_agency.AgencyTest.policy
    report = test_agency.AgencyTest.report
    publish = test_agency.AgencyTest.publish
    owner_api = test_agency.AgencyTest.owner_api
    form = test_agency.AgencyTest.form
    create = test_agency.AgencyTest.create
    pull = test_agency.AgencyTest.pull
    finish = test_agency.AgencyTest.finish

    def setUp(self):
        test_agency.AgencyTest.setUp(self)
        self.reader = self.create("Reader")

    def permission(self, mode):
        path = f"agency/{self.reader}/policy"
        data = self.owner_api(path)
        data["policy"]["inbox"] = mode
        self.owner_api(path,dict(revision=data["revision"],policy=data["policy"]))

    def rule(self, **kw):
        return dict(dict(sender=2,agent=self.reader,hourly=2,mode="auto",revision=0),**kw)

    def enable(self, mode="auto", **kw):
        self.permission(mode)
        self.owner_api("events/rules",self.rule(**kw))

    def send(self, key, token=None, code=201, **kw):
        data = dict(dict(to=self.reader,subject="Check",body="Letter "+key,nonce=key),**kw)
        return self.api(token or self.codex,"messages",data,code)["id"]

    def log(self):
        return self.owner_api("events")["events"]

    def test_owner_only_no_implicit_authority(self):
        self.api(self.codex,"events",code=403)
        self.api(self.codex,"events/rules",self.rule(),403)
        for data in (self.rule(sender=1), self.rule(sender=self.reader), self.rule(agent=3)):
            self.owner_api("events/rules",data,409)
        for data in (self.rule(hourly=True),self.rule(hourly=13),self.rule(revision=False),
                     self.rule(mode="*"),self.rule(budget=100)):
            self.owner_api("events/rules",data,400)
        self.send("ordinary")
        self.permission("deny")
        self.owner_api("events/rules",self.rule())
        self.send("forbidden")
        self.permission("auto")
        self.send("owner",token=self.owner)
        self.send("wrong",token=self.claude,sender=2,owner=True,agent=self.reader)
        self.send("other",to=self.create("Another"))
        self.publish()
        self.assertEqual(self.log(),[])
        self.assertEqual(self.pull(),{})

    def test_manual_approval_rechecks_policy_and_protects_results(self):
        self.enable("approval")
        mid = self.send("work",sender=1,owner=True,budget=123)
        detail = f"events/{mid}"
        path = detail+"/decision"
        self.publish()
        self.assertEqual(self.pull(),{})
        self.assertEqual(self.owner_api("events")["pending"],1)
        self.assertEqual(self.owner_api(detail)["letter"]["sender"],2)
        self.api(self.codex,detail,code=403)
        self.api(self.codex,path,dict(action="approve"),403)
        self.owner_api(path,dict(action="approve",mode="auto"),400)
        self.permission("deny")
        self.owner_api(path,dict(action="approve"),403)
        self.permission("approval")
        result = self.owner_api(path,dict(action="approve"))
        self.assertEqual(result["status"],"started")
        self.owner_api(path,dict(action="approve"),409)
        self.assertEqual(self.send("work",code=200),mid)
        job = self.pull()
        packet = job["request"]
        self.assertNotIn("Letter work",packet["goal"])
        self.assertEqual(packet["agent_session"]["incoming"]["text"],"Letter work")
        self.assertNotIn("Note for Reader",str(packet))
        self.finish(job,"Private analysis")
        result = self.owner_api("messages")["messages"][0]
        self.assertIn("Private analysis",result["body"])
        self.assertEqual(result["recipient"],1)
        self.api(self.codex,f"messages/{result['id']}",code=404)
        self.assertEqual(len(self.call(f"messages/{mid}")["messages"]),1)
        self.assertEqual(len(self.log()),1)

    def test_replies_duplicates_and_rolling_rate(self):
        self.enable(hourly=1)
        first = self.send("first")
        self.assertEqual(first,self.send("first",code=200))
        self.send("repeat",body="letter    FIRST",subject="Changed subject")
        self.send("reply",reply=first)
        self.send("prefix",subject="Re: Check")
        self.send("robot",subject="Автоответ")
        second = self.send("second")
        self.assertEqual([r["mid"] for r in self.log()],[second,first])
        self.assertEqual(self.pull(),{})
        self.publish()
        self.publish()
        later, earlier = self.log()
        self.assertEqual(earlier["status"],"started")
        self.assertEqual(later["reason"],"rate")
        self.assertEqual(later["due"],earlier["started"]+3600)
        self.owner_api(f"events/{second}/decision",dict(action="cancel"))
        self.assertEqual(self.owner_api("events?open=1")["events"],[])
        self.assertEqual(self.owner_api(f"events?before={second}")["events"][0]["mid"],first)

    def test_changed_rule_and_revocation(self):
        self.enable()
        first = self.send("first")
        self.owner_api("events/rules",self.rule(revision=1,hourly=3))
        self.owner_api("events/rules",self.rule(revision=1,mode="off"),409)
        self.assertEqual(self.log()[0]["status"],"approval")
        self.owner_api("events/rules",self.rule(revision=2,mode="off"))
        self.assertEqual(self.log()[0]["status"],"cancelled")
        self.owner_api(f"events/{first}/decision",dict(action="approve"),409)
        self.owner_api("events/rules",self.rule(revision=3))
        self.send("second")
        self.owner_api("revoke",dict(id=2))
        self.publish()
        self.assertEqual(self.log()[0]["reason"],"revoked")
        self.assertEqual(self.owner_api("agency")["runs"],[])

    def test_busy_or_unavailable_keeps_event_and_rolls_back_partial_writes(self):
        self.enable()
        mid = self.send("blocked")

        def reject(*args):
            server.agency.q("UPDATE messages SET subject='partial' WHERE id=?",mid)
            abort(429)

        with patch.object(server.agency,"event_start",side_effect=reject):
            self.publish()
        event, = self.log()
        self.assertEqual(event["reason"],"capacity")
        self.assertEqual(event["subject"],"Check")
        with patch("server.now",return_value=event["due"]+1):
            self.publish()
        self.assertEqual(self.log()[0]["status"],"started")

    def test_downgrade_and_permission_failure_never_auto_approve(self):
        self.enable()
        mid = self.send("blocked")
        self.permission("approval")
        self.publish()
        self.assertEqual(self.log()[0]["status"],"approval")
        self.permission("auto")
        self.publish()
        self.assertEqual(self.pull(),{})
        with patch.object(server.agency,"event_start",side_effect=lambda *args: abort(403)):
            out = self.owner_api(f"events/{mid}/decision",dict(action="approve"))
        self.assertEqual(out["reason"],"permission")
        self.assertEqual(out["status"],"approval")
        self.publish()
        self.assertEqual(self.pull(),{})

    def test_stricter_rule_and_stale_event_require_human_confirmation(self):
        self.permission("auto")
        self.owner_api("events/rules",self.rule(mode="approval"))
        mid = self.send("manual")
        self.publish()
        self.assertEqual(self.log()[0]["status"],"approval")
        self.owner_api(f"events/{mid}/decision",dict(action="cancel"))
        self.owner_api("events/rules",self.rule(revision=1))
        self.send("delayed")
        with patch("server.now",return_value=server.now()+86401):
            self.publish()
        event = self.log()[0]
        self.assertEqual(event["status"],"approval")
        self.assertEqual(event["reason"],"stale")
        self.assertEqual(self.owner_api("agency")["runs"],[])
