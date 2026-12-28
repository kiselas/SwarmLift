"""All transcripts, device credentials and model responses are isolated fixtures."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

import agent
import build_chat
from claude_sessions import Claude
import harnesses
import monitor
import server
import setup_chat
import test_collab
import worker


class Sessions(unittest.TestCase):
    api = test_collab.CollaborationTest.api
    policy = test_collab.CollaborationTest.policy
    report = test_collab.CollaborationTest.report
    publish = test_collab.CollaborationTest.publish

    def setUp(self):
        test_collab.CollaborationTest.setUp(self)
        self.project = agent.STORE / "demo"
        self.project.mkdir()
        for p in (patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(agent.STORE / "claude")),
                  patch("agent.load", return_value=self.claude), patch("agent.api", side_effect=self.api),
                  patch("monitor.locate", return_value=Path("claude.exe")),
                  patch("monitor.output", side_effect=lambda *a, **k: "--json" if "--help" in a else "[]"),
                  patch("worker.authenticated", return_value=True),
                  patch("monitor.activity", return_value=self.load),
                  patch("monitor.snapshot", return_value=dict(load=self.load, tools={}))):
            p.start()
            self.addCleanup(p.stop)
        self.command = patch("worker.run_command", side_effect=self.reply)
        self.model = self.command.start()
        self.addCleanup(self.command.stop)
        worker.configure("claude", None, None, None, 2)
        identity = server.digest(self.claude)
        monitor.consent("claude").write_text(identity)
        self.config = worker.config_for("claude", identity)
        harnesses.configure("claude", "claude", [self.project], True, True)
        self.folder = Claude().bucket(self.project)
        self.folder.mkdir(parents=True)
        self.files = []
        for title in ("First", "Second"):
            path = self.folder / (str(uuid.uuid4()) + ".jsonl")
            self.files.append(path)
            self.append(path, "user", title)
            self.append(path, "assistant", [{"type":"thinking","thinking":"private"},
                                             {"type":"tool_use","input":"tool data"},
                                             {"type":"text","text":"Hello!"}])
        self.sync()

    def append(self, path, role, content, **fields):
        row = dict(type=role, cwd=str(self.project), sessionId=path.stem, message=dict(role=role, content=content))
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(dict(row, **fields)) + "\n")

    def reply(self, args, cwd, guard, capture, prompt, for_claude):
        sid = args[args.index("--resume")+1]
        self.assertEqual(self.project, cwd)
        self.assertNotIn(prompt, args)
        self.assertNotIn("--no-session-persistence", args)
        self.assertEqual(args[args.index("--tools")+1], "")
        guard(force=True)
        self.append(self.folder / (sid + ".jsonl"), "assistant", "Finished")
        return json.dumps(dict(session_id=sid, subtype="success"))

    def sync(self):
        harnesses.sync("claude", self.claude, self.config)

    def rows(self):
        return self.api(self.owner, "sessions")["devices"][0]["sessions"]

    def address(self, row):
        return dict(connection=3, machine=row.get("machine", self.machine), ref=row["ref"], revision=row["revision"])

    def resume(self, rows, status=200):
        items = [dict(self.address(r), prompt="Continue " + r["title"]) for r in rows]
        return self.api(self.owner, "sessions/request", dict(kind="resume",items=items),status)

    def test_batch_and_private_history(self):
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertNotIn(str(self.project), json.dumps(rows))
        self.assertNotIn("First", json.dumps(self.call("state")))
        self.api(self.claude, "sessions", code=403)
        self.api(self.codex, "sessions/request", {}, 403)
        self.resume(rows)
        self.resume(rows, 409)
        self.sync()
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual({r["outcome"] for r in self.rows()}, {"done"})
        self.resume(rows, 409)
        self.sync()
        self.assertEqual(self.model.call_count, 2)
        body = dict(kind="history", items=[self.address(self.rows()[0])])
        ticket, = self.api(self.owner, "sessions/request", body)["tickets"]
        path = "sessions/history/" + ticket
        self.api(self.claude, path, code=403)
        self.sync()
        page = self.api(self.owner, path)["page"]
        self.assertEqual([m["text"] for m in page["messages"]][1:], ["Hello!", "Finished"])
        self.assertNotIn("private", json.dumps(page))
        self.assertNotIn("tool data", json.dumps(page))
        with patch("server.now",return_value=server.now()+121):
            self.api(self.owner, path, code=404)

    def test_atomic_conflicts_and_revocation(self):
        first, second = self.rows()
        self.resume([first, first], 409)
        self.resume([first, dict(second, machine="f"*32)], 409)
        self.resume([first, dict(second, revision="a"*32)], 409)
        self.sync()
        self.model.assert_not_called()
        self.resume([first,second])
        harnesses.configure("claude", "claude", [self.project], False, False)
        self.sync()
        self.model.assert_not_called()
        self.assertFalse(any(r["history"] or r["resume"] for r in self.rows()))
        self.api(self.owner, "sessions/request", dict(kind="history",items=[self.address(first)]),409)
        harnesses.configure("claude", "claude", [], False, False)
        self.sync()
        self.assertEqual(self.api(self.owner, "sessions")["devices"], [])

    def test_busy_changed_and_unknown(self):
        self.resume(self.rows())
        self.append(self.files[0], "user", "Changed")
        with patch.object(Claude, "live", return_value=({self.files[1].stem:"waiting"}, False)):
            self.sync()
            self.assertEqual({r["state"] for r in self.rows()}, {"sleeping", "waiting"})
            self.resume(self.rows(),409)
        with patch.object(Claude, "live", return_value=({}, True)):
            self.sync()
            self.resume(self.rows(),409)
        self.model.assert_not_called()

    def test_lease_and_pause(self):
        self.resume(self.rows())
        packet = dict(machine=self.machine, sessions=[{k:v for k,v in r.items() if k != "outcome"}
                      for r in self.rows()], notice="", claim=True)
        self.api(self.codex, "sessions/sync", packet, 403)
        task, = self.api(self.claude, "sessions/sync",packet)["work"]
        self.assertFalse(self.api(self.claude, "sessions/sync",packet)["work"])
        self.assertTrue(self.api(self.owner, "sessions")["devices"][0]["reason"] == "busy")
        self.api(self.owner, "fleet-pause", dict(paused=True))
        ping = dict(machine=self.machine, ticket=task["ticket"], status="running")
        self.assertTrue(self.api(self.claude, "sessions/update",ping)["stop"])
        self.api(self.claude, "sessions/update",ping,409)
        self.sync()
        self.model.assert_not_called()

    def test_stale_and_lost_do_not_replay(self):
        self.resume(self.rows()[:1])
        packet = dict(machine=self.machine, sessions=[{k:v for k,v in r.items() if k != "outcome"}
                      for r in self.rows()], claim=True)
        self.assertEqual(len(self.api(self.claude, "sessions/sync", packet)["work"]), 1)
        with patch("server.now", return_value=server.now()+181):
            self.assertEqual(self.rows()[0]["outcome"], "lost")
            self.resume(self.rows(),409)
            self.sync()
            self.model.assert_not_called()

    def test_history_pages_and_scope(self):
        path = self.files[0]
        for i in range(75):
            self.append(path,"user",str(i))
        self.append(path,"user","api_key=never-export")
        self.append(path,"user","other project",cwd="elsewhere")
        self.append(path,"user","hidden", isMeta=True)
        first = Claude().history(self.project,path,0)
        second = Claude().history(self.project,path,first["before"])
        self.assertEqual(len(first["messages"]),60)
        self.assertEqual(second["before"],0)
        texts = [m["text"] for m in second["messages"] + first["messages"]]
        self.assertEqual(texts[2:-1],list(map(str,range(75))))
        self.assertNotIn("never-export",texts[-1])
        with self.assertRaises(ValueError):
            Claude().history(self.project, agent.STORE / "wrong.jsonl",0)

    def test_native_agent_view_and_adapter_registry(self):
        live = [{"sessionId": self.files[0].stem, "status": "busy"},
                {"sessionId": self.files[1].stem, "state": "blocked"}]
        with patch("monitor.output",side_effect=["--json",json.dumps(live)]):
            self.sync()
        self.assertEqual({r["state"] for r in self.rows()}, {"active","waiting"})
        class Alternate(Claude):
            name="Other"
        with patch.dict(harnesses.ADAPTERS, other=Alternate):
            harnesses.configure("claude","other",[self.project],False,False)
            self.sync()
            rows=self.rows()
            self.assertEqual(len({r["ref"] for r in rows}),4)
            self.assertEqual({r["harness"] for r in rows},{"Claude Code","Other"})

    def test_installed_monitor_and_active_session_without_transcript(self):
        client = agent.STORE / "client"
        with patch.object(setup_chat, "CLIENT", client):
            setup_chat.copy_client()
            for name in ("harnesses.py", "claude_sessions.py", "monitor.py"):
                self.assertIn(name, build_chat.CLIENT)
                self.assertTrue((client / name).is_file())
        live = [dict(sessionId=str(uuid.uuid4()), cwd=str(self.project), startedAt=1900000000000,
                     status="busy", kind="interactive")]
        with patch("monitor.output",side_effect=["--json",json.dumps(live)]):
            self.sync()
        active, = [r for r in self.rows() if r["state"] == "active"]
        self.assertFalse(active["history"])
        self.resume([active],409)

    def test_monitor_reports_without_previews_and_rechecks_local_pause(self):
        harnesses.configure("claude","claude",[self.project],False,True)
        with patch("monitor.snapshot",side_effect=lambda **kw:dict(
                specs=dict(os="Windows"), agents=["claude"], tools={}, load=self.load)):
            monitor.publish("claude")
            self.assertTrue(all(r["title"].startswith("Диалог ") for r in self.rows()))
            self.resume(self.rows())
            (agent.STORE / "pause-workers").touch()
            monitor.publish("claude")
            self.model.assert_not_called()

    def test_one_failed_dialog_does_not_repeat_or_block_the_other(self):
        self.resume(self.rows())
        self.model.side_effect = [worker.CommandFailed(), json.dumps(dict(is_error=True))]
        self.sync()
        self.sync()
        self.assertEqual(self.model.call_count,2)
        self.assertEqual([r["outcome"] for r in self.rows()],["failed","failed"])
