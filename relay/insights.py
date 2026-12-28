"""Read-only mission comparisons and owner verdicts. Never change routing or rewards."""
from collections import defaultdict
import json
import re
from statistics import median

from flask import abort, g, request

RATINGS = ("accepted", "rework", "rejected")
LIMIT = 200
DAYS = (7, 30, 90)
PROVIDERS = {"claude-cli", "openai", "anthropic", "ollama", "llamacpp", "kimi", "opencode"}
SCHEMA = """CREATE TABLE IF NOT EXISTS mission_ratings(
    run INTEGER PRIMARY KEY REFERENCES missions(id) ON DELETE CASCADE,
    rating TEXT, revision INTEGER NOT NULL, updated INTEGER NOT NULL)"""


def usage_fields(value):
    """Whitelist the label and amount. Never return arbitrary usage details."""
    try:
        data = json.loads(value) if value else {}
    except (ValueError, TypeError, RecursionError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    amount = data.get("cost_microusd")
    if type(amount) is not int or not 0 <= amount < 10**12:
        amount = None
    provider, model = data.get("provider"), data.get("model")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        return amount, ("unknown", "")
    if (not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,95}", model)
            or model.lower().startswith(("sk-", "sl_", "ghp_", "github_pat_"))
            or "://" in model or ".." in model):
        model = ""
    return amount, (provider, model)


def summarize(rows):
    """The wall clock covers a mission once, even if several agents work in parallel."""
    done = sum(r["status"] == "done" for r in rows)
    accepted = sum(r["rating"] == "accepted" for r in rows)
    rated = sum(r["rating"] is not None for r in rows)
    priced = sum(r["priced"] for r in rows)
    starts = sum(r["starts"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    # Charge all work, including failed attempts. Missing costs and unreviewed
    # outcomes must not make one composition look cheaper than another.
    complete = all(r["starts"] > 0 and r["priced"] == r["starts"] for r in rows)
    waits = [w for r in rows for w in r["waits"]]
    return dict(runs=len(rows), done=done, accepted=accepted, rated=rated,
                rework=sum(r["rating"] == "rework" for r in rows),
                rejected=sum(r["rating"] == "rejected" for r in rows),
                failed=sum(r["status"] == "failed" for r in rows),
                cancelled=sum(r["status"] == "cancelled" for r in rows),
                elapsed_median=median(r["elapsed"] for r in rows) if rows else None,
                wait_median=median(waits) if waits else None,
                repeats=sum(r["repeats"] for r in rows), starts=starts, priced=priced,
                cost_per_accepted_microusd=cost/accepted if accepted and complete and rated == done else None)


def aggregate(missions, turns, spans):
    """Compare actual assignment trees and model combinations without double counting."""
    runs = {m["id"]: dict(id=m["id"], lead=m["lead"], finished=m["finished"],
            elapsed=max(0, m["finished"]-m["created"]), status=m["status"],
            rating=m["rating"], revision=m["revision"], team=[], providers=set(),
            starts=0, priced=0, cost=0, waits=[], repeats=0) for m in missions}
    for t in turns:
        runs[t["run"]]["team"].append((t["agent"], t["parent"]))
    stages = {}
    for span in spans:
        if span["started"] is None:
            continue
        r = runs[span["run"]]
        amount, provider = usage_fields(span["usage"])
        wait = max(0,span["started"]-span["queued"])
        work = max(0,(span["finished"] or r["finished"])-span["started"])
        repeated = int(span["attempt"] > 1)
        r["starts"] += 1
        r["priced"] += int(amount is not None)
        r["cost"] += amount or 0
        r["providers"].add(provider)
        r["waits"].append(wait)
        r["repeats"] += repeated
        key = (span["agent"],span["stage"])
        item = stages.setdefault(key,dict(agent=key[0],stage=key[1],starts=0,wait=0,work=0,repeats=0))
        item["starts"] += 1
        item["wait"] += wait
        item["work"] += work
        item["repeats"] += repeated

    grouped = {"team":defaultdict(list), "providers":defaultdict(list)}
    for r in runs.values():
        for key in grouped:
            grouped[key][tuple(sorted(r[key]))].append(r)
    results = {}
    for key, groups in grouped.items():
        results[key] = [dict(members=composition,**summarize(rows))
                        for composition, rows in sorted(groups.items(),key=lambda g:-len(g[1]))]
    results["stages"] = sorted(stages.values(),key=lambda s:-(s["wait"]+s["work"]))
    results["overall"] = summarize(list(runs.values()))
    results["reviews"] = [{k:r[k] for k in ("id","lead","finished","rating","revision")}
                          for r in runs.values() if r["status"]=="done"]
    return results


def mount(app, api, agency):
    @app.get(api+"/insights")
    def mission_insights():
        agency.admin()
        days = request.args.get("days","30")
        if days not in {str(n) for n in DAYS}:
            abort(400)
        days = int(days)
        if not agency.exists("missions"):
            return dict(days=days,truncated=False,**aggregate([],[],[]))
        fields, join = "NULL AS rating,0 AS revision", ""
        if agency.exists("mission_ratings"):
            fields = "r.rating,COALESCE(r.revision,0) AS revision"
            join = "LEFT JOIN mission_ratings r ON r.run=m.id"
        rows = agency.many(f"""SELECT m.id,m.lead,m.created,m.finished,m.status,{fields}
                  FROM missions m {join} WHERE m.finished BETWEEN ? AND ?
                  AND m.status IN ('done','cancelled','failed')
                  ORDER BY m.finished DESC,m.id DESC LIMIT ?""",
                  agency.now()-days*86400,agency.now(),LIMIT+1)
        ids = [row["id"] for row in rows[:LIMIT]]
        if not ids:
            return dict(days=days,truncated=False,**aggregate([],[],[]))
        slots = ",".join("?" for _ in ids)
        turns = agency.q(f"SELECT run,agent,parent FROM turns WHERE run IN ({slots})",*ids)
        spans = agency.q(f"""SELECT run,agent,stage,queued,started,finished,attempt,usage
                         FROM spans WHERE run IN ({slots})""",*ids)
        return dict(days=days,truncated=len(rows)>LIMIT,**aggregate(rows[:LIMIT],turns,spans))

    @app.get(api+"/insights/<int:run>/result")
    def mission_result(run):
        # The owner can inspect the same final answer delivered to their mailbox,
        # on demand only. Never include a specialist's private context or memory.
        agency.admin()
        if not agency.exists("missions"):
            abort(404)
        item = agency.one("""SELECT t.answer FROM missions m JOIN turns t
                 ON t.run=m.id AND t.agent=m.lead WHERE m.id=? AND m.status='done'
                 AND t.parent IS NULL AND t.status='done'""",agency.number(run))
        if not item:
            abort(404)
        return dict(answer=item["answer"])

    @app.post(api+"/insights/<int:run>")
    def rate_mission(run):
        agency.admin()
        run = agency.number(run)
        data = g.data
        if (set(data) != {"rating","revision"} or type(data["revision"]) is not int
                or data["revision"] < 0 or data["rating"] not in (*RATINGS,None)):
            abort(400)
        if not agency.exists("missions"):
            abort(404)
        mission = agency.one("SELECT status,finished FROM missions WHERE id=?",run)
        if not mission:
            abort(404)
        if mission["status"] != "done" or mission["finished"] is None:
            abort(409)
        # The relay opened BEGIN IMMEDIATE before dispatch. A stale browser cannot
        # overwrite another tab's verdict, even when it has been explicitly cleared.
        agency.q(SCHEMA)
        previous = agency.one("SELECT rating,revision FROM mission_ratings WHERE run=?",run)
        revision = previous["revision"] if previous else 0
        if previous and previous["rating"] == data["rating"]:
            return dict(rating=previous["rating"],revision=revision)
        if data["revision"] != revision:
            abort(409)
        agency.q("""INSERT INTO mission_ratings VALUES(?,?,?,?) ON CONFLICT(run) DO UPDATE SET
                 rating=excluded.rating,revision=excluded.revision,updated=excluded.updated""",
                 run,data["rating"],revision+1,agency.now())
        return dict(rating=data["rating"],revision=revision+1)
