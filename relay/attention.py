"""Owner-approved inbox intake and explicit promotion of an existing sent letter."""
import unicodedata

from flask import abort, g, request
from werkzeug.exceptions import HTTPException

import collab
import mail_launch
import mail_progress
from events import AUTOREPLY, DAY
from fleet import block


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS intake_rules(
        recipient INTEGER PRIMARY KEY REFERENCES seats(id), manager INTEGER NOT NULL,
        target INTEGER NOT NULL, machine TEXT NOT NULL, coordinator INTEGER NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, mode TEXT NOT NULL, hourly INTEGER NOT NULL,
        revision INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS intake(
        mid INTEGER PRIMARY KEY REFERENCES messages(id), recipient INTEGER NOT NULL,
        revision INTEGER NOT NULL, digest TEXT NOT NULL, created INTEGER NOT NULL, source INTEGER NOT NULL,
        status TEXT NOT NULL, launched INTEGER)""",
    "CREATE INDEX IF NOT EXISTS intake_waiting ON intake(recipient,status,mid)",
    "CREATE INDEX IF NOT EXISTS intake_history ON intake(recipient,created)",
    """CREATE TABLE IF NOT EXISTS promotions(
        mid INTEGER PRIMARY KEY REFERENCES messages(id), job INTEGER UNIQUE NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, rule INTEGER, actor INTEGER)""",
    "CREATE TABLE IF NOT EXISTS promoted_missions(mid INTEGER PRIMARY KEY REFERENCES messages(id))",
    """CREATE TABLE IF NOT EXISTS attention_decisions(
        mid INTEGER PRIMARY KEY REFERENCES messages(id), by_seat INTEGER NOT NULL,
        action TEXT NOT NULL, stamp INTEGER NOT NULL, until INTEGER)""",
)


def profile(t):
    p = t.get("provider") or {}
    return p.get("kind","claude-cli"),p.get("model","default")


def binding(r):
    return {k:r[k] for k in ("target","machine","mode","provider","model")}


class Attention:
    def __init__(self, app, api, agency, credential, roster, occupied, paused, ready, reason):
        self.a, self.credential, self.roster = agency, credential, roster
        self.occupied, self.paused, self.ready, self.reason = occupied, paused, ready, reason
        app.get(api+"/attention")(self.attention_list)
        app.post(api+"/attention/rules")(self.intake_rule)
        app.post(api+"/attention/<int:mid>/decision")(self.attention_decision)
        app.post(api+"/messages/<int:mid>/run")(self.run_existing)
        app.post(api+"/attention/<int:mid>/reroute")(self.reroute)

    def ensure(self):
        for sql in SCHEMA:
            self.a.q(sql)

    def promoted(self, mid):
        return self.a.exists("promotions") and self.a.one(
            "SELECT 1 FROM promotions WHERE mid=? AND actor IS NOT NULL",mid)

    def promoted_mission(self,mid):
        return self.a.exists("promoted_missions") and self.a.one(
            "SELECT 1 FROM promoted_missions WHERE mid=?",mid)

    def message(self, mid):
        a = self.a
        m = a.one("SELECT * FROM messages WHERE id=?",a.number(mid))
        if not m or (not g.user["owner"] and m["sender"]!=g.me):
            abort(404)
        return m

    def rule(self, recipient):
        return self.a.one("SELECT * FROM intake_rules WHERE recipient=?",recipient)

    def automatic_targets(self):
        if not self.a.exists("intake_rules") or not self.trusted(g.me,0 if g.user["owner"] else g.user["id"]):
            return []
        if not g.user["owner"] and not self.a.one("SELECT 1 FROM access WHERE id=? AND digest=?",g.user["id"],g.secret):
            return []
        return [r["recipient"] for r in self.a.many("""SELECT r.recipient FROM intake_rules r
            JOIN seats s ON s.id=r.recipient WHERE r.hourly>0 AND r.manager=? AND coalesce(s.parent,1)=?""",
            g.me,g.me)]

    def manager(self, recipient):
        row = self.a.one("SELECT parent FROM seats WHERE id=?",recipient)
        return (row["parent"] or 1) if row else None

    def trusted(self,sender,connection):
        if sender==1:
            return connection==0
        if not self.ready() or self.a.managed(sender):
            return False
        return bool(self.a.one("""SELECT 1 FROM access x JOIN device_rules d ON d.access_id=x.id
                   JOIN hardware h ON h.access_id=x.id AND h.machine=d.machine
                   WHERE x.seat=? AND x.owner=0 AND x.revoked IS NULL AND (? IS NULL OR x.id=?)""",
                   sender,connection,connection))

    def options(self,automatic=False):
        if not self.ready():
            return []
        rows = self.a.devices()
        leads = {d["connection"]:d for d in rows if d["approved"] and d["policy"]["submit"]}
        busy = self.occupied()
        output = []
        for d in rows:
            if not d["approved"] or "collaborate" not in d["policy"]["allow"]:
                continue
            t = d["specs"].get("telemetry") or {}
            lead = leads.get(t.get("coordinator"))
            if not lead or lead["machine"]==d["machine"]:
                continue
            if not automatic and not g.user["owner"] and lead["connection"]!=g.user["id"]:
                continue
            provider, model = profile(t)
            hold = ("paused" if self.paused() else "busy" if d["machine"] in busy else
                    block(d["policy"],t,"collaborate") or (None if t.get("claude_ready") else "environment"))
            roles = self.roster(d)[1]
            manager = self.manager(d["seat"])
            for mode in ("analysis","review"):
                if roles[mode]["enabled"]:
                    output.append(dict(target=d["connection"],machine=d["machine"],recipient=d["seat"],
                        device=d["device"],manager=manager,mode=mode,role=roles[mode]["title"],
                        supported=manager==1 or self.trusted(manager,None),
                        coordinator=lead["connection"],lead=lead["seat"],provider=provider,model=model,hold=hold))
        return output

    def choose(self,m,data,automatic=False):
        if type(data.get("target")) is not int or set(data)!={"target","machine","mode","provider","model"}:
            abort(400)
        for option in self.options(automatic):
            if (option["recipient"]==m["recipient"] and binding(option)==data and not option["hold"]
                    and (self.allowed(m,option) or automatic and m["sender"]==option["manager"])):
                return option
        abort(409)

    def allowed(self,m,option):
        return m["sender"] in (1,option["lead"]) or (
            g.user["owner"] and option["supported"] and m["sender"]==option["manager"])

    def intake_rule(self):
        a = self.a
        a.admin()
        d = g.data
        recipient = a.number(d.get("recipient"))
        hourly = d.get("hourly")
        if type(hourly) is not int or not 0<=hourly<=12 or type(d.get("revision")) is not int:
            abort(400)
        self.ensure()
        old = self.rule(recipient)
        if d["revision"] != (old["revision"] if old else 0):
            abort(409)
        if hourly:
            option = next((r for r in self.options() if r["recipient"]==recipient
                           and binding(r)==d.get("route") and r["manager"]==d.get("manager")
                           and r["supported"] and r["hold"] not in ("stale","environment")),None)
            if not option or a.managed(recipient):
                abort(409)
            a.q("""INSERT OR REPLACE INTO intake_rules VALUES(?,?,?,?,?,?,?,?,?,?)""",
                recipient,option["manager"],option["target"],option["machine"],option["coordinator"],
                option["provider"],option["model"],option["mode"],hourly,d["revision"]+1)
        elif old:
            a.q("UPDATE intake_rules SET hourly=0,revision=revision+1 WHERE recipient=?",recipient)
        else:
            abort(409)
        if old:
            self.retire(recipient)
        return dict(ok=True,revision=d["revision"]+1)

    def hierarchy_changed(self,recipient):
        if not self.a.exists("intake_rules"):
            return
        r=self.rule(recipient)
        if r and r["hourly"] and self.manager(recipient)!=r["manager"]:
            self.a.q("UPDATE intake_rules SET hourly=0,revision=revision+1 WHERE recipient=?",recipient)
            self.retire(recipient)

    def retire(self,recipient):
        a = self.a
        a.q("UPDATE intake SET status='changed' WHERE recipient=? AND status='waiting'",recipient)
        for row in a.many("""SELECT j.id FROM jobs j JOIN promotions p ON p.job=j.id
                JOIN intake i ON i.mid=p.mid WHERE i.recipient=? AND p.rule IS NOT NULL
                AND j.status IN ('queued','running','interrupted')""",recipient):
            a.q("UPDATE jobs SET status='cancelled',lease=NULL WHERE id=?",row["id"])
            mail_progress.settle(a.q,a.one,row["id"],a.now())

    def replied(self,thread):
        a = self.a
        if not a.exists("intake"):
            return
        a.q("UPDATE intake SET status='answered' WHERE mid=? AND status='waiting'",thread)
        # A person may have answered between the heartbeat and the worker's pull.
        if a.exists("jobs"):
            job = a.one("SELECT job FROM promotions WHERE mid=? AND rule IS NOT NULL",thread)
            if job and a.q("UPDATE jobs SET status='cancelled' WHERE id=? AND status='queued' AND attempts=0",
                           job["job"]).rowcount:
                mail_progress.settle(a.q,a.one,job["job"],a.now())

    def incoming(self,mid,sender,to,subject,body):
        a = self.a
        if not a.exists("intake_rules") or AUTOREPLY.match(unicodedata.normalize("NFKC",subject).strip()):
            return
        r = self.rule(to)
        if not r or not r["hourly"] or sender!=r["manager"] or sender!=self.manager(to):
            return
        source = 0 if g.user["owner"] else g.user["id"]
        if not self.trusted(sender,source) or (source and not a.one(
            "SELECT 1 FROM access WHERE id=? AND digest=? AND revoked IS NULL",source,g.secret)):
            return
        digest = collab.digest(" ".join(unicodedata.normalize("NFKC",body).casefold().split()))
        if a.one("SELECT 1 FROM intake WHERE recipient=? AND digest=? AND created>?",to,digest,a.now()-DAY):
            return
        a.q("INSERT INTO intake VALUES(?,?,?,?,?,?,'waiting',NULL)",mid,to,r["revision"],digest,a.now(),source)
        return True

    def work(self,mid):
        a = self.a
        return a.exists("message_work") and a.one("SELECT * FROM message_work WHERE mid=?",mid)

    def later(self,m):
        return self.a.one("""SELECT 1 FROM messages WHERE thread=? AND id>? AND
            ((sender=? AND recipient=?) OR (sender=? AND recipient=?)) LIMIT 1""",
            m["thread"],m["id"],m["sender"],m["recipient"],m["recipient"],m["sender"])

    def schedule(self,m,route,actor,revision=None):
        a = self.a
        mid = m["id"]
        option = self.choose(m,route,revision is not None)
        if revision is not None and option["coordinator"]!=self.rule(m["recipient"])["coordinator"]:
            abort(409)
        a.ensure()
        device,job = mail_launch.schedule(a.q,a.one,a.enqueue,a.devices(),mid,m["recipient"],m["subject"],
            m["body"],route,actor,collab.digest([mid,route,actor]),sender=m["sender"])
        a.q("INSERT INTO promotions VALUES(?,?,?,?,?,?)",mid,job["id"],route["provider"],route["model"],revision,actor)
        if self.reason(device,job,self.occupied()):
            abort(409)
        a.q("UPDATE intake SET status=?,launched=? WHERE mid=?",
            "started" if revision else "manual",a.now(),mid)
        a.q("DELETE FROM attention_decisions WHERE mid=?",mid)
        return dict(id=mid,job=job["id"],queued=True)

    def tick(self,machine,report):
        # A heartbeat can issue one original request. Never impersonate the worker as the sender.
        a = self.a
        if not a.exists("intake"):
            return
        now = a.now()
        e = a.one("""SELECT i.* FROM intake i JOIN intake_rules r ON r.recipient=i.recipient
                     WHERE i.status='waiting' AND r.target=? ORDER BY i.mid LIMIT 1""",g.user["id"])
        if not e:
            return
        mid = e["mid"]
        r = self.rule(e["recipient"])
        m = a.one("SELECT * FROM messages WHERE id=?",mid)
        if (e["created"]<=now-DAY or not r["hourly"] or e["revision"]!=r["revision"]
                or self.manager(e["recipient"])!=m["sender"] or m["sender"]!=r["manager"]
                or machine!=r["machine"] or report.get("coordinator")!=r["coordinator"]
                or profile(report)!=(r["provider"],r["model"])
                or not self.trusted(m["sender"],e["source"]) or self.work(mid) or self.later(m)):
            a.q("UPDATE intake SET status='changed' WHERE mid=?",mid)
            return
        if a.one("SELECT count(*) FROM intake WHERE recipient=? AND launched>?",
                 e["recipient"],now-3600)[0]>=r["hourly"]:
            return
        a.q("SAVEPOINT intake_start")
        try:
            self.schedule(m,binding(r),0,r["revision"])
        except HTTPException as error:
            a.q("ROLLBACK TO intake_start")
            if error.code not in (409,429):
                a.q("UPDATE intake SET status='invalid' WHERE mid=?",mid)
        finally:
            a.q("RELEASE intake_start")

    def blocked(self,job,t):
        a = self.a
        if not a.exists("promotions"):
            return False
        p = a.one("""SELECT p.*,m.recipient,m.sender FROM promotions p JOIN messages m ON m.id=p.mid
                     WHERE p.job=?""",job)
        if not p:
            return False
        if profile(t)!=(p["provider"],p["model"]):
            return True
        if p["rule"] is None:
            return False
        r = self.rule(p["recipient"])
        intake = a.one("SELECT source FROM intake WHERE mid=?",p["mid"])
        return (not r or not intake or not self.trusted(p["sender"],intake["source"])
                or r["revision"]!=p["rule"] or not r["hourly"]
                or self.manager(p["recipient"])!=p["sender"] or r["manager"]!=p["sender"])

    def pin(self,payload):
        if self.a.exists("promotions"):
            p = self.a.one("SELECT provider,model FROM promotions WHERE job=?",payload["id"])
            if p:
                payload["provider"] = dict(kind=p["provider"],model=p["model"])

    def run_existing(self,mid):
        a = self.a
        m = self.message(mid)
        actor = 0 if g.user["owner"] else g.user["id"]
        if actor:
            self.credential()
        self.ensure()
        prior = a.one("SELECT * FROM mail_launches WHERE mid=?",mid) if self.promoted(mid) else None
        if prior:
            if prior["fingerprint"]!=collab.digest([mid,g.data,actor]):
                abort(409)
            return mail_launch.receipt(prior)
        if self.work(mid) or self.later(m) or self.decided(mid):
            abort(409)
        if a.managed(m["recipient"]):
            if m["sender"]!=1 or not g.user["owner"] or g.data!={"managed":True}:
                abort(403)
            if self.promoted_mission(mid):
                return dict(id=mid,mission=mid,queued=True)
            if a.exists("missions") and a.one("SELECT 1 FROM missions WHERE id=?",mid):
                abort(409)
            a.start(mid,m["recipient"],m["thread"],m["subject"],m["body"])
            a.q("INSERT INTO promoted_missions VALUES(?)",mid)
            return dict(id=mid,mission=mid,queued=True)
        return self.schedule(m,g.data,actor)

    def reroute(self,mid):
        a = self.a
        a.admin()
        m = self.message(mid)
        if not a.exists("mail_launches"):
            abort(409)
        job = a.one("""SELECT j.* FROM mail_launches l JOIN jobs j ON j.id=l.job
                       WHERE l.mid=? AND j.status='queued' AND j.attempts=0""",mid)
        if not job or self.later(m):
            abort(409)
        d = g.data
        option = self.choose(m,d)
        if job["source"]!=d["mode"] or job["creator"] not in (0,option["coordinator"]):
            abort(409)
        self.ensure()
        a.q("UPDATE job_routes SET destinations=? WHERE job=?",collab.encode({str(d["target"]):d["machine"]}),job["id"])
        a.q("UPDATE collaboration SET target=?,installation=? WHERE job=?",d["target"],d["machine"],job["id"])
        a.q("UPDATE mail_launches SET coordinator=? WHERE job=?",option["coordinator"],job["id"])
        # A rerouted send-and-run keeps the original send receipt (no promotion actor).
        a.q("""INSERT INTO promotions VALUES(?,?,?,?,NULL,NULL) ON CONFLICT(mid) DO UPDATE
              SET provider=excluded.provider,model=excluded.model,rule=NULL""",mid,job["id"],d["provider"],d["model"])
        return dict(id=mid,job=job["id"])

    def decided(self,mid):
        return self.a.exists("attention_decisions") and self.a.one(
            "SELECT 1 FROM attention_decisions WHERE mid=? AND action IN ('dismiss','accept')",mid)

    def attention_decision(self,mid):
        a = self.a
        m = self.message(mid)
        self.ensure()
        action = g.data.get("action")
        if action not in ("snooze","dismiss","accept","restore"):
            abort(400)
        if action=="restore":
            a.q("DELETE FROM attention_decisions WHERE mid=?",mid)
            return dict(ok=True)
        state = mail_progress.annotate([dict(m)],a,a.now())[0].get("work") or {}
        if action=="accept" and state.get("status")!="done":
            abort(409)
        if action=="dismiss" and state.get("status") in ("queued","running","interrupted"):
            abort(409)
        a.q("INSERT OR REPLACE INTO attention_decisions VALUES(?,?,?,?,?)",mid,g.me,action,a.now(),
            a.now()+3600 if action=="snooze" else None)
        if action=="dismiss":
            a.q("UPDATE intake SET status='dismissed' WHERE mid=? AND status='waiting'",mid)
        return dict(ok=True)

    def attention_list(self):
        a = self.a
        owner = bool(g.user["owner"])
        now = a.now()
        archive = request.args.get("archive")=="1"
        cursor = request.args.get("before","9007199254740991")
        if not cursor.isascii() or not cursor.isdecimal() or len(cursor)>16 or int(cursor)>=2**53:
            abort(400)
        # Show unanswered original letters and explicit tasks. Replies and team-internal
        # correspondence must never be treated as new requests.
        has_work = a.exists("message_work")
        missions = a.exists("missions")
        decisions = a.exists("attention_decisions")
        work = "LEFT JOIN message_work w ON w.mid=m.id" if has_work else ""
        runs = "LEFT JOIN missions u ON u.id=m.id" if missions else ""
        marks = "LEFT JOIN attention_decisions d ON d.mid=m.id" if decisions else ""
        actions = "d.action,d.until,d.stamp AS decided" if decisions else "NULL AS action"
        task = ("w.batch IS NOT NULL OR w.started IS NOT NULL OR w.finished IS NOT NULL" if has_work else "0")
        task += " OR "+("u.id IS NOT NULL" if missions else "0")
        status = ("d.action IS NOT NULL AND (d.until IS NULL OR d.until>?)" if archive else
                  "(d.action IS NULL OR d.until<=?)") if decisions else ("0" if archive else "1")
        leases = a.exists("mail_launches")
        jobs = "LEFT JOIN mail_launches l ON l.mid=m.id LEFT JOIN jobs j ON j.id=l.job" if leases else ""
        queued = "j.created" if leases else "NULL"
        intake = a.exists("intake")
        auto = "LEFT JOIN intake i ON i.mid=m.id" if intake else ""
        intent = "i.status" if intake else "NULL"
        rows = a.many(f"""SELECT m.id,m.thread,m.sender,m.recipient,m.sent,m.read,
                     CASE WHEN m.sender=? OR m.recipient=? THEN m.subject END AS subject,
                     s.name AS author,r.name AS peer,{actions},{intent} AS intake,{queued} AS queued_at
                     FROM messages m JOIN seats s ON s.id=m.sender JOIN seats r ON r.id=m.recipient
                     {work} {runs} {marks} {auto} {jobs}
                     WHERE m.id<? AND (? OR m.sender=?) AND {status}
                     AND ({task} OR (m.id=m.thread AND NOT EXISTS (
                       SELECT 1 FROM messages n WHERE n.thread=m.thread AND n.id>m.id
                         AND n.sender=m.recipient AND n.recipient=m.sender)))
                     ORDER BY m.id DESC LIMIT 61""",g.me,g.me,int(cursor),int(owner),g.me,
                     *([now] if decisions else []))
        managed = a.ids()
        summary = request.args.get("summary")=="1"
        options = [] if summary else self.options()
        result = []
        for m in mail_progress.annotate(rows[:60],a,now):
            mid = m["id"]
            state = m.get("work") or {}
            kind = state.get("status")
            if not kind and state.get("answered"):
                continue
            if not kind and m["intake"]=="waiting":
                kind = "blocked" if now-m["sent"]>=DAY or self.manager(m["recipient"])!=m["sender"] else "waiting"
            if not kind and m["intake"] in ("changed","invalid"):
                kind = "blocked"
            if owner and not kind and m["recipient"] in managed and m["sender"]!=1 and a.exists("inbox_events"):
                event = a.one("SELECT status FROM inbox_events WHERE mid=?",mid)
                if event and event["status"] in ("approval","waiting"):
                    kind = event["status"]
            m["kind"] = kind or ("read" if m["read"] else "unread")
            m["since"] = state.get("started") or m["queued_at"] or m["sent"]
            threshold = {"queued":600,"running":1800,"waiting":600,"read":900,"unread":900}
            m["alert"] = not archive and now-m["since"]>=threshold.get(m["kind"],0)
            if summary:
                result.append(dict(alert=m["alert"]))
                continue
            if not archive and not state and not self.later(m):
                m["managed"] = m["recipient"] in managed and m["sender"]==1 and owner
                m["targets"] = [o for o in options if o["recipient"]==m["recipient"] and self.allowed(m,o)]
            if m["kind"] in ("queued","interrupted") and a.exists("mail_launches"):
                job = a.one("""SELECT j.id,j.source,j.attempts,c.target FROM mail_launches l
                    JOIN jobs j ON j.id=l.job JOIN collaboration c ON c.job=j.id WHERE l.mid=?""",mid)
                if job:
                    m["job"]=job["id"]
                    if owner and not job["attempts"]:
                        m["alternatives"]=[o for o in options if o["recipient"]==m["recipient"]
                            and self.allowed(m,o) and o["mode"]==job["source"]
                            and o["target"]!=job["target"] and not o["hold"]]
            result.append(m)
        rules = a.many("SELECT * FROM intake_rules") if owner and not summary and a.exists("intake_rules") else []
        return dict(items=result,now=now,more=len(rows)>60,before=rows[59]["id"] if len(rows)>60 else None,
                    rules=rules,options=options,owner=owner)
