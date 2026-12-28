"""No live mail, model or external requests."""
import json
import unittest
from unittest.mock import patch

import server
import test_agency


class AttentionTests(unittest.TestCase):
    base = test_agency.AgencyTest
    api, policy, report, publish = base.api, base.policy, base.report, base.publish
    assign, create, form, owner_api = base.assign, base.create, base.form, base.owner_api
    pull, finish, setUp = base.pull, base.finish, base.setUp

    def send(self, body="Sensitive text", subject="Private review", owner=False, **kw):
        return self.api(self.owner if owner else self.codex,"messages",
            dict(to=3,nonce=body,body=body,subject=subject,**kw),201)["id"]

    def route(self):
        return dict(target=3,machine=self.machine,mode="analysis",provider="claude-cli",model="default")

    def parent(self, sid):
        self.owner_api("seat",dict(id=3,parent=sid,name="Claude",title="Review"))

    def enable(self,manager=2,**opts):
        self.parent(manager)
        self.owner_api("attention/rules",dict(dict(recipient=3,manager=manager,route=self.route(),
                       hourly=3,revision=0),**opts))

    def test_promote_old_mail_once_and_accept(self):
        mid = self.send()
        path = f"messages/{mid}/run"
        before = self.owner_api("attention")
        self.assertNotIn("Sensitive",json.dumps(before))
        self.assertNotIn("Private review",json.dumps(before))
        self.assertEqual(self.call("attention")["items"][0]["subject"],"Private review")
        self.assertEqual(self.api(self.claude,"attention")["items"],[])
        self.api(self.claude,path,self.route(),404)
        self.api(self.codex,path,dict(self.route(),machine="f"*32),409)
        receipt = self.owner_api(path,self.route())
        self.assertEqual(self.owner_api(path,self.route()),receipt)
        self.assertEqual(self.owner_api("attention")["items"][0]["kind"],"queued")
        job = self.pull()
        self.assertEqual(job["provider"]["kind"],"claude-cli")
        self.assertEqual(self.owner_api("attention")["items"][0]["kind"],"running")
        self.assertEqual(self.call("delegations")["batches"],[])
        self.finish(job,"Findings")
        sent,reply=self.call(f"messages/{mid}")["messages"]
        self.assertEqual(sent["id"],mid)
        self.assertIn("Findings",reply["body"])
        self.assertEqual(self.owner_api("attention")["items"][0]["kind"],"done")
        self.owner_api(f"attention/{mid}/decision",dict(action="accept"))
        self.assertFalse(self.owner_api("attention")["items"])
        self.assertEqual(self.owner_api("attention?archive=1")["items"][0]["action"],"accept")
        self.assertFalse(self.pull())

    def test_manager_auto_one_heartbeat_and_no_replay(self):
        old = self.send("previous")
        self.enable()
        self.publish()
        self.assertFalse(self.pull())
        mid=self.send()
        self.assertEqual(self.owner_api("attention")["items"][0]["kind"],"waiting")
        self.publish()
        job=self.pull()
        self.assertEqual(job["sender"],2)
        self.assertEqual(job["request"]["files"],{"request.txt":"Private review\n\nSensitive text"})
        self.finish(job)
        saved=self.call("messages",dict(to=3,nonce="Sensitive text",body="Sensitive text",subject="Private review"))
        self.assertEqual(saved,dict(id=mid))
        self.send("SENSITIVE    TEXT")
        self.send("automatic","Re: out of office")
        self.send("reply",reply=old)
        self.send("from owner",owner=True)
        self.publish()
        self.assertFalse(self.pull())

    def test_rule_approval_identity_and_changes(self):
        rule=dict(recipient=3,manager=2,route=self.route(),hourly=2,revision=0)
        self.api(self.codex,"attention/rules",rule,403)
        self.owner_api("attention/rules",rule,409)
        self.enable()
        self.owner_api("attention/rules",rule,409)
        self.send()
        self.parent(None)
        self.publish()
        self.assertFalse(self.pull())
        self.assertEqual(self.owner_api("attention")["items"][0]["kind"],"blocked")
        self.parent(2)
        self.assertEqual(self.call("state")["auto_intake"],[])
        self.enable(revision=2)
        self.send("next")
        self.publish()
        self.owner_api("attention/rules",dict(recipient=3,hourly=0,revision=3))
        self.assertFalse(self.pull())

    def test_auto_stops_on_answer_and_manager_change(self):
        self.enable()
        mid=self.send()
        self.publish()
        self.api(self.claude,"messages",dict(to=2,nonce="answer",body="Done",reply=mid),201)
        self.assertFalse(self.pull())
        self.send("another")
        self.publish()
        job=self.pull()
        self.parent(None)
        self.finish(job,code=409)
        self.assertEqual(self.owner_api("attention")["items"][0]["kind"],"cancelled")

    def test_approval_owner_and_busy_stay_pending(self):
        self.enable(manager=1,hourly=1)
        self.send("root",owner=True)
        self.send("next",owner=True)
        self.load["idle_min"]=0
        self.publish()
        self.assertFalse(self.pull())
        self.load["idle_min"]=60
        self.publish()
        job=self.pull()
        self.finish(job)
        self.publish()
        self.assertFalse(self.pull())
        with patch("server.now",return_value=server.now()+3603):
            self.publish()
            self.assertTrue(self.pull())

    def test_snooze_reminder_and_dismissal(self):
        mid=self.send()
        action=f"attention/{mid}/decision"
        self.owner_api(action,dict(action="accept"),409)
        self.owner_api(action,dict(action="snooze"))
        self.assertFalse(self.owner_api("attention")["items"])
        with patch("server.now",return_value=server.now()+3700):
            self.assertTrue(self.owner_api("attention")["items"][0]["alert"])
            self.owner_api(action,dict(action="dismiss"))
            self.owner_api(f"messages/{mid}/run",self.route(),409)
            self.owner_api(action,dict(action="restore"))
            self.assertEqual(len(self.owner_api("attention")["items"]),1)

    def test_manual_keeps_work_and_newer_replies_safe(self):
        mid=self.send()
        self.api(self.claude,"message-work",dict(id=mid,status="running"))
        self.owner_api(f"messages/{mid}/run",self.route(),409)
        other=self.send("Other")
        self.api(self.claude,"messages",dict(to=2,nonce="answer",body="Done",reply=other),201)
        self.api(self.codex,f"messages/{other}/run",self.route(),409)
        self.assertFalse(self.pull())

    def test_managed_uses_original_thread_and_policy(self):
        lead=self.create("Lead")
        mid=self.owner_api("messages",dict(to=lead,subject="Review",body="Check",nonce="1"),201)["id"]
        for _ in range(2):
            self.owner_api(f"messages/{mid}/run",dict(managed=True))
        self.assertEqual(self.owner_api("messages",dict(to=lead,subject="Review",body="Check",nonce="1"))["id"],mid)
        self.finish(self.pull())
        self.assertEqual(len(self.owner_api(f"messages/{mid}")["messages"]),2)

    def test_model_drift_blocks_delivery(self):
        mid=self.send()
        self.call(f"messages/{mid}/run",self.route())
        self.telemetry["provider"]=dict(kind="kimi",model="kimi-k2.5",auth="api_key",ready=True,limits=False)
        self.publish()
        self.assertFalse(self.pull())

    def test_manager_distinct_from_coordinator_and_mail_only(self):
        manager=self.owner_api("connect",dict(device="Lead",entry={"name":"Lead","title":"Manager"}))["profiles"][0]["token"]
        sid=self.api(manager,"state")["me"]
        self.report(manager,"b"*32,offers=["inventory"])
        key=self.api(manager,"state")["fleet"]["connection"]
        self.owner_api("device-policy",self.policy(key,"b"*32,"secondary"))
        self.enable(manager=sid)
        self.assertEqual(self.api(manager,"state")["auto_intake"],[3])
        self.assertEqual(self.call("state")["auto_intake"],[])
        self.send("Unrelated")
        self.api(manager,"messages",dict(to=3,nonce="abc",body="FYI",subject="Note",skip_intake=True),201)
        self.publish()
        self.assertFalse(self.pull())
        self.api(manager,"messages",dict(to=3,nonce="xyz",body="Question",subject="Review"),201)
        self.assertEqual(self.api(manager,"messages?box=sent")["messages"][0]["intake"],"waiting")
        self.publish()
        job=self.pull()
        self.assertEqual(job["sender"],2)
        self.assertEqual(job["request"]["files"],{"request.txt":"Review\n\nQuestion"})
        self.finish(job)

    def test_reroute_only_unclaimed(self):
        new=self.owner_api("connect",dict(device="Other",entry={"seat":3}))["profiles"][0]["token"]
        machine="c"*32
        self.api(new,"hardware",dict(machine=machine,specs=dict(os="Windows"),telemetry=self.telemetry))
        target=self.api(new,"state")["fleet"]["connection"]
        self.owner_api("device-policy",self.policy(target,machine,"secondary"))
        mid=self.send()
        receipt=self.call(f"messages/{mid}/run",self.route())
        path=f"attention/{mid}/reroute"
        route=dict(self.route(),target=target,machine=machine)
        self.api(self.codex,path,route,403)
        self.owner_api(path,route)
        self.assertFalse(self.pull())
        job=self.api(new,"job-pull",{})
        self.assertEqual(job["id"],receipt["job"])
        self.owner_api(path,self.route(),409)

    def test_auto_rejects_secret_and_allows_next(self):
        self.enable()
        self.send("sl_"+"a"*43)
        self.publish()
        self.assertFalse(self.pull())
        self.assertEqual(self.owner_api("attention")["items"][0]["intake"],"invalid")
        self.send("another")
        self.publish()
        self.assertTrue(self.pull())
