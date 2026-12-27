import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent
import monitor
import worker
import fleet
import server
import test_mail


class DispatchTest(unittest.TestCase):
    setUp = test_mail.MailTest.setUp
    api = test_mail.MailTest.api

    def report(self, token, machine, offers=fleet.KINDS, **changes):
        load = dict(cpu_pct=5,gpu_pct=20,ram_free_mib=8192,ram_pct=42,disk_free_mib=20000,
                    session="open",idle_min=26,power="ac")
        load.update(changes)
        telemetry = dict(load=load,agents=[],tools={},offers=list(offers),repo="test/project")
        return self.api(token,"hardware",dict(machine=machine,specs=dict(os="Windows"),telemetry=telemetry))

    def policy(self, key, machine, role="compute", rev=0, **changes):
        policy = dict(fleet.PRESETS[role], **changes)
        return dict(connection=key,machine=machine,policy=policy,revision=rev)

    def onboard(self, **kw):
        self.report(self.codex,"a"*32,**kw)
        self.api(self.owner,"device-policy",self.policy(2,"a"*32))

    def job(self, kind="inventory", nonce="unique-001", **kw):
        return dict(kind=kind, source="test/project" if kind in fleet.CODE else "",
                    priority=1, review=False, nonce=nonce) | kw

    def test_device_profile_survives_reports_and_preserves_identity(self):
        machine = "a"*32
        self.onboard()
        def info():
            return self.api(self.owner, "state")["devices"][0]
        before = info()
        path = "device-profile"
        values = dict(cpu="CPU edited", ram_mib=32768, gpus=["A","B"])
        data = dict(connection=2, machine=machine, revision=0, device="New laptop", overrides=values)
        self.api(self.owner, path, dict(data, machine="f"*32), 409)
        self.api(self.owner, path, data)
        self.api(self.codex, path, data, 409)
        self.assertEqual(self.api(self.codex,"state")["device"], "New laptop")
        self.assertEqual(self.api(self.owner,"team-rules")["members"][0]["device"], "New laptop")
        after = info()
        for key in ("connection","seat","approved","machine","policy","revision","updated","availability"):
            self.assertEqual(before[key], after[key])
        self.assertEqual(after["specs"]["telemetry"], before["specs"]["telemetry"])
        self.assertNotIn("profile", self.api(self.owner,"state?view=pulse")["devices"][0])
        self.report(self.codex, machine, cpu_pct=17)
        row = info()
        self.assertEqual(row["specs"]["telemetry"]["load"]["cpu_pct"], 17)
        self.assertEqual(row["profile"]["overrides"], values)
        self.assertEqual(row["specs"]["cpu"], "CPU edited")
        self.assertNotIn("cpu", row["profile"]["detected"])
        self.api(self.codex, path, dict(data, revision=1, overrides={}))
        self.assertNotIn("cpu", info()["specs"])
        self.api(self.owner, path, dict(data, revision=2))
        self.report(self.codex, "b"*32)
        self.assertEqual(info()["profile"]["overrides"], {})
        self.assertFalse(info()["approved"])

    def test_device_profile_scope_and_validation(self):
        path = "device-profile"
        data = dict(connection=2, machine=None, device="Offline", revision=0, overrides={"cores":8})
        self.api(self.codex, path, dict(data, connection=3), 403)
        self.api(self.owner, path, dict(data, connection=1), 404)
        self.api(self.owner, path, dict(data, device=" "), 400)
        for override in (dict(telemetry={}),dict(offers=[]),dict(cores=True),dict(threads=-1),
                         dict(gpus=["A"]*17),dict(gpus=[" "]),dict(ram_mib=0),dict(cpu="A"*129)):
            self.api(self.owner, path, dict(data, overrides=override), 400)
        self.api(self.codex, path, data)
        device = self.api(self.owner,"state")["devices"][0]
        self.assertIsNone(device["updated"])
        self.assertFalse(device["approved"])
        self.assertEqual(device["specs"]["cores"], 8)
        self.report(self.codex, "a"*32)
        self.assertEqual(self.api(self.owner,"state")["devices"][0]["specs"]["cores"], 8)

    def test_pulse_omits_private_payloads_and_expires(self):
        self.onboard()
        def pulse():
            return self.api(self.owner, "state?view=pulse")
        self.api(self.owner, "jobs", self.job())
        snapshot = pulse()
        self.assertEqual(set(snapshot), {"server_time", "seats", "devices", "fleet"})
        row = snapshot["devices"][0]
        self.assertEqual(row["availability"]["inventory"],"ready")
        self.assertEqual(set(row["specs"]["telemetry"]), {"load","fresh","coordinator","claude_ready"})
        self.assertNotIn("test/project",json.dumps(snapshot))
        self.assertEqual(snapshot["fleet"]["jobs"][0]["status"],"queued")
        job = self.api(self.codex,"job-pull",{})
        current = pulse()
        self.assertTrue(current["devices"][0]["busy"])
        self.assertEqual(current["fleet"]["jobs"],[dict(kind="inventory",id=job["id"],
                                                       machine="a"*32,status="running")])
        with patch("server.now",return_value=server.now()+200):
            expired=pulse()
        self.assertEqual(expired["fleet"]["jobs"],[])
        self.assertNotIn("load",expired["devices"][0]["specs"]["telemetry"])

    def test_owner_only_rules_and_revocation(self):
        p = self.policy(2,"a"*32,"primary")
        self.api(self.owner,"device-policy",p,409)
        self.report(self.codex,"a"*32)
        self.api(self.codex,"device-policy",p,403)
        self.api(self.codex,"jobs",self.job(),403)
        for bad in (dict(cpu=True), dict(gpu=101),dict(allow=["shell"]),dict(role="unknown"),dict(extra=1)):
            self.api(self.owner,"device-policy",dict(p,policy=p["policy"]|bad),400)
        self.api(self.owner,"device-policy",p)
        self.api(self.owner,"device-policy",p,409)
        self.api(self.codex,"jobs",self.job("tests"))
        self.assertEqual(self.api(self.codex,"job-pull",{}),{})
        self.report(self.codex,"b"*32)
        self.api(self.codex,"jobs",self.job(),403)
        self.api(self.owner,"revoke",dict(id=2))
        self.assertEqual(self.api(self.owner,"state")["fleet"]["jobs"][0]["status"],"cancelled")

    def test_idle_power_stale_and_environment(self):
        self.onboard(idle_min=0)
        self.api(self.owner,"jobs",self.job("tests"))
        for changes in (dict(idle_min=2),dict(session="unknown"),dict(power="battery"),dict(cpu_pct=99),
                        dict(gpu_pct=98),dict(offers=["checkout"]),dict(ram_free_mib=25)):
            self.report(self.codex,"a"*32,**changes)
            self.assertEqual(self.api(self.codex,"job-pull",{}),{})
        self.report(self.codex,"a"*32)
        with patch("server.now",return_value=server.now()+181):
            self.assertEqual(self.api(self.codex,"job-pull",{}),{})
        self.api(self.owner,"fleet-pause",dict(paused=True))
        self.assertEqual(self.api(self.codex,"job-pull",{}),{})
        self.api(self.owner,"fleet-pause",dict(paused=False))
        self.assertEqual(self.api(self.codex,"job-pull",{})["kind"],"tests")

    def test_routing_leases_reviews_and_cancellation(self):
        self.onboard()
        other=self.api(self.owner,"connect",dict(device="PC",entry={"seat":3}))["profiles"][0]["token"]
        self.report(other,"b"*32)
        self.api(self.owner,"device-policy",self.policy(3,"b"*32,"dedicated"))
        self.api(self.owner,"jobs",self.job())
        urgent = self.job("tests","urgent-001",priority=3,review=True)
        self.api(self.owner,"jobs",urgent)
        self.api(self.owner,"jobs",urgent)
        self.api(self.owner,"jobs",dict(urgent,priority=1),409)
        self.api(self.owner,"jobs",dict(urgent,cmd="echo"),400)
        self.api(self.owner,"jobs",dict(urgent,source="file:///tmp"),400)
        job=self.api(self.codex,"job-pull",{})
        self.assertEqual(job["kind"], "inventory")
        fast=self.api(other,"job-pull",{})
        self.assertEqual(fast["kind"], "tests")
        self.assertEqual(self.api(other,"job-pull",{}),{})
        msg=dict(id=fast["id"],lease=fast["lease"],status="done",result={"summary":"OK"})
        self.api(self.codex,"job-update",msg,409)
        self.api(other,"job-update",dict(msg,lease="bad"),409)
        self.api(other,"job-update",dict(msg,status="running"))
        self.api(other,"job-update",msg)
        self.api(other,"job-update",msg,409)
        review=self.api(other,"job-pull",{})
        self.assertEqual(review["parent"],dict(kind="tests",status="done"))
        self.api(self.owner,"job-cancel",dict(id=review["id"]))
        self.api(other,"job-update",dict(id=review["id"],lease=review["lease"],status="running"),409)
        with patch("server.now",return_value=server.now()+125):
            # The higher-scored PC is free again, so the expired job migrates to it.
            self.assertEqual(self.api(self.codex,"job-pull",{}),{})
            again=self.api(other,"job-pull",{})
            self.assertEqual(again["id"],job["id"])
            self.assertNotEqual(again["lease"],job["lease"])
            self.api(self.codex,"job-update",dict(job,status="done",result={}),409)

    def test_live_return_stops_job(self):
        self.onboard()
        self.api(self.owner,"jobs",self.job())
        job=self.api(self.codex,"job-pull",{})
        self.report(self.codex,"a"*32,idle_min=0)
        self.assertTrue(self.api(self.codex,"job-update",dict(job,status="running"))["stop"])

    def test_pause_while_running_preserves_id_and_blocks_new_leases(self):
        self.onboard()
        self.api(self.owner,"jobs",self.job("build"))
        job=self.api(self.codex,"job-pull",{})
        self.api(self.owner,"fleet-pause",dict(paused=True))
        self.assertTrue(self.api(self.codex,"job-update",dict(job,status="running"))["stop"])
        with patch("server.now",return_value=server.now()+65):
            self.assertEqual(self.api(self.codex,"job-pull",{}),{})
            self.api(self.owner,"fleet-pause",dict(paused=False))
            again=self.api(self.codex,"job-pull",{})
            self.assertEqual(job["id"],again["id"])
            self.assertNotEqual(job["lease"],again["lease"])

    def test_monitor_avoids_pulls_when_work_not_possible(self):
        self.onboard()
        def hint(**kw):
            return self.report(self.codex,"a"*32,**kw)["pull"]
        self.assertFalse(hint())
        self.api(self.owner,"jobs",self.job("tests"))
        self.assertFalse(hint(idle_min=0))
        self.assertFalse(hint(power="battery"))
        self.assertFalse(hint(offers=["inventory"]))
        self.assertTrue(hint())
        self.assertEqual(self.api(self.owner,"state")["devices"][0]["availability"]["tests"],"ready")
        self.api(self.owner,"fleet-pause",{"paused":True})
        self.assertFalse(hint())
        self.api(self.owner,"fleet-pause",{"paused":False})
        self.assertTrue(hint())
        self.assertTrue(self.api(self.codex,"job-pull",{}))
        self.assertFalse(hint())

    def test_monitor_recycles_lost_reservation_without_empty_pulls(self):
        self.onboard()
        self.api(self.owner,"jobs",self.job())
        self.api(self.codex,"job-pull",{})
        with patch("server.now",return_value=server.now()+130):
            self.assertTrue(self.report(self.codex,"a"*32)["pull"])
            self.assertEqual(self.api(self.owner,"state")["fleet"]["jobs"][0]["status"],"queued")

    def test_client_to_queue_artifact_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent,"STORE",Path(tmp)), \
                patch("agent.load",return_value=self.codex), patch("agent.api",side_effect=self.api):
            machine=agent.machine_id(self.codex)
            self.report(self.codex,machine)
            self.api(self.owner,"device-policy",self.policy(2,machine))
            self.api(self.owner,"jobs",self.job())
            worker.configure("codex",None,Path(tmp),None)
            identity=server.digest(self.codex)
            monitor.consent("codex").write_text(identity)
            load=self.api(self.owner,"state")["devices"][0]["specs"]["telemetry"]["load"]
            with patch("monitor.activity",return_value=load),patch("monitor.snapshot",return_value=dict(load=load,tools={})), \
                    patch("monitor.inventory",return_value=dict(tools={})):
                worker.poll("codex",self.codex,worker.config_for("codex",identity))
            job=self.api(self.owner,"state")["fleet"]["jobs"][0]
            self.assertEqual(job["status"],"done")
            path=Path(tmp)/job["result"]["artifact"]
            self.assertEqual(json.loads(path.read_text(encoding="utf8"))["kind"],"inventory")
            self.assertEqual(worker.file_digest(path,lambda:None),job["result"]["digest"])

    def test_only_trusted_main_and_named_npm_scripts(self):
        cfg = {"repo":"test/project","disk":""}
        job = dict(kind="tests",source="test/project@" + "a"*40)
        with tempfile.TemporaryDirectory() as tmp, patch("worker.run_command") as run, \
                patch("monitor.locate", return_value=Path("/bin/mock")):
            root = Path(tmp)
            (root/"project").mkdir()
            (root/"project/package-lock.json").touch()
            run.return_value = "a"*40
            result = worker.execute(job,cfg,root,lambda **kw:None)
            self.assertEqual(result["commit"],"a"*40)
            self.assertIn("https://github.com/test/project.git",run.call_args_list[0].args[0])
            self.assertEqual(run.call_args.args[0][-2:],["run","test:unit"])
            with self.assertRaises(worker.Stop):
                worker.execute(dict(job,source="other/project"),cfg,root,lambda **kw:None)
            with self.assertRaises(RuntimeError):
                worker.execute(dict(job,source="test/project@"+"b"*40),cfg,root,lambda **kw:None)

    def test_review_ignores_external_content(self):
        with patch("worker.run_command",return_value="Review") as run, patch("monitor.locate",return_value="claude"):
            result=worker.execute(dict(kind="review",source="",parent=dict(kind="build",status="done",text="untrusted")),
                                  dict(reviewer="claude",disk=""),None,None)
            self.assertNotIn("untrusted",str(run.call_args))
            self.assertEqual(result["summary"],"Review")

    def test_video_rejects_bad_digest(self):
        with tempfile.TemporaryDirectory() as tmp,patch("worker.run_command") as run:
            root=Path(tmp)
            folder=root/"SwarmLift"/"input"
            folder.mkdir(parents=True)
            src="a"*64
            (folder/(src+".mp4")).write_bytes(b"wrong file")
            with self.assertRaises(RuntimeError):
                worker.execute(dict(kind="video",source=src),dict(disk=tmp),root,lambda:None)
            run.assert_not_called()
