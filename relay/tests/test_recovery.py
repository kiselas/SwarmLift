import unittest
from unittest.mock import patch

import server
import test_collab
import teamwork


class RecoveryTest(unittest.TestCase):
    api = test_collab.CollaborationTest.api
    policy = test_collab.CollaborationTest.policy
    report = test_collab.CollaborationTest.report
    publish = test_collab.CollaborationTest.publish

    def setUp(self):
        test_collab.CollaborationTest.setUp(self)
        self.spec["parts"] = self.spec["parts"][:1]

    def extra(self):
        token = self.api(self.owner, "connect", dict(device="Spare",entry={"seat":3}))["profiles"][0]["token"]
        self.api(token,"hardware",dict(machine="d"*32, specs=dict(os="Linux"),telemetry=self.telemetry))
        self.api(self.owner,"device-policy",self.policy(4,"d"*32,"secondary"))
        return token

    def update(self, token, job, status="interrupted", code=200):
        info = dict(id=job["id"],lease=job["lease"],status=status,result={})
        if status=="done":
            info["answer"] = self.answer
        return self.api(token, "job-update", info, code)

    def test_move_only_interrupted_part_and_reject_old_result(self):
        other = self.extra()
        self.spec["parts"].append(dict(mode="docs",task="Document",write=["doc.md"]))
        receipt = self.call("delegate", self.body)
        first = self.api(self.claude,"job-pull",{})
        self.assertEqual(first["request"]["expert"]["mode"],"edit")
        self.update(self.claude, first, "done")
        job = self.api(self.claude,"job-pull",{})
        self.assertEqual(job["request"]["expert"]["mode"],"docs")
        self.update(self.claude, job)
        self.assertEqual(self.api(self.claude,"job-pull",{}),{})
        next_job = self.api(other,"job-pull",{})
        self.assertEqual(job["id"],next_job["id"])
        self.assertNotEqual(job["lease"],next_job["lease"])
        self.assertEqual(job["request"]["files"],next_job["request"]["files"])
        self.update(self.claude, job, "done",409)
        self.assertEqual(self.call("delegate",self.body),receipt)
        self.answer["edits"]=[]
        self.update(other,next_job,"done")
        result = teamwork.collect(self.call, receipt["batch"],self.spec["files"],expected_snapshot=receipt["snapshot"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["files"]["hello.py"],"print('hello')\n")
        records = {r["id"]:r for r in self.call("state")["fleet"]["jobs"]}
        self.assertEqual(records[first["id"]]["attempts"],1)
        self.assertEqual(records[job["id"]]["attempts"],2)
        self.assertEqual(records[job["id"]]["target"],4)

    def test_completed_work_keeps_its_original_expert(self):
        self.call("delegate",self.body)
        job=self.api(self.claude,"job-pull",{})
        self.update(self.claude,job,"done")
        profiles=self.call("state")["devices"][1]["experts"]
        profiles["edit"]["title"]="New profession"
        self.api(self.owner,"experts",dict(connection=3,machine=self.machine,profiles=profiles,revision=0))
        self.assertEqual(self.call("state")["fleet"]["jobs"][0]["expert"],job["request"]["expert"]["title"])

    def test_no_retry_of_failures_or_user_cancelled_tasks(self):
        self.call("delegate",self.body)
        job=self.api(self.claude,"job-pull",{})
        self.update(self.claude,job,"failed")
        self.api(self.owner,"job-resume",dict(id=job["id"]),409)
        self.assertEqual(self.api(self.claude,"job-pull",{}),{})

    def test_pinned_or_new_worker_cannot_receive_snapshot(self):
        self.call("delegate",self.body)
        other = self.extra()
        job = self.api(self.claude,"job-pull",{})
        self.update(self.claude,job)
        self.assertEqual(self.api(other,"job-pull",{}),{})
        self.call("delegate",dict(self.body,target=3,nonce="pin-second"))
        self.assertEqual(self.api(other,"job-pull",{}),{})
        self.assertEqual(self.call("state")["fleet"]["jobs"][0]["candidates"],[3])

    def test_expired_lease_is_pending_and_cancel_wins(self):
        other = self.extra()
        batch=self.call("delegate",self.body)["batch"]
        job=self.api(self.claude,"job-pull",{})
        with patch("server.now",return_value=server.now()+121):
            self.assertTrue(self.call(f"delegations/{batch}/progress")["pending"])
            self.assertTrue(teamwork.collect(self.call,batch)["pending"])
            again=self.api(other,"job-pull",{})
            self.assertEqual(again["id"],job["id"])
            self.call(f"delegations/{batch}/cancel",{})
            self.update(other,again,code=409)
            self.api(self.owner,"job-resume",dict(id=job["id"]),409)
            self.assertEqual(self.api(self.claude,"job-pull",{}),{})

    def test_user_activity_and_power_gate_recovery(self):
        self.call("delegate",self.body)
        job=self.api(self.claude,"job-pull",{})
        self.load["idle_min"]=0
        self.publish()
        self.assertTrue(self.update(self.claude,job,"running")["stop"])
        row=self.call("state")["fleet"]["jobs"][0]
        self.assertEqual(row["status"],"queued")
        self.assertEqual(row["recovery"]["reason"],"active")
        with patch("server.now",return_value=server.now()+90):
            self.assertEqual(self.api(self.claude,"job-pull",{}),{})
            self.load.update(idle_min=60,power="battery")
            self.publish()
            self.assertEqual(self.api(self.claude,"job-pull",{}),{})
            self.load["power"]="ac"
            self.publish()
            self.assertEqual(self.api(self.claude,"job-pull",{})["id"],job["id"])

    def test_role_selection_and_control(self):
        row=self.call("state")["devices"][1]
        roles=row["experts"]
        self.assertEqual(len(roles),5)
        roles["edit"].update(title="Frontend",focus="Check mobile layout")
        body=dict(connection=3,machine=self.machine,profiles=roles,revision=0)
        self.api(self.codex,"experts",body,403)
        self.api(self.owner,"experts",dict(body,machine="f"*32),409)
        self.api(self.owner,"experts",dict(body,profiles={}),400)
        self.api(self.owner,"experts",body)
        self.api(self.owner,"experts",body,409)
        self.call("delegate",self.body)
        job=self.api(self.claude,"job-pull",{})
        self.assertEqual(job["request"]["expert"]["title"],"Frontend")
        self.assertEqual(job["request"]["expert"]["focus"],"Check mobile layout")
        self.assertNotIn("experts",self.call("state?view=pulse")["devices"][1])
        self.update(self.claude,job)
        roles["edit"]["enabled"]=False
        self.api(self.owner,"experts",dict(body,revision=1))
        self.api(self.codex,"delegate",dict(self.body,nonce="another-job"),409)
        with patch("server.now",return_value=server.now()+65):
            self.assertEqual(self.api(self.claude,"job-pull",{}),{})

    def test_bounded_retries_and_explicit_recovery(self):
        self.call("delegate",self.body)
        clock=server.now()
        for attempt in range(5):
            with patch("server.now",return_value=clock+attempt*600):
                self.publish()
                job=self.api(self.claude,"job-pull",{})
                self.update(self.claude,job)
                self.assertEqual(self.api(self.claude,"job-pull",{}),{})
        self.assertEqual(self.call("state")["fleet"]["jobs"][0]["status"],"interrupted")
        self.api(self.codex,"job-resume",dict(id=job["id"]),403)
        self.api(self.owner,"job-resume",dict(id=job["id"]))
        self.publish()
        self.assertEqual(self.api(self.claude,"job-pull",{})["id"],job["id"])
