"""Owner-only, volatile session directory for the single-process Relay.

No transcripts or prompts in SQLite, job reports, mail, or device telemetry.
Each action is bound to an installation and issued once, never auto-replayed.
"""
import re
import secrets
from threading import RLock

from flask import abort, g

from collab import SECRET
from fleet import block
import usage_limits


def check(ok, code=400):
    if not ok:
        abort(code)


def valid_id(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value)


def validate_report(data):
    rows = data.get("sessions")
    check(isinstance(rows, list) and len(rows) <= 120)
    result = {}
    for r in rows:
        check(isinstance(r, dict) and set(r) == {
            "ref", "revision", "harness", "project", "title", "updated", "state", "history", "resume"})
        check(valid_id(r["ref"]) and r["ref"] not in result and valid_id(r["revision"]))
        for key, limit in (("harness", 40), ("project", 96), ("title", 120)):
            s = r[key]
            check(isinstance(s, str) and 0 < len(s) <= limit and s.isprintable() and not SECRET.search(s))
        check(type(r["updated"]) is int and 0 <= r["updated"] < 2**40)
        check(r["state"] in ("sleeping", "active", "waiting", "unknown"))
        check(type(r["history"]) is bool and type(r["resume"]) is bool)
        result[r["ref"]] = r
    return result


class SessionHub:
    def __init__(self, now):
        self.now = now
        self.lock = RLock()
        self.reports = {}
        self.quotas = {}
        self.actions = {}

    def scope(self):
        return g.db.execute("PRAGMA database_list").fetchone()[2]

    def expire(self):
        stamp = self.now()
        for key, item in list(self.quotas.items()):
            if stamp - item["stamp"] >= 900:
                del self.quotas[key]
        for key, item in list(self.reports.items()):
            if stamp - item["stamp"] >= 900:
                del self.reports[key]
        for ticket, a in list(self.actions.items()):
            if stamp >= a["expires"]:
                if a["status"] in ("queued", "running") and a["kind"] == "resume":
                    self.finish(a, "expired" if a["status"] == "queued" else "lost")
                else:
                    del self.actions[ticket]

    def finish(self, a, status):
        a.pop("prompt", None)
        a.update(status=status, expires=self.now() + (120 if a["kind"] == "history" else 600))

    def busy(self):
        with self.lock:
            self.expire()
            scope = self.scope()
            return {a["device"][2] for a in self.actions.values()
                    if a["device"][0] == scope and a["kind"] == "resume" and a["status"] == "running"}

    def mount(self, app, api, roster, credential, admin, paused, occupied, field):
        def devices():
            scope = self.scope()
            return {(scope, d["connection"], d["machine"]): d for d in roster() if d["approved"]}

        def reason(d, running=False):
            if paused() or d["policy"]["paused"]:
                return "paused"
            if not running and d["machine"] in occupied():
                return "busy"
            telemetry = d["specs"].get("telemetry") or {}
            return block(d["policy"], telemetry, "collaborate", running)

        def fresh(key, d):
            return (key in self.reports and self.now() - self.reports[key]["stamp"] < 180
                    and d["specs"].get("telemetry", {}).get("fresh", False))

        def target():
            credential()
            machine = g.data.get("machine")
            check(valid_id(machine))
            key = self.scope(), g.user["id"], machine
            d = devices().get(key)
            check(d, 403)
            return key, d

        def actions(key):
            return [a for a in self.actions.values() if a["device"] == key]

        @app.post(api + "/sessions/limits")
        def session_limits():
            key, _ = target()
            check(usage_limits.valid(g.data.get("reports")))
            with self.lock:
                self.expire()
                self.quotas[key] = dict(stamp=self.now(), reports=g.data["reports"])
            return dict(ok=True)

        @app.get(api + "/sessions")
        def session_directory():
            admin()
            result, limits = [], []
            with self.lock:
                self.expire()
                for key, d in devices().items():
                    telemetry = d["specs"].get("telemetry") or {}
                    reports = self.quotas.get(key, {}).get("reports", {})
                    for harness in sorted(set(telemetry.get("agents", [])) | set(reports)):
                        limits.append(dict(connection=key[1],device=d["device"],harness=harness,
                                           online=bool(telemetry.get("fresh")),report=reports.get(harness)))
                    report = self.reports.get(key)
                    if not report:
                        continue
                    latest = {a["ref"]: a["status"] for a in actions(key) if a["kind"] == "resume"}
                    rows = [dict(r, outcome=latest.get(r["ref"])) for r in report["rows"].values()]
                    result.append(dict(connection=key[1], machine=key[2], device=d["device"],
                                       stamp=report["stamp"], fresh=fresh(key, d), reason=reason(d),
                                       notice=report["notice"], sessions=rows))
            return dict(devices=result, limits=limits, now=self.now())

        @app.post(api + "/sessions/request")
        def session_request():
            admin()
            data = g.data
            kind, items = data.get("kind"), data.get("items")
            check(kind in ("history", "resume") and isinstance(items, list))
            check(1 <= len(items) <= (6 if kind == "resume" else 1))
            staged = {}
            with self.lock:
                self.expire()
                known = devices()
                for item in items:
                    check(isinstance(item, dict) and type(item.get("connection")) is int
                          and valid_id(item.get("machine")) and valid_id(item.get("ref")))
                    key = self.scope(), item["connection"], item["machine"]
                    d = known.get(key)
                    check(d and fresh(key, d), 409)
                    row = self.reports[key]["rows"].get(item["ref"])
                    check(row and row[kind] and row["revision"] == item.get("revision"), 409)
                    active = [a for a in actions(key) + list(staged.values())
                              if a["device"] == key and a["status"] in ("queued", "running")]
                    check(sum(a["kind"] == kind for a in active) < 6, 429)
                    ticket = secrets.token_hex(16)
                    action = dict(ticket=ticket, device=key, ref=row["ref"], revision=row["revision"],
                                  kind=kind, status="queued", expires=self.now() + 600)
                    if kind == "resume":
                        check(row["state"] == "sleeping" and not reason(d), 409)
                        check(not any(a["ref"] == row["ref"] and a["kind"] == kind for a in active), 409)
                        prompt = field(item.get("prompt"), 1500, multiline=True)
                        check(not SECRET.search(prompt))
                        action["prompt"] = prompt
                    else:
                        cursor = item.get("before", 0)
                        check(type(cursor) is int and 0 <= cursor < 2**53)
                        action.update(before=cursor, expires=self.now() + 180)
                    staged[ticket] = action
                self.actions.update(staged)
            return dict(tickets=list(staged))

        @app.get(api + "/sessions/history/<ticket>")
        def session_history(ticket):
            admin()
            with self.lock:
                self.expire()
                a = self.actions.get(ticket)
                check(a and a["kind"] == "history" and a["device"] in devices(), 404)
                row = self.reports.get(a["device"], {}).get("rows", {}).get(a["ref"])
                check(row and row["history"], 404)
                return dict(status=a["status"], page=a.get("page"))

        @app.post(api + "/sessions/sync")
        def session_sync():
            key, d = target()
            data = g.data
            rows = validate_report(data)
            notice = data.get("notice", "")
            check(isinstance(notice, str) and len(notice) <= 200 and notice.isprintable())
            with self.lock:
                self.expire()
                if data.get("enabled") is False:
                    check(not rows)
                    self.reports.pop(key, None)
                    for a in actions(key):
                        del self.actions[a["ticket"]]
                    return dict(work=[])
                self.reports[key] = dict(rows=rows, stamp=self.now(), notice=notice)
                work = []
                for a in actions(key):
                    row = rows.get(a["ref"])
                    if a["kind"] == "history" and (not row or not row["history"]):
                        del self.actions[a["ticket"]]
                        continue
                    if a["status"] != "queued":
                        continue
                    if not row or not row[a["kind"]]:
                        self.finish(a, "changed")
                        continue
                    if a["kind"] == "resume":
                        if row["revision"] != a["revision"] or row["state"] != "sleeping":
                            self.finish(a, "changed")
                            continue
                        if data.get("claim") is not True or reason(d):
                            continue
                    a.update(status="running", expires=self.now() + 90)
                    payload = {k: a[k] for k in ("kind", "ticket", "ref", "revision", "prompt", "before") if k in a}
                    if a["kind"] == "resume":
                        payload["policy"] = d["policy"]
                        a.pop("prompt")
                    work.append(payload)
                return dict(work=work)

        @app.post(api + "/sessions/update")
        def session_update():
            key, d = target()
            data = g.data
            ticket, status = data.get("ticket"), data.get("status")
            check(valid_id(ticket))
            with self.lock:
                self.expire()
                a = self.actions.get(ticket)
                check(a and a["device"] == key and a["status"] == "running", 409)
                if status == "running":
                    check(a["kind"] == "resume")
                    if reason(d, True):
                        self.finish(a, "interrupted")
                        return dict(stop=True)
                    a["expires"] = self.now() + 90
                    return dict(policy=d["policy"])
                check(status in ("done", "failed", "interrupted", "changed"))
                if status == "done" and a["kind"] == "history":
                    page = data.get("page")
                    check(isinstance(page, dict) and set(page) == {"before", "messages"})
                    check(type(page["before"]) is int and 0 <= page["before"] < 2**53)
                    check(isinstance(page["messages"], list) and len(page["messages"]) <= 60)
                    for msg in page["messages"]:
                        check(isinstance(msg, dict) and set(msg) == {"role", "text"}
                              and msg["role"] in ("user", "assistant")
                              and isinstance(msg["text"], str) and not SECRET.search(msg["text"]))
                    a["page"] = page
                self.finish(a, status)
                return dict(ok=True)
