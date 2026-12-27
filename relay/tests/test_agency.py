import json
import unittest
from unittest.mock import patch

from pathlib import Path

import monitor
import worker
import server
import test_collab


class AgencyTest(unittest.TestCase):
    api = test_collab.CollaborationTest.api
    policy = test_collab.CollaborationTest.policy
    report = test_collab.CollaborationTest.report
    publish = test_collab.CollaborationTest.publish
    setUp = test_collab.CollaborationTest.setUp

    def owner_api(self, path, body=None, code=200):
        return self.api(self.owner, path, body, code)

    def form(self,name,parent=None,**kw):
        return dict(dict(id=None,name=name,title="Consultant",focus="Check facts",parent=parent,
                    devices=[3],mode="analysis",memory="Note for "+name,revision=0,remember=False,forget=False),**kw)

    def create(self,name,parent=None,**kw):
        return self.owner_api("agency",self.form(name,parent,**kw))["id"]

    def assign(self,lead,nonce="test-owner",reply=None):
        data = dict(to=lead,subject="Project",body="Explain the problem",assignment=True,nonce=nonce,reply=reply)
        mid = self.owner_api("messages",data,201)["id"]
        self.assertEqual(self.owner_api("messages",data)["id"],mid)
        return mid

    def pull(self):
        return self.api(self.claude,"job-pull",{})

    def finish(self,job,summary="OK",status="done",code=200):
        return self.api(self.claude,"job-update",dict(id=job["id"],lease=job["lease"],status=status,
          result={},answer=dict(summary=summary,checks="Check one",edits=[]),
          usage=dict(input_tokens=42,output_tokens=17,cost_microusd=100,bad="ignored")),code)

    def delegate(self,job,*ids):
        return self.finish(job,json.dumps(dict(assignments=[dict(id=i,task=f"Research {i}") for i in ids])))

    def test_explicit_hierarchy_and_protected_identity(self):
        self.assertEqual(self.owner_api("agency"),dict(agents=[],runs=[],metrics=[]))
        lead=self.create("Lead")
        child=self.create("QA",lead)
        self.owner_api("agency",self.form("Lead",child,id=lead,revision=1),409)
        self.owner_api("agency",self.form("Other",devices=[2]),409)
        self.owner_api("agency",self.form("Other",memory="sl_"+"a"*43),400)
        self.owner_api("seat",dict(id=child,parent=None,name="QA",title="x"),403)
        self.owner_api("connect",dict(device="Bad",entry=dict(seat=child)),403)
        self.api(self.codex,"agency",code=403)
        self.api(self.codex,f"agency/{child}",code=403)
        self.api(self.codex,"agency",self.form("Other"),403)
        self.api(self.codex,"messages",dict(to=lead,body="Text",subject="Test",nonce="1",assignment=True),403)
        self.api(self.codex,"messages",dict(to=lead,body="Text",subject="Test",nonce="2"),201)
        self.assertEqual(self.pull(),{})
        self.assertEqual(self.owner_api("agency")["agents"][0]["unread"],1)
        mid=self.owner_api(f"agency/{lead}")["mail"][0]["id"]
        self.api(self.codex,f"agency/{lead}/read",dict(id=mid),403)
        self.owner_api(f"agency/{child}/read",dict(id=mid),404)
        self.owner_api(f"agency/{lead}/read",dict(id=mid))
        self.assertEqual(self.owner_api("agency")["agents"][0]["unread"],0)
        self.assertNotIn("Note for",json.dumps(self.call("state")))

    def test_manager_sessions_trace_and_followup(self):
        lead=self.create("Lead",remember=True)
        a=self.create("Dev",lead,mode="edit")
        b=self.create("QA",lead,mode="tests")
        run=self.assign(lead)
        self.assertFalse(self.call("delegations")["batches"])
        self.assertFalse(self.api(self.claude,"delegations")["batches"])
        self.api(self.codex,f"traces/{run}",code=403)
        self.owner_api("agency",self.form("Other",lead),409)
        plan=self.pull()
        ctx=plan["request"]["agent_session"]
        self.assertEqual(plan["sender"],2)
        self.assertEqual(ctx["stage"],"plan")
        self.assertEqual([r["id"] for r in ctx["reports"]],[a,b])
        self.assertNotIn("Note for Dev",json.dumps(plan))
        self.delegate(plan,a,b)
        first=self.pull()
        self.assertEqual(first["request"]["expert"]["name"],"Dev")
        self.assertEqual(first["request"]["agent_session"]["memory"],"Note for Dev")
        self.assertEqual(self.pull(),{})
        self.finish(first,"A report")
        self.finish(first,code=409)
        self.finish(self.pull(),"B report")
        merge=self.pull()
        ctx=merge["request"]["agent_session"]
        self.assertEqual(ctx["stage"],"merge")
        self.assertIn("A report",ctx["results"][0]["result"])
        self.assertIn("B report",ctx["results"][1]["result"])
        self.finish(merge,"Final deliverable")
        result=self.owner_api(f"messages/{run}")["messages"]
        self.assertEqual(len(result),2)
        self.assertEqual(result[-1]["sender"],lead)
        self.assertIn("Final deliverable",result[-1]["body"])
        self.assertEqual(len(self.owner_api(f"agency/{a}")["mail"]),2)
        self.assertNotIn("B report",json.dumps(self.owner_api(f"agency/{a}")))
        self.assertIn("Final deliverable",self.owner_api(f"agency/{lead}")["learned"])
        self.assertEqual(self.owner_api(f"agency/{b}")["learned"],"")
        trace=self.owner_api(f"traces/{run}")
        self.assertEqual(trace["run"]["status"],"done")
        self.assertEqual([s["stage"] for s in trace["spans"]],["plan","work","work","merge"])
        self.assertNotIn("report",json.dumps(trace))
        self.assertNotIn("bad",trace["spans"][0]["usage"])
        stats = {r["agent"]:r for r in self.owner_api("agency")["metrics"]}
        self.assertEqual(stats[lead]["attempts"],2)
        self.assertEqual(stats[lead]["priced"],2)
        self.assertEqual(stats[lead]["cost"],200)
        self.assertEqual(trace["spans"][0]["usage"]["input_tokens"],42)
        again=self.assign(lead,"more",run)
        ctx=self.pull()["request"]["agent_session"]
        self.assertIn("Final deliverable",ctx["history"][0]["answer"])
        self.owner_api(f"missions/{again}/cancel",{})
        fresh=self.assign(lead,"fresh")
        ctx=self.pull()["request"]["agent_session"]
        self.assertFalse(ctx["history"])
        self.assertIn("Final deliverable",ctx["notes"])
        self.owner_api(f"missions/{fresh}/cancel",{})
        self.owner_api("agency",self.form("Lead",id=lead,revision=1,forget=True))
        self.assertFalse(self.owner_api(f"agency/{lead}")["learned"])

    def test_unrelated_agent_and_bad_plan_blocked(self):
        lead=self.create("Lead")
        self.create("Dev",lead)
        other=self.create("Other")
        run=self.assign(lead)
        self.delegate(self.pull(),other)
        self.assertEqual(self.pull(),{})
        trace=self.owner_api(f"traces/{run}")
        self.assertEqual(trace["run"]["status"],"failed")
        self.assertEqual(trace["spans"][0]["reason"],"invalid_plan")
        self.assertFalse(self.owner_api(f"agency/{other}")["mail"])

    def test_nested_lead_and_combined_cancellation(self):
        lead=self.create("Lead")
        sub=self.create("Sub",lead)
        agent=self.create("Editor",sub)
        run=self.assign(lead)
        self.delegate(self.pull(),sub)
        self.delegate(self.pull(),agent)
        self.finish(self.pull(),"draft")
        self.finish(self.pull(),"review")
        job=self.pull()
        self.assertIn("review",job["request"]["agent_session"]["results"][0]["result"])
        self.owner_api("job-cancel",dict(id=job["id"]))
        self.finish(job,code=409)
        self.assertEqual(self.owner_api(f"traces/{run}")["run"]["status"],"cancelled")

    def test_worker_end_to_end(self):
        lead=self.create("Lead")
        editor=self.create("Editor",lead,mode="edit")
        run=self.assign(lead)
        expected=iter(["plan","work","merge"])

        def mock_cli(*args, **kwargs):
            prompt=kwargs["prompt"]
            stage=next(expected)
            self.assertIn('"stage":"'+stage+'"',prompt)
            self.assertIn('"agent_session":',prompt)
            self.assertIn('"expert":',prompt)
            if stage=="plan":
                text=json.dumps(dict(assignments=[dict(id=editor,task="Check the draft")]))
            elif stage=="work":
                self.assertNotIn("Note for Lead",prompt)
                text="Checked draft"
            else:
                self.assertIn("Checked draft",prompt)
                text="Approved"
            answer=dict(summary=text,checks="Check one",edits=[])
            return json.dumps(dict(result=json.dumps(answer),total_cost_usd=0.005,usage=dict(input_tokens=42)))
        with patch("agent.load",return_value=self.claude),patch("agent.api",side_effect=self.api), \
                patch("monitor.locate",return_value=Path("claude")),patch("worker.authenticated",return_value=True), \
                patch("monitor.activity",return_value=self.load),patch("monitor.snapshot",return_value=dict(load=self.load,tools={})), \
                patch("worker.run_command",side_effect=mock_cli):
            worker.configure("claude",None,None,None,2)
            identity=server.digest(self.claude)
            monitor.consent("claude").write_text(identity)
            for _ in range(3):
                worker.poll("claude",self.claude,worker.config_for("claude",identity))
        trace=self.owner_api(f"traces/{run}")
        self.assertEqual(trace["run"]["status"],"done")
        self.assertEqual(len(trace["spans"]),3)
        self.assertIn("Approved",self.owner_api("messages")["messages"][0]["body"])
        self.assertEqual(trace["spans"][0]["usage"]["cost_microusd"],5000)

    def test_interrupt_and_lease_retry_one_answer(self):
        agent=self.create("Editor")
        run=self.assign(agent)
        job=self.pull()
        self.finish(job,status="interrupted")
        with patch("server.now",return_value=server.now()+65):
            second=self.pull()
            self.assertEqual(second["id"],job["id"])
            self.finish(second)
        trace=self.owner_api(f"traces/{run}")
        self.assertEqual([s["status"] for s in trace["spans"]],["interrupted","done"])
        self.assertEqual(len(self.owner_api("messages")["messages"]),1)
