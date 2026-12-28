"""Provider integration is offline. No credentials, models or running services required."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent
import monitor
import providers
import worker


class ProviderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for setting in (patch.object(agent, "STORE", Path(tmp.name)),
                        patch.object(agent, "load", return_value="token"),
                        patch.dict(os.environ, {"OPENAI_API_KEY":"key-openai",
                                               "ANTHROPIC_API_KEY":"key-anthropic",
                                               "CLAUDE_CODE_OAUTH_TOKEN":"token-claude"})):
            setting.start()
            self.addCleanup(setting.stop)
        self.identity = hashlib.sha256(b"token").hexdigest()
        self.cfg = dict(repo="", disk="", reviewer=None, coordinator=2)

    def test_profile_is_local_and_preserved_for_same_agent(self):
        with patch("providers._request") as remote, patch("worker.authenticated") as cli:
            worker.configure("claude", None, None, None, 2)
            self.assertEqual(providers.selection(worker.config_for("claude",self.identity)),providers.DEFAULT)
            with patch("sys.argv",["worker.py","-p","claude","provider","--kind","openai","--model","test"]):
                worker.main()
            worker.configure("claude", None, None, None, 2)
            cfg = worker.config_for("claude",self.identity)
            self.assertEqual(cfg["provider"],dict(kind="openai",model="test"))
            report = worker.capabilities(cfg,{})
            self.assertTrue(report["claude_ready"])
            self.assertIn("collaborate",report["offers"])
            self.assertEqual(report["provider"],dict(kind="openai",model="test",auth="api_key",ready=True,limits=True))
            self.assertNotIn("key-openai",json.dumps([cfg,report]))
            remote.assert_not_called()
            cli.assert_not_called()
            with patch("agent.load", return_value="different"):
                with self.assertRaises(ValueError):
                    worker.set_provider("claude","anthropic","other")
        worker.configure("codex",None,None,None)
        with self.assertRaises(ValueError):
            worker.set_provider("codex","anthropic","other")

    def test_no_model_or_destination_injection(self):
        for args in [("openai","test",8080),("ollama","test",0),("ollama","m:cloud"),
                     ("llamacpp","test","example.com"),("anthropic","sk-ant-fake"),
                     ("claude-cli","--flag"),("unknown","model"),("ollama","https://example.com")]:
            with self.assertRaises(ValueError):
                providers.profile(*args)
        with self.assertRaises(ValueError):
            providers.selection(dict(provider=dict(kind="openai",model="test",url="bad")))
        with patch.dict(os.environ, {"OPENAI_API_KEY":""}):
            report = worker.capabilities(dict(self.cfg,provider=dict(kind="openai",model="test")),{})
            self.assertFalse(report["claude_ready"])
            self.assertNotIn("collaborate",report["offers"])

    def test_cli_classification_and_cache_exclude_account_data(self):
        data = dict(loggedIn=True,authMethod="claude.ai",email="private@example.invalid",orgId="private")
        with patch("monitor.locate",return_value="claude"),patch("monitor.output",return_value=json.dumps(data)) as get:
            report = worker.capabilities(self.cfg,{})
            self.assertEqual(report["provider"]["auth"],"subscription")
            self.assertFalse(report["provider"]["limits"])
            self.assertTrue(worker.authenticated())
            get.assert_called_once()
            self.assertNotIn("private",(agent.STORE/"claude-ready.json").read_text()+json.dumps(report))
        self.assertEqual(providers.cli_auth({"apiProvider":"bedrock"}),"cloud")
        self.assertEqual(providers.cli_auth({"authMethod":"api_key"}),"api_key")
        self.assertEqual(providers.cli_auth({}),"unknown")

    def test_builds_do_not_inherit_model_credentials(self):
        with patch("worker.subprocess.Popen") as run:
            proc = run.return_value
            proc.poll.return_value = proc.returncode = 0
            worker.run_command(["npm","ci"],agent.STORE,Mock())
            env = run.call_args.kwargs["env"]
            for key in ("OPENAI_API_KEY","ANTHROPIC_API_KEY","CLAUDE_CODE_OAUTH_TOKEN"):
                self.assertNotIn(key,env)

    def test_probe_does_not_inherit_model_credentials(self):
        with patch("monitor.subprocess.check_output",return_value="v1") as probe:
            monitor.output("git","--version")
            env = probe.call_args.kwargs["env"]
            self.assertNotIn("OPENAI_API_KEY",env)
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN",env)

    def test_lease_cannot_override_local_provider(self):
        cfg = providers.profile("ollama","model")
        providers.limits_for(dict(provider=dict(kind="ollama",model="model")),cfg)
        for pin in (None, {}, dict(kind="openai",model="model"),dict(kind="ollama",model="other")):
            job = dict(sender=2,provider=pin)
            with self.assertRaises(providers.ProviderUnavailable),patch("providers._request") as remote:
                worker.collaborate(job,dict(self.cfg,provider=cfg),None,Mock())
            remote.assert_not_called()

    def test_cli_declines_hard_limits_before_launch_and_reports_provider(self):
        job = dict(kind="collaborate",machine="test",lease="lease",id=3,policy={},limits={"max_cost_microusd":1})
        with patch("agent.machine_id",return_value="test"),patch("agent.api",side_effect=[job,{}]) as api, \
                patch("worker.authenticated") as auth,patch("worker.run_command") as launch:
            worker.poll("claude","token",self.cfg)
            auth.assert_not_called()
            launch.assert_not_called()
            update = api.call_args.args[2]
            self.assertEqual(update["result"],dict(summary="BudgetExceeded"))
            self.assertEqual(update["usage"],dict(provider="claude-cli",model="default"))

    def test_cli_timeout_and_profile_model(self):
        job = dict(kind="review",source="",parent=dict(kind="build",status="done"),limits={"max_seconds":3})
        cfg = dict(self.cfg,reviewer="claude",provider=providers.profile("claude-cli","opus"))
        with patch("worker.run_command",return_value="ok") as run,patch("monitor.locate",return_value="claude"):
            worker.execute(job,cfg,None,Mock())
            self.assertEqual(run.call_args.args[0][-2:],["--model","opus"])
        job.update(machine="test",lease="lease",id=3,policy={})
        with patch("agent.machine_id",return_value="test"),patch("agent.api",side_effect=[job,{}]) as api, \
                patch("worker.time.monotonic",side_effect=[0,5]):
            worker.poll("claude","token",cfg)
            self.assertEqual(api.call_args.args[2]["result"],dict(summary="ProviderTimeout"))

    def test_http_loopback_no_redirects_no_keys(self):
        cfg = providers.profile("ollama","model")
        with patch("providers.http.client.HTTPConnection") as ctor:
            conn = ctor.return_value
            conn.getresponse.return_value.__enter__.return_value.status = 302
            self.assertFalse(providers.local_ready(cfg))
            ctor.assert_called_once_with("127.0.0.1",11434,timeout=2)
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args[:2],("GET","/api/tags"))
            self.assertNotIn("Authorization",conn.request.call_args.args[3])
            self.assertNotIn("x-api-key",conn.request.call_args.args[3])

    def test_cloud_destinations_and_errors(self):
        for kind, host, header in [("openai","api.openai.com","Authorization"),
                                   ("anthropic","api.anthropic.com","x-api-key")]:
            with patch("providers.http.client.HTTPSConnection") as ctor:
                conn = ctor.return_value
                conn.request.side_effect = ValueError("private error from provider")
                with self.assertRaises(providers.ProviderError) as failure:
                    providers._request(providers.profile(kind,"test"),"/test",{},2)
                self.assertNotIn("private",str(failure.exception))
                ctor.assert_called_once_with(host,timeout=2)
                self.assertIn(header,conn.request.call_args.args[3])

    def test_cloud_budgets_and_actual_usage(self):
        for kind in ("openai","anthropic"):
            cfg = providers.profile(kind,"sample")
            criteria = dict(max_input_tokens=20,max_output_tokens=90,max_cost_microusd=100,
                            input_price=1000000,output_price=2000000)
            limits = providers.limits_for(dict(limits=criteria),cfg)
            data = dict(usage=dict(input_tokens=20,output_tokens=25))
            if kind=="openai":
                data.update(status="completed",output=[dict(type="message",content=[dict(type="output_text",text="ok")])])
                count, send, key = "/v1/responses/input_tokens","/v1/responses","max_output_tokens"
            else:
                data.update(stop_reason="end_turn",content=[dict(type="text",text="ok")])
                count, send, key = "/v1/messages/count_tokens","/v1/messages","max_tokens"
            usage = {}
            with patch("providers._request",side_effect=[dict(input_tokens=20),data]) as call:
                self.assertEqual(providers.generate(cfg,"hello",limits,usage,Mock()),"ok")
                self.assertEqual([x.args[1] for x in call.call_args_list],[count,send])
                payload = call.call_args.args[2]
                self.assertEqual(payload[key],40)
                self.assertNotIn("tools",payload)
                if kind=="openai":
                    self.assertFalse(payload["store"])
                self.assertEqual(usage,dict(provider=kind,model="sample",input_tokens=20,
                                            output_tokens=25,cost_microusd=70))
            with patch("providers._request",return_value=dict(input_tokens=21)) as call:
                with self.assertRaises(providers.BudgetExceeded):
                    providers.generate(cfg,"hello",limits,{},Mock())
                call.assert_called_once()
            with self.assertRaises(providers.BudgetExceeded):
                providers.limits_for(dict(limits={"max_cost_microusd":1}),cfg)

    def test_kimi_and_opencode_text_only(self):
        for kind,key,host,path in (("kimi","MOONSHOT_API_KEY","api.moonshot.ai","/v1/chat/completions"),
                ("opencode","OPENCODE_API_KEY","opencode.ai","/inference/openai/v1/chat/completions")):
            cfg=providers.profile(kind,"kimi-k2.5")
            with patch.dict(os.environ,{key:"local-only"}):
                self.assertTrue(providers.status(cfg)["ready"])
                self.assertNotIn(key,providers.environment(True))
                self.assertEqual(providers.CLOUD[kind][0],host)
                self.assertFalse(providers.status(cfg)["limits"])
                with self.assertRaises(providers.BudgetExceeded):
                    providers.limits_for(dict(limits={"max_input_tokens":1}),cfg)
                response=dict(choices=[dict(finish_reason="stop",message=dict(content="ok"))],
                              usage=dict(prompt_tokens=42,completion_tokens=17))
                usage={}
                with patch("providers._request",return_value=response) as send:
                    self.assertEqual(providers.generate(cfg,"hello",providers.limits_for({},cfg),usage,Mock()),"ok")
                self.assertEqual(send.call_args.args[1],path)
                self.assertNotIn("tools",send.call_args.args[2])
                self.assertEqual(usage["input_tokens"],42)

    def test_local_models(self):
        for kind in providers.LOCAL:
            cfg = providers.profile(kind,"model")
            limits = providers.limits_for(dict(limits=dict(max_output_tokens=42)),cfg)
            if kind=="ollama":
                catalog = dict(models=[dict(name="model:latest")])
                response = dict(done=True,message=dict(content="ok"),prompt_eval_count=11,eval_count=17)
            else:
                catalog = dict(data=[dict(id="model")])
                response = dict(choices=[dict(finish_reason="stop",message=dict(content="ok"))],
                                usage=dict(prompt_tokens=11,completion_tokens=17))
            usage = {}
            with patch("providers._request",side_effect=[catalog,response]) as call:
                self.assertTrue(providers.status(cfg)["ready"])
                self.assertEqual(providers.generate(cfg,"hello",limits,usage,Mock()),"ok")
                self.assertEqual(usage,dict(provider=kind,model="model",input_tokens=11,output_tokens=17,cost_microusd=0))
                payload = call.call_args.args[2]
                self.assertFalse(payload["stream"])
                cap = payload["options"]["num_predict"] if kind=="ollama" else payload["max_tokens"]
                self.assertEqual(cap,42)
        with patch("providers._request",return_value=dict(models=[dict(name="model",remote_host="remote")])):
            self.assertFalse(providers.local_ready(providers.profile("ollama","model")))
