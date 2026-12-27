import unittest
from unittest.mock import patch
import server
import test_agency


class ControlTest(unittest.TestCase):
    base = test_agency.AgencyTest
    api, policy, report, publish = base.api,base.policy,base.report,base.publish
    setUp, owner_api, form, create = base.setUp,base.owner_api,base.form,base.create
    assign, pull, finish, delegate = base.assign,base.pull,base.finish,base.delegate

    def change(self,sid,**kw):
        path = f"agency/{sid}/policy"
        cfg = self.owner_api(path)
        doc = dict(revision=cfg["revision"],policy=dict(cfg["policy"],**kw))
        return self.owner_api(path,doc)

    def model(self,kind="openai",name="demo"):
        self.telemetry["provider"]=dict(kind=kind,model=name,auth="local" if kind=="ollama" else "api_key",
                                        ready=True,limits=True)
        self.publish()

    def test_revision_and_approval_per_attempt(self):
        sid = self.create("Reader")
        self.api(self.codex,"approvals",code=403)
        self.api(self.codex,f"agency/{sid}/policy",code=403)
        cfg = self.change(sid,accept="approval")
        self.owner_api(f"agency/{sid}/policy",dict(policy=cfg["policy"],revision=0),409)
        self.owner_api(f"agency/{sid}/policy",dict(policy=dict(cfg["policy"],calls=True),revision=1),400)
        run = self.assign(sid)
        self.assertFalse(self.pull())
        item, = self.owner_api("approvals")["items"]
        path = "approvals/"+str(item["id"])
        yes = dict(revision=item["revision"],allow=True)
        self.api(self.codex,path,yes,403)
        self.owner_api(path,yes)
        self.owner_api(path,yes,409)
        self.change(sid,calls=5)
        self.assertFalse(self.pull())
        self.owner_api(path,dict(revision=2,allow=True))
        job = self.pull()
        self.api(self.claude,"job-update",dict(id=job["id"],lease=job["lease"],status="interrupted"))
        item2, = self.owner_api("approvals")["items"]
        self.assertNotEqual(item["id"],item2["id"])
        self.owner_api("approvals/"+str(item2["id"]),dict(revision=2,allow=False))
        self.assertEqual(self.owner_api(f"traces/{run}")["run"]["status"],"cancelled")

    def test_limits_and_reconciliation(self):
        sid = self.create("Reviewer")
        self.change(sid,cost=50000,tokens=20000,seconds=300,calls=1)
        run = self.assign(sid)
        self.assertFalse(self.pull())  # Old CLI cannot enforce token or dollar limits.
        self.model()
        self.assertFalse(self.pull())
        self.change(sid,providers=["openai"],model="demo")
        self.assertFalse(self.pull())  # Missing prices.
        self.change(sid,input_price=1000000,output_price=2000000)
        job = self.pull()
        self.assertEqual(job["provider"],dict(kind="openai",model="demo"))
        budget = lambda:self.owner_api(f"traces/{run}")["budget"]
        self.assertEqual(budget(),dict(cost=24096,tokens=20000,seconds=300,open=1,calls=1,uncertain=0))
        self.finish(job)
        self.assertEqual(budget()["open"],0)
        self.assertEqual(budget()["tokens"],59)
        self.assertEqual(budget()["cost"],100)
        self.assign(sid,"new-owner")
        self.assertFalse(self.pull())

    def test_ancestor_and_shared_caps(self):
        lead = self.create("Lead")
        sub = self.create("Sub",lead)
        self.create("Writer",sub)
        self.change(lead,depth=1,team_calls=2)
        self.assign(lead)
        self.delegate(self.pull(),sub)
        subjob = self.pull()
        self.assertEqual(subjob["request"]["agent_session"]["stage"],"work")
        self.finish(subjob)
        self.assertFalse(self.pull())
        self.change(lead,team_calls=3)
        self.assertEqual(self.pull()["request"]["agent_session"]["stage"],"merge")

    def test_revocation_interrupts_running_child(self):
        lead = self.create("Lead")
        sub = self.create("Sub",lead)
        run = self.assign(lead)
        self.delegate(self.pull(),sub)
        job = self.pull()
        self.change(lead,delegate=False)
        self.assertTrue(self.finish(job)["stop"])
        self.assertEqual(self.owner_api(f"traces/{run}")["budget"]["open"],0)
        self.assertFalse(self.pull())

    def test_local_cost_zero_cancel_settles_and_rejects_late_answers(self):
        self.model("ollama")
        sid = self.create("Analyst")
        self.change(sid,team_cost=1,team_tokens=3000)
        run = self.assign(sid)
        self.assertFalse(self.pull())  # Telemetry alone cannot declare zero cost.
        self.change(sid,providers=["ollama"],model="demo")
        job = self.pull()
        self.assertEqual(job["limits"]["max_cost_microusd"],0)
        self.owner_api("job-cancel",dict(id=job["id"]))
        self.finish(job,code=409)
        spent = self.owner_api(f"traces/{run}")["budget"]
        self.assertEqual((spent["open"],spent["tokens"],spent["uncertain"]),(0,3000,1))

    def test_expired_result_cannot_commit(self):
        run = self.assign(self.create("Tester"))
        job = self.pull()
        stamp = server.now()
        with patch("server.now",return_value=stamp+180):
            self.finish(job,code=409)
            self.publish()
            self.assertEqual(self.owner_api(f"traces/{run}")["budget"]["open"],0)

    def test_two_workers_race_for_last_shared_call(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from test_recovery import RecoveryTest
        spare = RecoveryTest.extra(self)
        lead = self.create("Lead")
        left = self.create("Left",lead)
        right = self.create("Right",lead,devices=[4])
        self.change(lead,team_calls=2)
        run = self.assign(lead)
        self.delegate(self.pull(),left,right)
        gate = Barrier(2)
        def take(token):
            client = server.app.test_client()
            gate.wait(timeout=5)
            response = client.post("/agents/api/job-pull",json={},headers={"Authorization":"Bearer "+token})
            self.assertEqual(response.status_code,200)
            return response.json
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(take,[self.claude,spare]))
        self.assertEqual(sum(bool(j) for j in jobs),1)
        spent = self.owner_api(f"traces/{run}")["budget"]
        self.assertEqual((spent["open"],spent["calls"]),(1,2))

    def test_bad_provider_reports(self):
        for p in ({"kind":"ollama"},dict(kind="ollama",model="test",limits=True,ready=True,auth="api_key")):
            self.telemetry["provider"] = p
            self.api(self.claude,"hardware",dict(machine=self.machine,specs=dict(os="Linux"),telemetry=self.telemetry),400)

    def test_no_model_secret_in_report(self):
        self.telemetry["provider"]=dict(kind="openai",model="sk-xxxxxxxx",auth="api_key",ready=True,limits=True)
        self.api(self.claude,"hardware",dict(machine=self.machine,specs=dict(os="Windows"),telemetry=self.telemetry),400)
