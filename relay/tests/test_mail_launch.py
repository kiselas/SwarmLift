"""Exercise the mail + lease boundary without any real client, credentials or provider."""
import json
import unittest
from unittest.mock import patch

import server
import test_agency


class LaunchTests(unittest.TestCase):
    base = test_agency.AgencyTest
    api, policy, report, publish = base.api, base.policy, base.report, base.publish
    assign, create, form, owner_api = base.assign, base.create, base.form, base.owner_api
    pull, finish = base.pull, base.finish

    def setUp(self):
        self.base.setUp(self)
        self.letter = dict(to=3,subject="Review request",body="Bounded task text",nonce="once",
                           target=3,machine=self.machine,mode="review")

    def launch(self, token, code=201, **updates):
        return self.api(token,"messages/run",dict(self.letter,**updates),code)

    def test_owner_gets_exactly_one_answer_without_coordinator_access(self):
        result = self.launch(self.owner)
        self.assertEqual(self.launch(self.owner,200),result)
        self.assertEqual(self.call("delegations")["batches"],[])
        self.api(self.codex,"delegations/"+str(result["job"]),code=404)
        self.api(self.codex,"messages/"+str(result["id"]),code=404)
        self.assertNotIn("Bounded task text",json.dumps(self.call("state")))
        def thread():
            return self.owner_api("messages/"+str(result["id"]))["messages"]
        self.assertEqual(thread()[0]["work"]["status"],"queued")
        self.assertIsNone(thread()[0]["read"])
        job=self.pull()
        self.assertEqual(job["sender"],2)
        self.assertEqual(job["id"],result["job"])
        self.assertEqual(job["request"]["files"],{"request.txt":"Review request\n\nBounded task text"})
        self.assertEqual(job["request"]["part"]["write"],[])
        self.assertEqual(thread()[0]["work"]["status"],"running")
        self.assertTrue(thread()[0]["read"])
        self.assertEqual(self.launch(self.owner,200),result)
        self.finish(job,"Report")
        self.finish(job,"Duplicate",code=409)
        self.assertEqual(self.launch(self.owner,200),result)
        sent,reply=thread()
        self.assertEqual(sent["work"]["status"],"done")
        self.assertTrue(sent["work"]["answered"])
        self.assertEqual((reply["recipient"],reply["sender"],reply["thread"]),(1,3,sent["id"]))
        self.assertIn("Report",reply["body"])
        self.assertIn("Check one",reply["body"])
        self.assertEqual(self.pull(),{})

    def test_coordinator_and_followup_share_no_prior_history(self):
        original=self.api(self.codex,"messages",dict(to=3,subject="Original",body="Not shared",nonce="earlier"),201)
        result=self.launch(self.codex,reply=original["id"],subject="Original",mode="analysis")
        job=self.pull()
        self.assertNotIn("Not shared",json.dumps(job))
        self.assertEqual(job["source"],"analysis")
        self.finish(job)
        thread=self.call("messages/"+str(original["id"]))["messages"]
        self.assertEqual(len(thread),3)
        self.assertEqual(thread[1]["id"],result["id"])
        self.assertEqual(thread[2]["recipient"],2)
        self.assertEqual(thread[2]["thread"],original["id"])
        self.assertEqual(self.call("delegations")["batches"][0]["batch"],result["job"])

    def test_denial_rolls_back_both_writes(self):
        self.launch(self.owner,409,machine="f"*32)
        self.launch(self.owner,409,to=2)
        self.launch(self.owner,400,mode="edit")
        self.launch(self.owner,400,body="sl_"+"a"*43)
        self.launch(self.owner,400,assignment=True)
        self.api(self.owner,"fleet-pause",dict(paused=True))
        self.launch(self.owner,409)
        self.api(self.owner,"fleet-pause",dict(paused=False))
        self.load["idle_min"]=0
        self.publish()
        self.launch(self.codex,409)
        self.assertEqual(self.api(self.claude,"messages")["messages"],[])
        self.assertEqual(self.call("state")["fleet"]["jobs"],[])
        self.load["idle_min"]=42
        self.publish()
        self.launch(self.codex)
        self.assertEqual(len(self.api(self.claude,"messages")["messages"]),1)

    def test_plain_mail_cannot_be_upgraded_by_reusing_nonce(self):
        plain={k:self.letter[k] for k in ("to","subject","body","nonce")}
        self.api(self.codex,"messages",plain,201)
        self.launch(self.codex,409)
        self.assertEqual(self.pull(),{})
        self.launch(self.owner)
        self.launch(self.owner,409,mode="analysis")
        self.launch(self.owner,409,body="Changed")
        self.api(self.owner,"messages",plain,409)
        self.assertEqual(len(self.call("state")["fleet"]["jobs"]),1)

    def test_no_result_on_failure_or_cancel(self):
        result=self.launch(self.owner)
        self.finish(self.pull(),status="failed")
        msg,=self.owner_api("messages/"+str(result["id"]))["messages"]
        self.assertEqual(msg["work"]["status"],"failed")
        self.assertIsNone(msg["work"]["answered"])
        other=self.launch(self.owner,nonce="new")
        self.api(self.owner,"job-cancel",dict(id=other["job"]))
        self.assertFalse(self.pull())
        msg,=self.owner_api("messages/"+str(other["id"]))["messages"]
        self.assertEqual(msg["work"]["status"],"cancelled")

    def test_expired_or_replaced_device_and_wrong_author(self):
        with patch("server.now",return_value=server.now()+181):
            self.launch(self.owner,409)
        self.api(self.owner,"device-policy",self.policy(2,"a"*32,"primary",rev=1,submit=False))
        self.launch(self.owner,409)
        self.launch(self.codex,409)
        self.assertFalse(self.pull())
