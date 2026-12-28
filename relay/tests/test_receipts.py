import json
import unittest
from unittest.mock import patch

import server
import test_agency
import usage_limits as limits


class ReceiptTests(unittest.TestCase):
    base = test_agency.AgencyTest
    api, policy, report, publish = base.api, base.policy, base.report, base.publish
    assign, create, form, owner_api = base.assign, base.create, base.form, base.owner_api
    pull, finish = base.pull, base.finish

    def setUp(self):
        self.base.setUp(self)
        self.mid = self.api(self.codex,"messages",dict(to=3,nonce="test",body="private body",
                                                      subject="private subject"),201)["id"]

    def receipt(self):
        return self.call(f"messages/{self.mid}")["messages"][0]

    def test_explicit_work_and_answer(self):
        self.assertIsNone(self.receipt()["read"])
        self.assertNotIn("work",self.receipt())
        self.api(self.codex,"message-work",dict(id=self.mid,status="running"),404)
        def work(status,code=200):
            self.api(self.claude,"message-work",dict(id=self.mid,status=status),code)
        work("running")
        event = self.receipt()
        self.assertEqual(event["read"],event["work"]["started"])
        work("done")
        work("running",409)
        self.assertEqual(self.receipt()["work"]["status"],"done")
        self.api(self.claude,"messages",dict(to=2,nonce="answer",body="Done",reply=self.mid),201)
        self.assertTrue(self.receipt()["work"]["answered"])
        self.api(self.claude,"mail-log",code=403)
        audit = self.owner_api("mail-log")
        self.assertNotIn("private",json.dumps(audit))
        self.assertEqual(audit["messages"][1]["work"]["status"],"done")
        self.assertEqual(self.api(self.claude,"messages?fields=id")["messages"],[{"id":self.mid}])

    def test_reply_marks_only_parent(self):
        other = self.api(self.codex,"messages",dict(to=3,nonce="other",body="other",reply=self.mid),201)["id"]
        self.api(self.claude,"messages",dict(to=2,nonce="reply",body="ok",reply=self.mid),201)
        self.assertTrue(self.receipt()["read"])
        self.assertIsNone(self.receipt()["work"]["started"])
        self.assertIsNone(self.call(f"messages/{other}")["messages"][1]["read"])

    def test_link_does_not_open_mail(self):
        data = dict(self.body,message_id=self.mid,target=3)
        self.api(self.codex,"delegate",dict(data,target=0),400)
        self.api(self.codex,"delegate",dict(data,message_id=1234),403)
        result = self.call("delegate",data)
        self.assertEqual(result,self.call("delegate",data))
        self.assertEqual(self.receipt()["work"]["status"],"queued")
        job = self.pull()
        self.assertNotIn("private body",json.dumps(job))
        self.assertEqual(self.receipt()["work"]["status"],"running")
        self.assertIsNone(self.receipt()["read"])
        self.call(f"delegations/{result['batch']}/cancel",{})
        self.assertEqual(self.receipt()["work"]["status"],"cancelled")

    def test_mission_start_only_on_lease(self):
        mid = self.assign(self.create("Lead"))
        def message():
            return self.owner_api(f"messages/{mid}")["messages"][0]
        self.assertEqual(message()["work"]["status"],"queued")
        self.assertFalse(message()["work"]["started"])
        job=self.pull()
        self.assertEqual(message()["work"]["status"],"running")
        self.assertTrue(message()["read"])
        self.finish(job)
        self.assertEqual(message()["work"]["status"],"done")

    def test_quota_privacy_validation_and_expiry(self):
        t = server.now()
        data = dict(rate_limits=dict(five_hour=dict(used_percentage=87.5,resets_at=t+100),
                                     seven_day=dict(used_percentage=0)),
                    context_window=dict(remaining_percentage=40),model=dict(id="claude-test"),
                    transcript_path="private",email="private@example.org")
        result = limits.claude(data)
        self.assertEqual([x["remaining"] for x in result["windows"]],[12.5,100])
        self.assertNotIn("private",json.dumps(result))
        packet = dict(machine=self.machine,reports={"claude":result})
        self.api(self.codex,"sessions/limits",packet,403)
        self.api(self.claude,"sessions/limits",packet)
        self.assertEqual(self.owner_api("sessions")["limits"][0]["report"],result)
        self.assertNotIn("claude-test",json.dumps(self.call("state")))
        self.api(self.codex,"sessions",code=403)
        with patch("server.now",return_value=t+901):
            self.assertIsNone(self.owner_api("sessions")["limits"][0]["report"])
        result["windows"][0]["remaining"]=101
        self.api(self.claude,"sessions/limits",packet,400)
        result["windows"][0]["remaining"]=True
        self.api(self.claude,"sessions/limits",packet,400)
        self.assertFalse(limits.valid({"unknown":result}))

    def test_codex_multi_windows(self):
        result = limits.codex({"rateLimitsByLimitId":{
            "codex":{"primary":{"usedPercent":25,"windowDurationMins":300},"secondary":None},
            "other":{"primary":{"usedPercent":100},"secondary":{"usedPercent":None}}},
            "rateLimits":{"primary":{"usedPercent":50}}})
        self.assertEqual([w["remaining"] for w in result["windows"]],[75,0])
        self.assertTrue(limits.valid({"codex":result}))
        self.assertEqual(limits.codex({})["windows"],[])
