"""Opt-in inbox rules. Send and heartbeat already own the team's write transaction."""
import hashlib
import re
import unicodedata

from flask import abort, g, request
from werkzeug.exceptions import HTTPException


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS inbox_rules(
       sender INTEGER NOT NULL REFERENCES seats(id), agent INTEGER NOT NULL REFERENCES agents(seat),
       mode TEXT NOT NULL, hourly INTEGER NOT NULL, revision INTEGER NOT NULL,
       PRIMARY KEY(sender,agent))""",
    """CREATE TABLE IF NOT EXISTS inbox_events(
       mid INTEGER PRIMARY KEY REFERENCES messages(id), sender INTEGER NOT NULL,
       agent INTEGER NOT NULL, connection INTEGER NOT NULL, fingerprint TEXT NOT NULL,
       created INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, approved INTEGER,
       due INTEGER NOT NULL, started INTEGER, mission INTEGER UNIQUE REFERENCES missions(id))""",
    "CREATE INDEX IF NOT EXISTS inbox_due ON inbox_events(status,due,mid)",
    "CREATE INDEX IF NOT EXISTS inbox_frequency ON inbox_events(sender,agent,started)",
    "CREATE INDEX IF NOT EXISTS inbox_duplicates ON inbox_events(sender,agent,fingerprint,created)",
)
# Only new, original letters can be triggers. Internal agent mail bypasses incoming entirely.
AUTOREPLY = re.compile(
    r"^(?:(?:re|fw|fwd|ответ|пересылка)(?:\[\d+\])?\s*:|"
    r"auto(?:matic)?[ -]?reply\b|out of office\b|автоответ\b|автоматический ответ\b)",re.I)
PAGE_SIZE = 30
DAY = 86400


def mount(app, api, agency):
    bus = InboxEvents(agency)
    app.get(api+"/events")(bus.event_list)
    app.get(api+"/events/<int:mid>")(bus.event_detail)
    app.post(api+"/events/rules")(bus.event_rule)
    app.post(api+"/events/<int:mid>/decision")(bus.event_decision)
    return bus


class InboxEvents:
    def __init__(self, agency):
        self.a = agency

    def _mode(self, agent):
        return self.a.policy_for(agent).get("inbox", "deny")

    def _rule(self, sender, agent):
        return self.a.one("SELECT * FROM inbox_rules WHERE sender=? AND agent=?",sender,agent)

    def _trusted(self, sender, connection=None):
        # Authorize by an actual non-owner mailbox and its still active access, never by display name.
        return (sender != 1 and not self.a.managed(sender) and
                self.a.one("""SELECT 1 FROM access WHERE seat=? AND revoked IS NULL
                              AND owner=0 AND (? IS NULL OR id=?)""",sender,connection,connection))

    def event_rule(self):
        a = self.a
        a.admin()
        d = g.data
        if set(d) != {"sender","agent","mode","hourly","revision"}:
            abort(400)
        sender, agent = a.number(d["sender"]), a.number(d["agent"])
        mode, hourly, revision = d["mode"], d["hourly"], d["revision"]
        if (mode not in ("auto","approval","off") or type(hourly) is not int
                or not 1<=hourly<=12 or type(revision) is not int):
            abort(400)
        if not a.managed(agent) or (mode!="off" and not self._trusted(sender)):
            abort(409)
        for sql in SCHEMA:
            a.q(sql)
        old = self._rule(sender,agent)
        if revision != (old["revision"] if old else 0) or (not old and mode=="off"):
            abort(409)
        a.q("""INSERT INTO inbox_rules VALUES(?,?,?,?,?)
               ON CONFLICT(sender,agent) DO UPDATE SET mode=excluded.mode,
               hourly=excluded.hourly,revision=excluded.revision""",sender,agent,mode,hourly,revision+1)
        # Changing a rule never silently upgrades an older approval or replays old mail.
        a.q("""UPDATE inbox_events SET status=?,reason='rule_changed',approved=NULL
               WHERE sender=? AND agent=? AND status IN ('waiting','approval')""",
            "cancelled" if mode=="off" else "approval",sender,agent)
        return dict(ok=True,revision=revision+1)

    def event_list(self):
        a = self.a
        a.admin()
        sources = a.many("""SELECT DISTINCT s.id,s.name FROM seats s JOIN access k ON k.seat=s.id
                            WHERE s.id<>1 AND k.owner=0 AND k.revoked IS NULL ORDER BY s.id""")
        agents = [dict(id=sid,name=p["name"],inbox=self._mode(sid)) for sid,p in a.profiles().items()]
        data = dict(senders=sources,agents=agents,rules=[],events=[],pending=0,more=False)
        if not a.exists("inbox_events"):
            return data
        values = request.args.get("before")
        if values is not None and not re.fullmatch(r"[1-9][0-9]{0,15}",values):
            abort(400)
        before = a.number(int(values)) if values else 2**53
        data["rules"] = a.many("SELECT * FROM inbox_rules ORDER BY agent,sender")
        data["pending"] = a.one("SELECT count(*) FROM inbox_events WHERE status='approval'")[0]
        only_open = int(request.args.get("open")=="1")
        events = a.many("""SELECT e.mid,e.sender,e.agent,e.created,e.status,e.reason,e.due,e.approved,
                 e.mission,e.started,m.subject,t.status AS outcome FROM inbox_events e
                 JOIN messages m ON m.id=e.mid LEFT JOIN missions t ON t.id=e.mission
                 WHERE e.mid<? AND (?=0 OR e.status IN ('waiting','approval'))
                 ORDER BY e.mid DESC LIMIT ?""",before,only_open,PAGE_SIZE+1)
        data.update(events=events[:PAGE_SIZE],more=len(events)>PAGE_SIZE)
        return data

    def _event(self, mid):
        a = self.a
        if not a.exists("inbox_events"):
            abort(404)
        row = a.one("SELECT * FROM inbox_events WHERE mid=?",a.number(mid))
        if not row:
            abort(404)
        return row

    def event_detail(self, mid):
        a = self.a
        a.admin()
        event = self._event(mid)
        letter = dict(a.one("SELECT id,sender,recipient,subject,body,sent FROM messages WHERE id=?",mid))
        return dict(letter=letter,status=event["status"],inbox=self._mode(event["agent"]))

    def incoming(self, mid, sender, to):
        a = self.a
        if g.me!=sender or g.user["owner"] or not a.exists("inbox_rules"):
            return
        rule = self._rule(sender,to)
        if not rule or rule["mode"]=="off" or not self._trusted(sender,g.user["id"]):
            return
        mode = self._mode(to)
        if mode not in ("auto","approval"):
            return
        msg = a.one("""SELECT body,subject FROM messages WHERE sender=? AND recipient=?
                       AND id=? AND thread=id""",sender,to,mid)
        if not msg or AUTOREPLY.match(unicodedata.normalize("NFKC",msg["subject"]).strip()):
            return
        body = " ".join(unicodedata.normalize("NFKC",msg["body"]).casefold().split())
        digest = hashlib.sha256(body.encode()).hexdigest()
        now = a.now()
        if a.one("""SELECT 1 FROM inbox_events WHERE sender=? AND agent=?
                    AND fingerprint=? AND created>?""",sender,to,digest,now-DAY):
            return
        status = "waiting" if mode==rule["mode"]=="auto" else "approval"
        a.q("""INSERT OR IGNORE INTO inbox_events(mid,sender,agent,connection,fingerprint,created,status,due)
               VALUES(?,?,?,?,?,?,?,?)""",mid,sender,to,g.user["id"],digest,now,status,now)

    def event_decision(self, mid):
        a = self.a
        a.admin()
        if set(g.data)!={"action"} or g.data["action"] not in ("approve","cancel"):
            abort(400)
        event = self._event(mid)
        if event["status"] not in ("waiting","approval"):
            abort(409)
        if g.data["action"]=="cancel":
            a.q("UPDATE inbox_events SET status='cancelled',reason='owner' WHERE mid=?",mid)
        else:
            if event["status"]!="approval":
                abort(409)
            if (self._mode(event["agent"]) not in ("auto","approval")
                    or not self._trusted(event["sender"],event["connection"])):
                abort(403)
            a.q("UPDATE inbox_events SET approved=?,status='waiting',due=?,reason=NULL WHERE mid=?",
                a.now(),a.now(),mid)
            self._dispatch(self._event(mid))
        row = self._event(mid)
        return dict(status=row["status"],mission=row["mission"],reason=row["reason"])

    def tick(self):
        a = self.a
        if not a.exists("inbox_events"):
            return
        # A heartbeat does bounded work even if many senders send mail at once.
        event = a.one("""SELECT * FROM inbox_events WHERE status='waiting' AND due<=?
                         ORDER BY due,mid LIMIT 1""",a.now())
        if event:
            self._dispatch(event)

    def _dispatch(self, event):
        a = self.a
        now, mid = a.now(),event["mid"]
        sender, agent = event["sender"],event["agent"]
        def hold(reason, due=None):
            a.q("UPDATE inbox_events SET status=?,reason=?,due=?,approved=? WHERE mid=?",
                "waiting" if due else "approval",reason,due or now,event["approved"] if due else None,mid)

        rule = self._rule(sender,agent)
        if not rule or rule["mode"]=="off" or not self._trusted(sender,event["connection"]):
            a.q("UPDATE inbox_events SET status='cancelled',reason='revoked' WHERE mid=?",mid)
            return
        mode = self._mode(agent)
        if mode not in ("auto","approval"):
            return hold("permission")
        if event["approved"] is None and (mode!="auto" or rule["mode"]!="auto"):
            return hold("approval")
        if (event["approved"] or event["created"])<=now-DAY:
            return hold("stale")
        # A rolling window counts actual launches, including those explicitly approved.
        last = a.many("""SELECT started FROM inbox_events WHERE sender=? AND agent=?
                         AND started>? ORDER BY started DESC LIMIT ?""",sender,agent,now-3600,rule["hourly"])
        if len(last)>=rule["hourly"]:
            return hold("rate",last[-1]["started"]+3600)
        if a.one("SELECT 1 FROM missions WHERE lead=? AND finished IS NULL",agent):
            return hold("busy",now+60)
        # A rejected mission must leave no partial letters, reservations or worker tasks.
        # Keep the outer write transaction (heartbeat or owner decision) intact.
        a.q("SAVEPOINT inbox_launch")
        try:
            run = a.event_start(mid,agent,sender)
            a.q("""UPDATE inbox_events SET status='started',started=?,mission=?,reason=NULL WHERE mid=?""",
                now,run,mid)
        except HTTPException as error:
            a.q("ROLLBACK TO inbox_launch")
            if error.code==403:
                hold("permission")
            elif error.code in (409,429,503,507):
                hold("capacity",now+60)
            else:
                hold("invalid")
        finally:
            a.q("RELEASE inbox_launch")
