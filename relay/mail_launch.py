"""One text-only answer for an explicit request or an owner-approved intake rule."""
import secrets

from flask import abort

import collab
import mail_progress


TABLE = """CREATE TABLE IF NOT EXISTS mail_launches(
 mid INTEGER PRIMARY KEY REFERENCES messages(id), job INTEGER UNIQUE NOT NULL,
 coordinator INTEGER NOT NULL, fingerprint TEXT NOT NULL)"""


def find(one, exists, job):
    if exists("mail_launches"):
        return one("SELECT mid,coordinator FROM mail_launches WHERE job=?",job)


def signature(data, actor):
    if set(data) - {"to","subject","body","reply","nonce","target","machine","mode"}:
        abort(400)
    if (data.get("mode") not in ("review","analysis") or type(data.get("target")) is not int
            or not 0 < data["target"] < 2**53 or not isinstance(data.get("machine"),str)):
        abort(400)
    return collab.digest([actor,data["target"],data["machine"],data["mode"],data.get("reply")])


def receipt(row):
    return dict(id=row["mid"],job=row["job"],queued=True)


def schedule(query, one, enqueue, rows, mid, to, subject, body, data, actor, fingerprint, *, sender=None):
    target = data["target"]
    device = next((d for d in rows if d["connection"] == target and d["seat"] == to
                   and d["approved"] and d["machine"] == data["machine"]),None)
    if not device:
        abort(409)
    coordinator = device["specs"].get("telemetry",{}).get("coordinator")
    if actor and coordinator != actor:
        abort(403)
    if not coordinator:
        abort(409)
    # Only the new text is shared. Never include a quoted thread, tools or write permissions.
    mode = data["mode"]
    spec = dict(goal="Подготовь ответ по теме из запроса.",environment="text",
                criteria="Дай конкретный ответ автору. Отдели выводы от предположений. Укажи, что ещё проверить.",
                files={"request.txt":subject+"\n\n"+body},
                parts=[dict(mode=mode,write=[],task=(
                    "Рецензируй материал в request.txt. Укажи проблемы и предложи исправления."
                    if mode=="review" else "Проанализируй запрос в request.txt и ответь на вопросы автора."))])
    try:
        collab.validate(spec)
    except ValueError:
        abort(400)
    if (one("SELECT count(*) FROM jobs WHERE status IN ('queued','running')")[0]>=40
            or one("SELECT count(*) FROM collaboration WHERE sender<>0")[0]>=48):
        abort(429)
    # Owner jobs have sender=0 so an unrelated coordinator cannot download their snapshots.
    job = enqueue(actor,"mail."+str(mid),"collaborate",mode,2,False)
    query("INSERT INTO job_routes(job,destinations) VALUES(?,?)",job,
          collab.encode({str(target):device["machine"]}))
    query("""INSERT INTO collaboration(job,batch,target,installation,sender,fingerprint,request)
          VALUES(?,?,?,?,?,?,?)""",job,job,target,device["machine"],actor,
          fingerprint,collab.encode(collab.packet(spec,0)))
    query(TABLE)
    query("INSERT INTO mail_launches VALUES(?,?,?,?)",mid,job,coordinator,fingerprint)
    mail_progress.link(query,one,mid,target,job,sender=sender)
    return device,dict(id=job,kind="collaborate",source=mode)


def respond(query,one,launch,answer,stamp):
    msg = one("SELECT sender,recipient,subject,thread FROM messages WHERE id=?",launch["mid"])
    body = f"Ответ исполнителя на письмо №{launch['mid']}\n\n{answer['summary']}\n\nЧто проверить\n{answer['checks']}"
    query("""INSERT INTO messages(sender,recipient,subject,body,thread,sent,nonce)
          VALUES(?,?,?,?,?,?,?)""",msg["recipient"],msg["sender"],msg["subject"],body,msg["thread"],
          stamp,secrets.token_hex(24))
    query("UPDATE message_work SET answered=? WHERE mid=?",stamp,launch["mid"])
