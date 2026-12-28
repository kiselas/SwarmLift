"""Receipt and work are independent. Never infer a human read from a machine job."""
from flask import abort, g


def ensure(query):
    query("""CREATE TABLE IF NOT EXISTS message_work(
          mid INTEGER PRIMARY KEY REFERENCES messages(id), batch INTEGER UNIQUE,
          started INTEGER, finished INTEGER, answered INTEGER, outcome TEXT)""")


def manual(query, one, mid, status, now):
    if status not in ("running", "done"):
        abort(400)
    ensure(query)
    if not query("UPDATE messages SET read=COALESCE(read,?) WHERE id=? AND recipient=?",
                 now, mid, g.me).rowcount:
        abort(404)
    query("INSERT OR IGNORE INTO message_work(mid) VALUES(?)",mid)
    event = one("SELECT * FROM message_work WHERE mid=?",mid)
    if event["batch"] or (status=="running" and event["finished"]):
        abort(409)
    if status=="running":
        query("UPDATE message_work SET started=COALESCE(started,?) WHERE mid=?",now,mid)
    else:
        query("UPDATE message_work SET finished=COALESCE(finished,?),outcome='done' WHERE mid=?",now,mid)


def reply(query, mid, now):
    ensure(query)
    query("UPDATE messages SET read=COALESCE(read,?) WHERE id=? AND recipient=?",now,mid,g.me)
    query("""INSERT INTO message_work(mid,answered) VALUES(?,?) ON CONFLICT(mid) DO UPDATE
          SET answered=COALESCE(answered,excluded.answered)""",mid,now)


def link(query, one, mid, target, batch, *, sender=None):
    ensure(query)
    if not one("""SELECT 1 FROM messages m JOIN access a ON a.seat=m.recipient
               WHERE m.id=? AND m.sender=? AND a.id=? AND a.revoked IS NULL""",
               mid,g.me if sender is None else sender,target):
        abort(403)
    if one("SELECT 1 FROM message_work WHERE mid=?",mid):
        abort(409)
    query("INSERT INTO message_work(mid,batch) VALUES(?,?)",mid,batch)


def batch_state(one, batch, now):
    counts = one("""SELECT COUNT(*) AS n,
        SUM(j.status='running' AND j.expires>?) AS live,
        SUM(j.status IN ('queued','running')) AS pending,
        SUM(j.status='interrupted') AS stopped, SUM(j.status='failed') AS failed,
        SUM(j.status='cancelled') AS cancelled
        FROM collaboration c JOIN jobs j ON j.id=c.job WHERE c.batch=?""",now,batch)
    for k, status in (("live","running"),("pending","queued"),("stopped","interrupted"),
                      ("failed","failed"),("cancelled","cancelled")):
        if counts[k]:
            return status
    return "done" if counts["n"] else "unknown"


def settle(query, one, batch, now):
    if one("SELECT 1 FROM message_work WHERE batch=?",batch):
        status = batch_state(one,batch,now)
        if status in ("done","failed","cancelled"):
            query("UPDATE message_work SET outcome=?,finished=? WHERE batch=?",status,now,batch)


def annotate(rows, agency, now):
    if not rows:
        return rows
    items = {m["id"]:m for m in rows}
    keys = list(items)
    marks = ",".join("?" for _ in keys)
    if agency.exists("intake"):
        for row in agency.many(f"SELECT mid,status FROM intake WHERE mid IN ({marks})",*keys):
            items[row["mid"]]["intake"] = row["status"]
    if agency.exists("message_work"):
        for event in agency.many(f"SELECT * FROM message_work WHERE mid IN ({marks})",*keys):
            status = event["outcome"]
            if not status and event["batch"]:
                status = batch_state(agency.one,event["batch"],now)
            if not status and event["started"]:
                status = "running"
            items[event["mid"]]["work"] = dict(status=status, started=event["started"],
                finished=event["finished"], answered=event["answered"],
                source="delegation" if event["batch"] else "recipient")
    if agency.exists("missions"):
        for run in agency.many(f"""SELECT m.id,m.status,m.finished,MIN(s.started) AS started,
                   MAX(s.status='running' AND j.status='running' AND j.expires>?) AS live
                   FROM missions m LEFT JOIN spans s ON s.run=m.id LEFT JOIN jobs j ON j.id=s.job
                   WHERE m.id IN ({marks}) GROUP BY m.id""",now,*keys):
            # Private inbox automation belongs to the owner, not to the external sender.
            if not g.user["owner"] and agency.control.inbound(run["id"]):
                continue
            status = run["status"]
            if status == "running":
                status = "running" if run["live"] else "queued"
            items[run["id"]]["work"] = dict(status=status,started=run["started"],
                                            finished=run["finished"],source="mission")
    return rows
