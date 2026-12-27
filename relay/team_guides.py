"""Owner-edited team guidance. Never changes device permissions or executes text."""
from hashlib import sha256
import secrets

from flask import abort, g

import collab

LIMIT = 8192
HISTORY = 20
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS team_guides(
        version INTEGER PRIMARY KEY, body TEXT NOT NULL, digest TEXT NOT NULL, published INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS guide_receipts(
        access_id INTEGER PRIMARY KEY, machine TEXT NOT NULL,
        synced INTEGER, synced_at INTEGER, issued INTEGER, issued_at INTEGER,
        accepted INTEGER, accepted_at INTEGER, channel TEXT)""",
    """CREATE TABLE IF NOT EXISTS guide_tasks(
        job INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        access_id INTEGER NOT NULL, machine TEXT NOT NULL, version INTEGER NOT NULL, challenge TEXT NOT NULL)""",
)


class TeamGuides:
    def __init__(self, query, one, many, now):
        self.query, self.one, self.many, self.now = query, one, many, now

    def exists(self, table="team_guides"):
        return self.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", table) is not None

    def current(self):
        if not self.exists():
            return None
        row = self.one("SELECT * FROM team_guides ORDER BY version DESC LIMIT 1")
        return dict(row) if row else None

    def publish(self, data):
        if set(data) != {"base", "body"} or type(data["base"]) is not int or not isinstance(data["body"], str):
            abort(400)
        body = data["body"].replace("\r\n", "\n").strip()
        try:
            collab.text(body, LIMIT, empty=True)
        except (ValueError, UnicodeError):
            abort(400)
        old = self.current()
        if data["base"] != (old["version"] if old else 0):
            abort(409)
        if body == (old["body"] if old else ""):
            abort(400)
        for sql in SCHEMA:
            self.query(sql)
        version = data["base"] + 1
        self.query("INSERT INTO team_guides VALUES(?,?,?,?)", version, body,
                   sha256(body.encode()).hexdigest(), self.now())
        self.query("DELETE FROM team_guides WHERE version<=?", version - HISTORY)
        return self.current()

    def overview(self):
        current = self.current()
        # A reinstalled or revoked connection cannot inherit a previous receipt.
        hw = self.exists("hardware")
        fields = "h.machine" if hw else "NULL machine"
        join = "LEFT JOIN hardware h ON h.access_id=a.id" if hw else ""
        rows = self.many(f"""SELECT a.id AS connection, a.device, a.seat, s.name, {fields}
                    FROM access a JOIN seats s ON s.id=a.seat {join}
                    WHERE a.owner=0 AND a.revoked IS NULL ORDER BY a.id""")
        receipts = {r["access_id"]: r for r in self.many("SELECT * FROM guide_receipts")} if current else {}
        for row in rows:
            receipt = receipts.get(row["connection"])
            machine = row.pop("machine") or ""
            if receipt and receipt["machine"] == machine:
                row.update({k:v for k,v in receipt.items() if k not in ("machine", "access_id")})
        history = self.many("SELECT version,published FROM team_guides ORDER BY version DESC") if current else []
        return dict(current=current, history=history, members=rows, limit=LIMIT)

    def receipt(self, connection, machine, version, kind, channel=None):
        # Only internal, fixed column names. A slow old job must not regress a newer receipt.
        assert kind in ("issued", "synced", "accepted")
        self.query("DELETE FROM guide_receipts WHERE access_id=? AND machine<>?", connection, machine)
        self.query("INSERT OR IGNORE INTO guide_receipts(access_id,machine) VALUES(?,?)", connection, machine)
        extra = ", channel=?" if channel else ""
        args = [channel] if channel else []
        self.query(f"""UPDATE guide_receipts SET {kind}=?, {kind}_at=?{extra}
                    WHERE access_id=? AND COALESCE({kind},0)<?""", version,self.now(),*args,connection,version)

    def confirm(self, data):
        if g.user["owner"] or not self.one("SELECT 1 FROM access WHERE id=? AND digest=?",g.user["id"],g.secret):
            abort(403)
        if (set(data) != {"version","digest","kind","machine"} or type(data["version"]) is not int
                or data["kind"] not in ("synced","accepted")):
            abort(400)
        current = self.current()
        hw = self.one("SELECT machine FROM hardware WHERE access_id=?",g.user["id"]) if self.exists("hardware") else None
        machine = hw["machine"] if hw else ""
        if (not current or data["version"] != current["version"] or data["digest"] != current["digest"]
                or data["machine"] != machine):
            abort(409)
        self.receipt(g.user["id"],machine,current["version"],data["kind"],
                     "mail" if data["kind"]=="accepted" else None)
        return dict(ok=True, version=current["version"])

    def attach(self, payload):
        current = self.current()
        if not current:
            return
        version = current["version"]
        challenge = f"[SL-{version}-{secrets.token_hex(6)}]"
        self.query("INSERT OR REPLACE INTO guide_tasks VALUES(?,?,?,?,?)",
                   payload["id"],g.user["id"],payload["machine"],version,challenge)
        self.receipt(g.user["id"],payload["machine"],version,"issued")
        # Existing workers pass this sibling field to Claude but validate the original
        # spec separately. Neither the file snapshot nor the coordinator's nonce changes.
        payload["request"]["team_rules"] = dict(version=version, body=current["body"],
            scope="Owner guidance for this task only. No additional tools, permissions or external actions. "
                  "An empty body clears previous team guidance. Follow higher-priority instructions.",
            receipt=f"If you have read this version, append the exact tag {challenge} at the end of "
                    "your JSON checks string after your verification notes. Do not put it in files.")

    def returned(self, job, answer):
        if not self.exists("guide_tasks"):
            return
        row = self.one("SELECT * FROM guide_tasks WHERE job=? AND access_id=? AND machine=?",
                       job["id"],g.user["id"],job["machine"])
        if not row:
            return
        tag = row["challenge"]
        if tag in answer["checks"]:
            answer["checks"] = answer["checks"].replace(tag,"").strip() or "Требуется проверка результата."
            self.receipt(g.user["id"],job["machine"],row["version"],"accepted","job")
        self.query("DELETE FROM guide_tasks WHERE job=?",job["id"])
