import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent
import collab
import connect_device
import fleet
import monitor
import server
import teamwork
import test_dispatch
import worker


class CollaborationTest(unittest.TestCase):
    api=test_dispatch.DispatchTest.api
    policy=test_dispatch.DispatchTest.policy
    report=test_dispatch.DispatchTest.report

    def setUp(self):
        test_dispatch.DispatchTest.setUp(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = agent.STORE
        self.addCleanup(setattr,agent,"STORE",old)
        agent.STORE=Path(tmp.name)
        self.report(self.codex,"a"*32)
        self.api(self.owner,"device-policy",self.policy(2,"a"*32,"primary"))
        self.claude=self.api(self.owner,"connect",dict(device="Laptop-2",entry={"seat":3}))["profiles"][0]["token"]
        self.machine=agent.machine_id(self.claude)
        self.load=dict(cpu_pct=12,ram_pct=42,ram_free_mib=8192,disk_free_mib=24000,
                       idle_min=42,power="ac",session="open")
        self.telemetry=dict(agents=["claude"],tools={},offers=["collaborate"],load=self.load,
                            coordinator=2,claude_ready=True)
        self.publish()
        self.api(self.owner,"device-policy",self.policy(3,self.machine,"secondary"))
        self.spec=dict(goal="Fix the greeting",criteria="Exact spelling",environment="text",
                       files={"hello.py":"print('helo')\n","doc.md":""},
                       parts=[dict(mode="edit",task="Correct spelling",write=["hello.py"]),
                              dict(mode="docs",task="Write usage",write=["doc.md"])])
        self.body=dict(spec=self.spec,target=0,nonce="fixed-once")
        self.answer=dict(summary="Fixed spelling",checks="Verify output",
                         edits=[dict(file="hello.py",before="helo",after="hello")])
        self.call=lambda path,body=None:self.api(self.codex,path,body)

    def publish(self):
        self.api(self.claude,"hardware",dict(machine=self.machine,specs=dict(os="Windows"),telemetry=self.telemetry))

    def test_roundtrip_with_isolated_mock_cli(self):
        batch=teamwork.submit(self.call,self.spec,nonce=self.body["nonce"])
        self.assertEqual(self.call("delegate",self.body),batch)
        recovered,=self.call("delegations")["batches"]
        self.assertEqual(recovered["snapshot"],batch["snapshot"])
        self.assertEqual(self.api(self.claude,"delegations")["batches"],[])
        self.assertEqual(batch["target"],3)
        self.assertEqual(len(self.call("state")["fleet"]["jobs"]),2)
        self.assertNotIn("Correct spelling",json.dumps(self.call("state")))
        self.assertEqual(self.call("job-pull",{}),{})
        replies=[self.answer,dict(self.answer,edits=[dict(file="doc.md",before="",after="Run locally")])]
        with patch("agent.load",return_value=self.claude),patch("agent.api",side_effect=self.api), \
                patch("monitor.locate",return_value=Path("claude")),patch("worker.authenticated",return_value=True), \
                patch("monitor.activity",return_value=self.load),patch("monitor.snapshot",return_value=dict(load=self.load,tools={})), \
                patch("worker.run_command",side_effect=[json.dumps(dict(result=json.dumps(r))) for r in replies]) as command:
            worker.configure("claude",None,None,None,2)
            identity=server.digest(self.claude)
            monitor.consent("claude").write_text(identity)
            for _ in replies:
                worker.poll("claude",self.claude,worker.config_for("claude",identity))
            args=command.call_args.args[0]
            self.assertIn("--strict-mcp-config",args)
            self.assertEqual(args[args.index("--tools")+1],"")
            self.assertNotIn("Write usage",args)
            self.assertIn("Write usage",command.call_args.kwargs["prompt"])
        result=teamwork.collect(self.call,batch["batch"],self.spec["files"],expected_snapshot=batch["snapshot"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["conflicts"],[])
        self.assertEqual(result["files"],{"hello.py":"print('hello')\n","doc.md":"Run locally"})
        drift=teamwork.collect(self.call,batch["batch"],{"hello.py":"changed","doc.md":""})
        self.assertEqual(drift["conflicts"],["hello.py"])
        with self.assertRaises(ValueError):
            teamwork.collect(self.call,batch["batch"],expected_snapshot="incorrect")
        with patch("server.now",return_value=server.now()+8*86400):
            self.call("job-pull",{})
            self.assertEqual(self.call("delegations")["batches"],[])

    def test_permissions_and_cancellation(self):
        self.api(self.claude,"delegate",self.body,403)
        self.api(self.owner,"delegate",self.body,403)
        self.api(self.codex,"jobs",dict(kind="collaborate",source="",priority=1,review=False,nonce="test-fake"),400)
        self.api(self.codex,"delegate",dict(self.body,target=2),409)
        batch=self.call("delegate",self.body)["batch"]
        self.api(self.codex,"delegate",dict(self.body,spec=dict(self.spec,goal="other")),409)
        self.api(self.claude,f"delegations/{batch}",code=404)
        self.api(self.owner,f"delegations/{batch}",code=403)
        job=self.api(self.claude,"job-pull",{})
        self.assertEqual(self.call(f"delegations/{batch}/cancel",{})["cancelled"],2)
        self.api(self.claude,"job-update",dict(job,status="done",result={},answer=self.answer),409)
        self.assertFalse(teamwork.collect(self.call,batch)["pending"])

    def test_validation(self):
        for name in collab.RECIPES:
            collab.validate(dict(self.spec,parts=[collab.recipe(name)]))
        for path in ["../secret","D:/share",".env","lib/.git/sub","config.pem","NUL","id_rsa","dir/../x"]:
            with self.assertRaises(ValueError):
                collab.filename(path)
        spec=self.spec
        self.api(self.codex,"delegate",dict(self.body,spec=dict(spec,parts=[spec["parts"][0]]*2)),400)
        self.api(self.codex,"delegate",dict(self.body,spec=dict(spec,goal="sl_"+"a"*43)),400)
        self.api(self.codex,"delegate",dict(self.body,spec=dict(spec,environment="portal")),409)
        self.call("delegate",self.body)
        job=self.api(self.claude,"job-pull",{})
        for change in (dict(file="doc.md",before="",after="other"),dict(file="hello.py",before="wrong",after="x")):
            reply=dict(self.answer,edits=[change])
            self.api(self.claude,"job-update",dict(job,status="done",result={},answer=reply),400)
        self.api(self.claude,"job-update",dict(job,status="done",result={},answer=self.answer))
        self.assertNotIn("Fixed spelling",json.dumps(self.call("state")))

    def test_readiness(self):
        data=teamwork.audit(self.call("state"))
        self.assertEqual(data["devices"][0]["status"],"coordinator")
        self.assertEqual(data["devices"][1]["status"],"ready")
        self.telemetry["claude_ready"]=False
        self.publish()
        self.api(self.codex,"delegate",self.body,409)
        self.telemetry.update(claude_ready=True,coordinator=8)
        self.publish()
        self.api(self.codex,"delegate",self.body,409)
        self.telemetry.update(coordinator=2)
        self.publish()
        with patch("server.now",return_value=server.now()+200):
            self.api(self.codex,"delegate",self.body,409)

    def test_solo_skips_upload_even_for_retries(self):
        self.api(self.owner,"fleet-pause",{"paused":True})
        requests=[]
        def capture(path,body=None):
            requests.append((path,body))
            return self.call(path,body)
        for nonce in (None,"unique-retry"):
            result=teamwork.submit(capture,self.spec,nonce=nonce)
            self.assertFalse(result["queued"])
            self.assertEqual(result["mode"],"solo")
        self.assertTrue(all(body is None for path,body in requests))
        self.assertFalse(self.call("state")["fleet"]["jobs"])

    def test_busy_retries_recover_receipt_without_resubmitting(self):
        receipt=teamwork.submit(self.call,self.spec,nonce="recover-receipt")
        self.api(self.claude,"job-pull",{})
        self.assertEqual(teamwork.submit(self.call,self.spec,nonce="recover-receipt"),receipt)
        self.assertEqual(self.api(self.claude,"delegations/receipt/recover-receipt"),{})
        with self.assertRaises(ValueError):
            teamwork.submit(self.call,dict(self.spec,goal="new"),nonce="recover-receipt")
        self.assertFalse(teamwork.submit(self.call,self.spec)["queued"])
        self.api(self.codex,"delegate",dict(self.body,nonce="different"),409)
        self.assertEqual(len(self.call("state")["fleet"]["jobs"]),2)

    def test_wait_polls_metadata_then_downloads_once(self):
        batch=teamwork.submit(self.call,self.spec)["batch"]
        path=f"delegations/{batch}"
        report=self.call(path+"/progress")
        self.assertEqual(set(report["parts"][0]),{"id","status","expires"})
        self.api(self.claude,path+"/progress",code=404)
        paths=[]
        def capture(p):
            paths.append(p)
            return self.call(p)
        def finish(_):
            self.call(path+"/cancel",{})
        with patch("teamwork.time.sleep",side_effect=finish):
            result=teamwork.collect(capture,batch,wait=10)
        self.assertFalse(result["pending"])
        self.assertEqual(paths.count(path),1)
        self.assertEqual(paths.count(path+"/progress"),2)

    def test_prepare_trusted_project(self):
        cfg=dict(repo="owner/trusted",sync=True,disk="")
        job=dict(kind="prepare",source="owner/trusted@"+"a"*40)
        with tempfile.TemporaryDirectory() as tmp,patch("monitor.locate",side_effect=lambda n:Path(n)), \
                patch("worker.run_command",return_value="a"*40) as run:
            root=Path(tmp)
            (root/"project").mkdir()
            for f in ["package-lock.json","uv.lock","pyproject.toml"]:
                (root/"project"/f).touch()
            result=worker.execute(job,cfg,root,lambda **kw:None)
            self.assertIn("npm",result["summary"])
            self.assertIn("uv",result["summary"])
            self.assertIn("--frozen",run.call_args.args[0])
            self.assertIn("--no-build",run.call_args.args[0])

    def test_existing_laptop_pairs_only_to_authorized_primary(self):
        agent.file_for("claude").touch()
        with patch("agent.load",return_value=self.claude),patch("agent.api",side_effect=self.api), \
                patch("shutil.which",return_value="claude"),patch("connect_device.yes",return_value=True), \
                patch("subprocess.run") as run,patch("builtins.print"):
            connect_device.pair_claude()
            args=run.call_args.args[0]
            self.assertEqual(args[args.index("--coordinator")+1],"2")
            self.assertNotIn("--repo",args)
            self.assertNotIn("--disk",args)
            self.api(self.owner,"device-policy",self.policy(2,"a"*32,"primary",1,submit=False))
            with self.assertRaises(SystemExit):
                connect_device.pair_claude()
            run.assert_called_once()
