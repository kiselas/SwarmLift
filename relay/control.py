"""Owner policy, approvals and budget accounting. Called inside the relay transaction."""
import json
import re
from flask import abort, g

PROVIDERS = ("claude-cli","openai","anthropic","ollama","llamacpp","kimi","opencode")
MODEL = r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}"
AUTH = ("api_key","subscription","local","unknown","cloud")
DEFAULT = dict(accept="auto",inbox="deny",delegate=True,children=4,depth=4,
               providers=["claude-cli","ollama","llamacpp"],model="",
               calls=24,seconds=0,tokens=0,cost=0,team_calls=32,team_seconds=0,team_tokens=0,team_cost=0,
               input_cap=16000,output_cap=4096,input_price=0,output_price=0)
LIMITS = dict(children=(1,4),depth=(1,12),calls=(1,10000),team_calls=(1,200),
              seconds=(0,86400),team_seconds=(0,604800),tokens=(0,10**9),team_tokens=(0,10**9),
              cost=(0,10**11),team_cost=(0,10**11),input_cap=(1,1000000),output_cap=(1,100000),
              input_price=(0,10**10),output_price=(0,10**10))
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS agent_policy(
        agent INTEGER PRIMARY KEY, revision INTEGER NOT NULL, policy TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS authorizations(
        span INTEGER PRIMARY KEY, revision INTEGER NOT NULL, approved INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS budget_claims(
        span INTEGER PRIMARY KEY, agent INTEGER NOT NULL, run INTEGER NOT NULL, job INTEGER NOT NULL,
        started INTEGER NOT NULL, seconds INTEGER NOT NULL, tokens INTEGER NOT NULL,
        cost INTEGER NOT NULL, reservation TEXT NOT NULL, settled INTEGER, uncertain INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS claims_daily ON budget_claims(agent,started)",
    "CREATE INDEX IF NOT EXISTS claims_run ON budget_claims(run)",
    "CREATE INDEX IF NOT EXISTS claims_job ON budget_claims(job,settled)",
    """CREATE TABLE IF NOT EXISTS inbound_missions(
        run INTEGER PRIMARY KEY, sender INTEGER NOT NULL)""",
)


def provider(raw):
    if (not isinstance(raw,dict) or set(raw)!={"kind","model","auth","ready","limits"}
            or raw["kind"] not in PROVIDERS or raw["auth"] not in AUTH
            or not isinstance(raw["model"],str) or not re.fullmatch(MODEL,raw["model"])
            or re.match(r"(?i)(?:sk-|sl_|ghp_|github_pat_)",raw["model"]) or "://" in raw["model"] or ".." in raw["model"]
            or type(raw["ready"]) is not bool or type(raw["limits"]) is not bool):
        abort(400)
    if ((raw["kind"] in ("ollama","llamacpp"))!=(raw["auth"]=="local")
            or (raw["kind"] in ("claude-cli","kimi","opencode") and raw["limits"])
            or (raw["ready"] and raw["kind"] in ("openai","anthropic","kimi","opencode") and raw["auth"]!="api_key")):
        abort(400)
    return raw


def allowed(policy,info):
    return (info["kind"] in policy["providers"] and
            (not policy["model"] or info["model"]==policy["model"]))


def validate(policy):
    if not isinstance(policy,dict) or set(policy)!=set(DEFAULT):
        abort(400)
    for k,(lo,hi) in LIMITS.items():
        if type(policy[k]) is not int or not lo<=policy[k]<=hi:
            abort(400)
    ps = policy["providers"]
    if (not isinstance(ps,list) or not ps or any(p not in PROVIDERS for p in ps)
            or len(ps)!=len(set(ps)) or type(policy["delegate"]) is not bool
            or any(policy[k] not in ("deny","approval","auto") for k in ("accept","inbox"))
            or not isinstance(policy["model"],str) or (policy["model"] and not re.fullmatch(MODEL,policy["model"]))
            or re.match(r"(?i)(?:sk-|sl_|ghp_|github_pat_)",policy["model"]) or ".." in policy["model"] or "://" in policy["model"]):
        abort(400)


def price(inp,out,limits):
    return (inp*limits["input_price"]+out*limits["output_price"]+999999)//1000000


class Control:
    def __init__(self, app, api, agency):
        self.a = agency
        app.get(api+"/agency/<int:sid>/policy")(self.view_policy)
        app.post(api+"/agency/<int:sid>/policy")(self.set_policy)
        app.get(api+"/approvals")(self.pending)
        app.post(api+"/approvals/<int:span>")(self.approve)

    def ensure(self):
        for sql in SCHEMA:
            self.a.q(sql)

    def config(self, sid):
        row = self.a.one("SELECT * FROM agent_policy WHERE agent=?",sid) if self.a.exists("agent_policy") else None
        return dict(revision=row["revision"],policy=json.loads(row["policy"])) if row else dict(revision=0,policy=dict(DEFAULT))

    def view_policy(self, sid):
        self.a.admin()
        if not self.a.managed(self.a.number(sid)):
            abort(404)
        return dict(**self.config(sid),spent=self.spent(agent=sid))

    def set_policy(self,sid):
        current = self.view_policy(sid)
        data = g.data
        if set(data)!={"revision","policy"} or type(data["revision"]) is not int:
            abort(400)
        if current["revision"]!=data["revision"]:
            abort(409)
        validate(data["policy"])
        self.ensure()
        self.a.q("INSERT OR REPLACE INTO agent_policy VALUES(?,?,?)",
                 sid,data["revision"]+1,json.dumps(data["policy"]))
        return self.view_policy(sid)

    def spent(self,agent=None,run=None):
        if not self.a.exists("budget_claims"):
            return dict(calls=0,seconds=0,tokens=0,cost=0,uncertain=0,open=0)
        where,args = ("agent=? AND started>=?",(agent,self.a.now()//86400*86400)) if agent else ("run=?",(run,))
        return dict(self.a.one("""SELECT count(*) calls,coalesce(sum(seconds),0) seconds,
            coalesce(sum(tokens),0) tokens,coalesce(sum(cost),0) cost,coalesce(sum(uncertain),0) uncertain,
            coalesce(sum(settled IS NULL),0) AS open FROM budget_claims WHERE """+where,*args))

    def permitted(self,span,rev):
        return self.a.exists("authorizations") and self.a.one(
            "SELECT 1 FROM authorizations WHERE span=? AND revision=?",span,rev)

    def pending(self):
        self.a.admin()
        items = []
        if self.a.exists("spans"):
            rows = self.a.many("""SELECT s.id,s.run,s.agent,s.stage,s.job,s.attempt,m.subject,t.mail
                FROM spans s JOIN turns t ON t.agent=s.agent AND t.run=s.run
                JOIN missions m ON m.id=s.run WHERE s.status='queued' ORDER BY s.id""")
            for row in rows:
                config = self.config(row["agent"])
                if config["policy"]["accept"]=="approval" and not self.permitted(row["id"],config["revision"]):
                    row.update(revision=config["revision"],task=self.a.one(
                        "SELECT body FROM messages WHERE id=?",row["mail"])[0])
                    items.append(row)
        return dict(items=items)

    def approve(self, span):
        self.a.admin()
        self.a.number(span)
        if set(g.data)!={"allow","revision"} or type(g.data["allow"]) is not bool or type(g.data["revision"]) is not int:
            abort(400)
        item = next((r for r in self.pending()["items"] if r["id"]==span),None)
        if not item or item["revision"]!=g.data["revision"]:
            abort(409)
        self.ensure()
        if g.data["allow"]:
            self.a.q("INSERT OR REPLACE INTO authorizations VALUES(?,?,?)",span,item["revision"],self.a.now())
        else:
            self.a.stop(item["run"],"cancelled","denied")
        return dict(ok=True)

    def inbound(self, run):
        return self.a.exists("inbound_missions") and bool(self.a.one("SELECT 1 FROM inbound_missions WHERE run=?",run))

    def reports(self, run, sid, rows):
        policy = self.a.policy_for(sid)
        if not policy["delegate"]:
            return []
        depth, parent = 0, sid
        while parent:
            depth += 1
            if depth>self.a.policy_for(parent)["depth"]:
                return []
            parent = self.a.one("SELECT parent FROM turns WHERE run=? AND agent=?",run,parent)[0]
        return [r for r in rows.values() if r["parent"]==sid and self.a.policy_for(r["id"])["accept"]!="deny"]

    def reason(self,step,telemetry):
        return self.quote(step,telemetry)[0]

    def quote(self,step,t):
        sid,run = step["agent"],step["run"]
        cfg = self.config(sid)
        policy = cfg["policy"]
        lead = self.a.one("SELECT lead FROM missions WHERE id=? AND finished IS NULL",run)
        if not lead or policy["accept"]=="deny":
            return "denied",None
        info = provider(t["provider"]) if "provider" in t else dict(kind="claude-cli",model="default",auth="unknown",ready=True,limits=False)
        root = self.a.policy_for(lead[0])
        if self.inbound(run) and root["inbox"]=="deny":
            return "denied",None
        if step["stage"]=="plan" and not policy["delegate"]:
            return "denied",None
        parent = self.a.one("SELECT parent FROM turns WHERE run=? AND agent=?",run,sid)[0]
        depth = 0
        while parent:
            depth += 1
            p = self.a.policy_for(parent)
            if info["kind"] not in p["providers"]:
                return "provider",None
            if depth>p["depth"] or not p["delegate"] or p["accept"]=="deny":
                return "denied",None
            parent = self.a.one("SELECT parent FROM turns WHERE run=? AND agent=?",run,parent)[0]
        span = self.a.one("SELECT id FROM spans WHERE job=? AND status IN ('queued','running')",step["job"])
        if not span or (policy["accept"]=="approval" and not self.permitted(span[0],cfg["revision"])):
            return "approval",None
        if not info["ready"] or not allowed(policy,info):
            return "provider",None
        used,shared = self.spent(agent=sid),self.spent(run=run)
        remaining = {}
        for k in ("calls","tokens","cost","seconds"):
            left = [cap-consumed for cap,consumed in ((policy[k],used[k]),(root["team_"+k],shared[k])) if cap]
            if left and min(left)<=0:
                return "budget",None
            remaining[k] = min(left) if left else 0
        metered = remaining["tokens"] or remaining["cost"]
        if (metered and (not info["limits"] or info["kind"]=="claude-cli")) or (remaining["seconds"] and "provider" not in t):
            return "unmetered",None
        limits = dict(max_input_tokens=0,max_output_tokens=0,max_seconds=min(1800,remaining["seconds"]),
                      max_cost_microusd=0,input_price=0,output_price=0)
        if (info["kind"] in ("openai","anthropic","kimi","opencode") and policy["model"] and len(policy["providers"])==1
                and policy["input_price"] and policy["output_price"]):
            limits.update(input_price=policy["input_price"],output_price=policy["output_price"])
        if remaining["cost"] and (not policy["model"] or len(policy["providers"])!=1):
            # Zero-cost local execution also requires an explicit owner selection.
            return "unpriced",None
        if metered:
            inp,out = policy["input_cap"],policy["output_cap"]
            if remaining["tokens"] and inp+out>remaining["tokens"]:
                out = min(out,remaining["tokens"]//3)
                inp = min(inp,remaining["tokens"]-out)
            if remaining["cost"] and info["kind"] not in ("ollama","llamacpp"):
                if not limits["input_price"] or not limits["output_price"]:
                    return "unpriced",None
                amount = price(inp,out,limits)
                if amount>remaining["cost"]:
                    inp = inp*remaining["cost"]//amount
                    out = out*remaining["cost"]//amount
                limits["max_cost_microusd"] = price(inp,out,limits)
            if min(inp,out)<=0:
                return "budget",None
            limits.update(max_input_tokens=inp,max_output_tokens=out)
        return None,dict(span=span[0],limits=limits,provider=info["kind"],model=info["model"])

    def reserve(self,step,t,payload):
        self.ensure()
        why,claim = self.quote(step,t)
        if why:
            abort(409)
        limits = claim["limits"]
        payload.update(limits=limits,provider=dict(kind=claim["provider"],model=claim["model"]))
        self.a.q("""INSERT INTO budget_claims(span,agent,run,job,started,seconds,tokens,cost,reservation)
                VALUES(?,?,?,?,?,?,?,?,?)""",claim["span"],step["agent"],step["run"],step["job"],self.a.now(),
                limits["max_seconds"],limits["max_input_tokens"]+limits["max_output_tokens"],
                limits["max_cost_microusd"],json.dumps(claim))

    def settle(self,job,stats=None):
        if not self.a.exists("budget_claims"):
            return
        row = self.a.one("SELECT * FROM budget_claims WHERE job=? AND settled IS NULL",job)
        if not row:
            return
        claim = json.loads(row["reservation"])
        limits = claim["limits"]
        data = stats or {}
        measured = "input_tokens" in data and "output_tokens" in data
        inp = sum(data.get(k,0) for k in ("input_tokens","cache_read_input_tokens","cache_creation_input_tokens"))
        out = data.get("output_tokens",0)
        tokens = inp+out if measured else max(row["tokens"],inp+out)
        local = claim["provider"] in ("ollama","llamacpp")
        cost = max(price(inp,out,limits),data.get("cost_microusd",0))
        if not measured:
            cost = max(cost,row["cost"])
        unknown = not measured or (not local and not limits["input_price"] and "cost_microusd" not in data)
        stamp = self.a.now()
        self.a.q("""UPDATE budget_claims SET seconds=?,tokens=?,cost=?,settled=?,uncertain=? WHERE span=?""",
                 max(1,stamp-row["started"]),tokens,cost,stamp,int(unknown),row["span"])
        if stats is not None and (stats or claim["model"]!="default"):
            stats.update(provider=claim["provider"],model=claim["model"])

    def revoked(self,step):
        sid,run = step["agent"],step["run"]
        row = self.a.one("SELECT id FROM spans WHERE job=? AND status='running'",step["job"])
        cfg = self.config(sid)
        if cfg["policy"]["accept"]=="approval" and (not row or not self.permitted(row[0],cfg["revision"])):
            return True
        claim = self.a.one("SELECT reservation FROM budget_claims WHERE span=?",row[0]) if row and self.a.exists("budget_claims") else None
        reserved = json.loads(claim[0]) if claim else dict(provider="claude-cli",model="default")
        if not allowed(cfg["policy"],dict(kind=reserved["provider"],model=reserved["model"])):
            return True
        depth = 0
        while sid:
            policy = self.a.policy_for(sid)
            if reserved["provider"] not in policy["providers"]:
                return True
            if policy["accept"]=="deny" or depth>policy["depth"] or (
                    (depth or step["stage"]=="plan") and not policy["delegate"]):
                return True
            sid = self.a.one("SELECT parent FROM turns WHERE run=? AND agent=?",run,sid)[0]
            depth += 1
        lead = self.a.one("SELECT lead FROM missions WHERE id=? AND finished IS NULL",run)
        return not lead or (self.inbound(run) and self.a.policy_for(lead[0])["inbox"]=="deny")
