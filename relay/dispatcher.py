"""SQLite-backed team queue. API writes already hold BEGIN IMMEDIATE."""
import json
import re
import secrets

from flask import abort, g

import collab
from fleet import PRESETS, DEFAULT, KINDS, CODE, block, score

TABLES = (
    """CREATE TABLE IF NOT EXISTS device_rules(
    machine TEXT PRIMARY KEY, access_id INTEGER UNIQUE NOT NULL, rules TEXT NOT NULL, revision INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS jobs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, creator INTEGER NOT NULL, nonce TEXT NOT NULL,
    kind TEXT NOT NULL, source TEXT NOT NULL, priority INTEGER NOT NULL, created INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued', machine TEXT, worker INTEGER, lease TEXT, expires INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0, result TEXT, review INTEGER NOT NULL, parent INTEGER,
    UNIQUE(creator,nonce))""",
    "CREATE TABLE IF NOT EXISTS fleet_pause (id INTEGER PRIMARY KEY CHECK(id=1))",
    """CREATE TABLE IF NOT EXISTS collaboration(
    job INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    batch INTEGER NOT NULL, target INTEGER NOT NULL, installation TEXT NOT NULL, sender INTEGER NOT NULL,
    fingerprint TEXT NOT NULL, request TEXT NOT NULL, answer TEXT, digest TEXT)""",
    "CREATE INDEX IF NOT EXISTS batch_jobs ON collaboration(batch)",
)
ACTIVE = "('queued','running')"
LEASE = 120
REPO = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}"


def valid_source(kind, value):
    if not isinstance(value, str):
        return False
    if kind in CODE:
        return bool(re.fullmatch(REPO + r"(?:@[a-f0-9]{40})?", value))
    if kind == "video":
        return bool(re.fullmatch("[a-f0-9]{64}", value))
    return value == ""


def validate_rules(rules):
    if not isinstance(rules, dict) or set(rules) != set(DEFAULT):
        abort(400)
    if rules["role"] not in list(PRESETS) or any(type(rules[k]) is not bool for k in ("paused", "ac", "submit")):
        abort(400)
    for k, lo, hi in (("cpu", 1, 100), ("gpu", 1, 100), ("idle", 0, 1440)):
        if type(rules[k]) is not int or not lo <= rules[k] <= hi:
            abort(400)
    kinds = rules["allow"]
    if not isinstance(kinds, list) or any(k not in KINDS for k in kinds) or len(kinds) != len(set(kinds)):
        abort(400)


def mount(app, api, query, one, many, devices, admin, number, now, guides):
    def ready():
        return bool(one("SELECT 1 FROM sqlite_master WHERE name='device_rules' AND type='table'"))

    def paused():
        return bool(one("SELECT 1 FROM fleet_pause"))

    def ensure():
        for sql in TABLES:
            query(sql)
        # Reassign only cheap, idempotent jobs. Lost execution of other recipes needs review.
        query("""UPDATE jobs SET status=CASE WHEN kind IN ('inventory','checkout') AND attempts<3
              THEN 'queued' ELSE 'interrupted' END, lease=NULL, expires=NULL,worker=NULL,machine=NULL
              WHERE status='running' AND expires<=?""", now())
        prune_completed()

    def prune_completed():
        query("""DELETE FROM jobs WHERE id IN (SELECT job FROM collaboration WHERE batch IN
              (SELECT c.batch FROM collaboration c JOIN jobs j ON j.id=c.job GROUP BY c.batch
               HAVING MAX(j.created)<? AND SUM(j.status IN ('queued','running'))=0))""", now()-7*86400)

    def credential():
        if g.user["owner"] or not one("SELECT 1 FROM access WHERE id=? AND digest=?", g.user["id"], g.secret):
            abort(403)

    def decorate(rows):
        known = ready()
        rules = {r["machine"]: r for r in many("SELECT * FROM device_rules")} if known else {}
        for d in rows:
            config = rules.get(d["machine"])
            d["policy"] = json.loads(config["rules"]) if config else DEFAULT
            d["revision"] = config["revision"] if config else 0
            d["approved"] = bool(config and config["access_id"] == d["connection"])
        return rows

    def occupied():
        return {r[0] for r in query("SELECT machine FROM jobs WHERE status='running' AND expires>?", now())}

    def queue_hint(machine, report):
        if not ready():
            return False
        # Expired reservations must be recycled even when no new jobs arrive.
        if one("SELECT 1 FROM jobs WHERE status='running' AND expires<=? LIMIT 1",now()):
            ensure()
        elif one("SELECT 1 FROM jobs WHERE kind='collaborate' AND created<? LIMIT 1",now()-7*86400):
            prune_completed()
        if not one("SELECT 1 FROM jobs WHERE status='queued' LIMIT 1") or paused():
            return False
        config=one("SELECT rules FROM device_rules WHERE access_id=? AND machine=?",g.user["id"],machine)
        if not config or machine in occupied():
            return False
        device=dict(machine=machine,connection=g.user["id"],approved=True,policy=json.loads(config["rules"]),
                    specs=dict(telemetry=dict(report,fresh=True)))
        return any(not reason(device,job,set()) for job in
                   query("SELECT id,kind,source FROM jobs WHERE status='queued'"))

    def reason(d, job, busy):
        if not d["approved"]:
            return "unapproved"
        if d["machine"] in busy:
            return "busy"
        t = d["specs"].get("telemetry")
        why = block(d["policy"], t, job["kind"])
        if why:
            return why
        if job["kind"] in CODE and t.get("repo") != job["source"].split("@")[0]:
            return "repository"
        if job["kind"] == "collaborate":
            task = one("SELECT target,installation,sender,request FROM collaboration WHERE job=?", job["id"])
            if not task or task["target"] != d["connection"] or task["installation"] != d["machine"]:
                return "target"
            if task["sender"] != t.get("coordinator") or not t.get("claude_ready"):
                return "partner"
            if collab.requirements(json.loads(task["request"])["environment"], t["tools"]):
                return "environment"
        return None

    def candidate(rows, job, busy):
        eligible = [d for d in rows if not reason(d, job, busy)]
        return max(eligible, key=lambda d: score(d["policy"], d["specs"]["telemetry"]), default=None)

    def overview(rows, *, pulse=False):
        decorate(rows)
        result = dict(presets=PRESETS, jobs=[], paused=False, can_submit=bool(g.user["owner"]),
                      connection=g.user["id"] if not g.user["owner"] else None)
        if not ready():
            return result
        result["paused"] = paused()
        busy = occupied()
        for d in rows:
            d["busy"] = d["machine"] in busy
            if d["approved"]:
                t = d["specs"].get("telemetry") or {}
                hold = "paused" if result["paused"] else "busy" if d["busy"] else None
                d["availability"] = {k:hold or block(d["policy"],t,k) or "ready"
                                     for k in t.get("offers",[]) if k in d["policy"]["allow"]}
            if (d["approved"] and d["connection"] == g.user["id"] and d["policy"]["submit"]
                    and one("SELECT 1 FROM access WHERE id=? AND digest=?", g.user["id"], g.secret)):
                result["can_submit"] = True
        if pulse:
            # No task payloads, results, history or per-job eligibility scans on the inbox timer.
            result["jobs"] = many("SELECT id,kind,status,machine FROM jobs "
                                  "WHERE status='queued' OR (status='running' AND expires>?) ORDER BY id", now())
            return result
        jobs = many(f"""SELECT id,kind,source,priority,created,status,machine,expires,attempts,result,parent,review
                    FROM jobs ORDER BY status IN {ACTIVE} DESC,id DESC LIMIT 60""")
        # Never load the private snapshots just to label the public queue.
        grouped = {r["job"]:r for r in many("SELECT job,batch,target FROM collaboration")} if any(
            j["kind"]=="collaborate" for j in jobs) else {}
        for j in jobs:
            if j["id"] in grouped:
                task=grouped[j["id"]]
                j.update(batch=task["batch"],target=task["target"])
            if j["status"] == "running" and j["expires"] <= now():
                j["status"] = "expired"
            if j["status"] == "queued":
                j["waiting"] = {str(d["connection"]): reason(d, j, busy) or "ready" for d in rows}
            if j["result"]:
                j["result"] = json.loads(j["result"])
        result["jobs"] = jobs
        return result

    @app.post(api + "/device-policy")
    def device_policy():
        admin()
        ensure()
        rules = g.data.get("policy")
        validate_rules(rules)
        aid = number(g.data.get("connection"))
        device = next((d for d in decorate(devices()) if d["connection"] == aid), None)
        if not device or not device["machine"] or device["machine"] != g.data.get("machine"):
            abort(409)
        if type(g.data.get("revision")) is not int or device["revision"] != g.data["revision"]:
            abort(409)
        # Explicit approval is bound both to this key and to this installation.
        query("DELETE FROM device_rules WHERE access_id=? OR machine=?", aid, device["machine"])
        query("INSERT INTO device_rules VALUES(?,?,?,?)", device["machine"], aid,
              json.dumps(rules), device["revision"] + 1)
        return dict(ok=True)

    @app.post(api + "/fleet-pause")
    def fleet_pause():
        admin()
        ensure()
        if type(g.data.get("paused")) is not bool:
            abort(400)
        query("INSERT OR IGNORE INTO fleet_pause VALUES(1)" if g.data["paused"] else "DELETE FROM fleet_pause")
        return dict(ok=True)

    def enqueue(creator, nonce, kind, source, priority, review, parent=None):
        return query("""INSERT INTO jobs(creator,nonce,kind,source,priority,created,review,parent)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     creator, nonce, kind, source, priority, now(), int(review), parent).lastrowid

    @app.post(api + "/jobs")
    def job_create():
        ensure()
        if not g.user["owner"]:
            credential()
            if not any(d["approved"] and d["connection"] == g.user["id"] and d["policy"]["submit"]
                       for d in decorate(devices())):
                abort(403)
        if set(g.data) != {"kind", "source", "priority", "review", "nonce"}:
            abort(400)
        kind, src, priority, review, nonce = (g.data[k] for k in ("kind","source","priority","review","nonce"))
        if (kind not in KINDS or kind in ("review","collaborate") or not valid_source(kind, src) or type(priority) is not int
                or priority not in range(4) or type(review) is not bool or not isinstance(nonce, str)
                or not re.fullmatch("[a-zA-Z0-9_-]{8,64}", nonce)):
            abort(400)
        creator = g.user["id"] if not g.user["owner"] else 0
        old = one("SELECT * FROM jobs WHERE creator=? AND nonce=?", creator, nonce)
        if old:
            if (old["kind"],old["source"],old["priority"],old["review"]) != (kind,src,priority,review):
                abort(409)
            return dict(id=old["id"])
        if one(f"SELECT count(*) FROM jobs WHERE status IN {ACTIVE}")[0] >= 40:
            abort(429)
        query(f"""DELETE FROM jobs WHERE status NOT IN {ACTIVE}
              AND id NOT IN (SELECT id FROM jobs ORDER BY id DESC LIMIT 200)
              AND id NOT IN (SELECT parent FROM jobs WHERE parent IS NOT NULL AND status IN {ACTIVE})
              AND id NOT IN (SELECT job FROM collaboration)""")
        return dict(id=enqueue(creator, nonce, kind, src, priority, review))

    @app.post(api + "/delegate")
    def delegate():
        credential()
        ensure()
        creator = g.user["id"]
        rows = decorate(devices())
        sender = next((d for d in rows if d["connection"] == creator and d["approved"]
                       and d["policy"]["submit"]), None)
        if not sender:
            abort(403)
        if set(g.data) != {"nonce","spec","target"}:
            abort(400)
        spec, target, nonce = g.data["spec"], g.data["target"], g.data["nonce"]
        if (type(target) is not int or target < 0 or target >= 2**53 or not isinstance(nonce,str)
                or not re.fullmatch("[a-zA-Z0-9_-]{8,64}",nonce)):
            abort(400)
        try:
            collab.validate(spec)
        except (ValueError,TypeError):
            abort(400)
        signature = collab.digest(g.data)
        existing = one("""SELECT c.batch,c.fingerprint,c.target FROM collaboration c JOIN jobs j
                       ON j.id=c.job WHERE j.creator=? AND j.nonce=?""",creator,"batch."+nonce+".0")
        if existing:
            if existing["fingerprint"] != signature:
                abort(409)
            return dict(batch=existing["batch"],target=existing["target"],snapshot=collab.digest(spec["files"]))
        eligible = []
        for d in rows:
            if (not d["approved"] or d["machine"] == sender["machine"] or
                    (target and target != d["connection"]) or "collaborate" not in d["policy"]["allow"]):
                continue
            t = d["specs"].get("telemetry") or {}
            if (d["policy"]["paused"] or not t.get("fresh") or not t.get("claude_ready") or t.get("coordinator")!=creator
                    or "collaborate" not in t["offers"] or collab.requirements(spec["environment"],t["tools"])):
                continue
            eligible.append(d)
        if not eligible:
            abort(409)
        busy = occupied()
        if not target:
            eligible = [d for d in eligible if not paused() and d["machine"] not in busy
                        and not block(d["policy"],d["specs"]["telemetry"],"collaborate")]
            if not eligible:
                abort(409)
        def rank(d):
            t = d["specs"]["telemetry"]
            return (not block(d["policy"],t,"collaborate") and d["machine"] not in busy,score(d["policy"],t))
        chosen = max(eligible,key=rank)
        count = len(spec["parts"])
        if (one(f"SELECT count(*) FROM jobs WHERE status IN {ACTIVE}")[0]+count>40
                or one("SELECT count(*) FROM collaboration")[0]+count>48):
            abort(429)
        batch = None
        for index, part in enumerate(spec["parts"]):
            job = enqueue(creator, f"batch.{nonce}.{index}", "collaborate", part["mode"], 2, False)
            batch = batch or job
            query("""INSERT INTO collaboration(job,batch,target,installation,sender,fingerprint,request)
                  VALUES(?,?,?,?,?,?,?)""",job,batch,chosen["connection"],chosen["machine"],creator,
                  signature,collab.encode(collab.packet(spec,index)))
        return dict(batch=batch,target=chosen["connection"],snapshot=collab.digest(spec["files"]))

    @app.get(api + "/delegations/receipt/<nonce>")
    def delegation_receipt(nonce):
        credential()
        if not re.fullmatch("[a-zA-Z0-9_-]{8,64}",nonce):
            abort(400)
        if not one("SELECT 1 FROM sqlite_master WHERE name='collaboration'"):
            return {}
        row=one("""SELECT c.batch,c.fingerprint,c.target FROM collaboration c JOIN jobs j
                   ON j.id=c.job WHERE j.creator=? AND j.nonce=?""",g.user["id"],"batch."+nonce+".0")
        return dict(row) if row else {}

    @app.get(api + "/delegations/<int:batch>/progress")
    def progress(batch):
        credential()
        if batch >= 2**53 or not one("SELECT 1 FROM sqlite_master WHERE name='collaboration'"):
            abort(404)
        parts=many("""SELECT j.id,j.status,j.expires FROM collaboration c JOIN jobs j ON j.id=c.job
                      WHERE c.batch=? AND c.sender=? ORDER BY j.id""",batch,g.user["id"])
        if not parts:
            abort(404)
        for item in parts:
            if item["status"]=="running" and item["expires"]<=now():
                item["status"]="interrupted"
        return dict(parts=parts,pending=any(p["status"] in ("queued","running") for p in parts))

    @app.get(api + "/delegations/<int:batch>")
    def collect(batch):
        credential()
        if batch >= 2**53 or not one("SELECT 1 FROM sqlite_master WHERE name='collaboration'"):
            abort(404)
        parts = many("""SELECT j.id,j.status,j.expires,j.source AS mode,j.result,c.request,c.answer,c.digest
                      FROM collaboration c JOIN jobs j ON j.id=c.job
                      WHERE c.batch=? AND c.sender=? ORDER BY j.id""",batch,g.user["id"])
        if not parts:
            abort(404)
        for part in parts:
            if part["status"]=="running" and part["expires"]<=now():
                part["status"]="interrupted"
            for name in ("request","answer","result"):
                if part[name]:
                    part[name]=json.loads(part[name])
            if part["status"]!="done":
                part["error"]=(part["result"] or {}).get("summary")
        return dict(batch=batch,entries=parts)

    @app.get(api + "/delegations")
    def resume():
        credential()
        if not one("SELECT 1 FROM sqlite_master WHERE name='collaboration'"):
            return dict(batches=[])
        records={}
        for row in query("""SELECT j.id,j.status,j.expires,j.created,j.source,c.request,c.batch,c.target
                        FROM collaboration c JOIN jobs j ON j.id=c.job WHERE c.sender=?
                        ORDER BY c.batch DESC,j.id""",g.user["id"]):
            batch=row["batch"]
            if batch not in records:
                request=json.loads(row["request"])
                records[batch]=dict(batch=batch,target=row["target"],created=row["created"],
                                    snapshot=collab.digest(request["files"]),paths=list(request["files"]),
                                    goal=request["goal"][:160],parts=[])
            expired=row["status"]=="running" and row["expires"]<=now()
            records[batch]["parts"].append(dict(id=row["id"],mode=row["source"],
                                                status="interrupted" if expired else row["status"]))
        return dict(batches=list(records.values()))

    @app.post(api + "/delegations/<int:batch>/cancel")
    def cancel_batch(batch):
        credential()
        ensure()
        if batch >= 2**53:
            abort(400)
        n = query(f"""UPDATE jobs SET status='cancelled',lease=NULL WHERE status IN {ACTIVE}
                  AND id IN (SELECT job FROM collaboration WHERE sender=? AND batch=?)""",g.user["id"],batch)
        return dict(cancelled=n.rowcount)

    @app.post(api + "/job-cancel")
    def job_cancel():
        admin()
        ensure()
        if not query(f"UPDATE jobs SET status='cancelled',lease=NULL WHERE id=? AND status IN {ACTIVE}",
                     number(g.data.get("id"))).rowcount:
            abort(409)
        return dict(ok=True)

    @app.post(api + "/job-pull")
    def job_pull():
        credential()
        ensure()
        if paused():
            return {}
        rows, busy = decorate(devices()), occupied()
        for job in many("SELECT * FROM jobs WHERE status='queued' ORDER BY priority DESC,id"):
            d = candidate(rows, job, busy)
            if not d:
                continue
            busy.add(d["machine"])
            if d["connection"] != g.user["id"]:
                continue
            lease = secrets.token_hex(16)
            query("""UPDATE jobs SET status='running',machine=?,worker=?,lease=?,expires=?,attempts=attempts+1
                     WHERE id=?""", d["machine"], d["connection"], lease, now()+LEASE, job["id"])
            payload = dict(id=job["id"], kind=job["kind"], source=job["source"], lease=lease,
                           machine=d["machine"], policy=d["policy"])
            if job["parent"]:
                payload["parent"] = dict(one("SELECT kind,status FROM jobs WHERE id=?", job["parent"]))
            if job["kind"] == "collaborate":
                task = one("SELECT * FROM collaboration WHERE job=?", job["id"])
                payload.update(request=json.loads(task["request"]), sender=task["sender"], batch=task["batch"])
                guides.attach(payload)
            return payload
        return {}

    @app.post(api + "/job-update")
    def job_update():
        credential()
        ensure()
        job = one("SELECT * FROM jobs WHERE id=? AND worker=? AND status='running'",
                  number(g.data.get("id")), g.user["id"])
        if not job or job["lease"] != g.data.get("lease"):
            abort(409)
        d = next((r for r in decorate(devices()) if r["connection"] == job["worker"]), None)
        policy = d["policy"] if d else DEFAULT
        if (paused() or not d or not d["approved"] or job["machine"] != d["machine"]
                or block(policy, d["specs"].get("telemetry"), job["kind"], running=True)):
            query("UPDATE jobs SET status='interrupted',lease=NULL WHERE id=?", job["id"])
            return dict(stop=True)
        status = g.data.get("status")
        if status == "running":
            query("UPDATE jobs SET expires=? WHERE id=?", now()+LEASE, job["id"])
            return dict(policy=policy)
        if status not in ("done", "failed", "interrupted"):
            abort(400)
        result = g.data.get("result")
        if job["kind"] == "collaborate":
            task = one("SELECT * FROM collaboration WHERE job=?", job["id"])
            if not task or task["target"] != g.user["id"]:
                abort(409)
            if status == "done":
                answer = g.data.get("answer")
                try:
                    collab.validate_answer(json.loads(task["request"]),answer)
                except (ValueError,TypeError):
                    abort(400)
                guides.returned(job, answer)
                checksum = collab.digest(answer)
                query("UPDATE collaboration SET answer=?,digest=? WHERE job=?",collab.encode(answer),checksum,job["id"])
                result = dict(summary="Ответ доступен координатору",digest=checksum)
            else:
                code = result.get("summary") if isinstance(result,dict) else None
                result = dict(summary=code if code in ("ClaudeUnavailable","InvalidProposal","QuotaLimit",
                              "EnvironmentMismatch","CommandFailed","Timeout") else "Interrupted")
        if not isinstance(result, dict) or set(result) - {"artifact","commit","summary","digest"}:
            abort(400)
        for k, v in result.items():
            if not isinstance(v, str) or not v or len(v)>600 or not v.isprintable():
                abort(400)
            if k == "commit" and not re.fullmatch("[a-f0-9]{40}",v):
                abort(400)
            if k == "digest" and not re.fullmatch("[a-f0-9]{64}",v):
                abort(400)
            if k == "artifact" and not re.fullmatch(r"SwarmLift/jobs/[a-f0-9]{32}/[0-9]+/[a-f0-9]{16}\.(json|mp4)",v):
                abort(400)
        query("UPDATE jobs SET status=?,lease=NULL,expires=NULL,result=? WHERE id=?",
              status, json.dumps(result,ensure_ascii=False), job["id"])
        if job["review"] and status in ("done","failed"):
            enqueue(job["creator"], "review."+str(job["id"]), "review", "", job["priority"], False, job["id"])
        return dict(ok=True)

    return overview, queue_hint
