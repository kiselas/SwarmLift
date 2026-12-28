"""SwarmLift Relay. Run as a single small Waitress process."""
import hashlib
import http.client
import shutil
import uuid
from contextlib import ExitStack, closing
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path
from threading import Lock

from flask import Flask, abort, g, has_request_context, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from capabilities import AGENTS, TOOLS, gaps
import control, events, insights
import dispatcher
import mail_progress
import mail_launch
from team_guides import TeamGuides
from fleet import KINDS

ROOT = Path(__file__).resolve().parent
PREFIX = "/agents"
API = PREFIX + "/api"
DB = Path(os.environ.get("MAIL_DB", ROOT / ".work" / "mail.sqlite"))
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 65536
app.json.ensure_ascii = False
HARDWARE_SCHEMA = """
CREATE TABLE IF NOT EXISTS hardware(
 access_id INTEGER PRIMARY KEY REFERENCES access(id),
 machine TEXT NOT NULL, specs TEXT NOT NULL, updated INTEGER NOT NULL);
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS seats(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, slug TEXT UNIQUE NOT NULL,
 title TEXT NOT NULL, parent INTEGER REFERENCES seats(id));
CREATE TABLE IF NOT EXISTS access(
 id INTEGER PRIMARY KEY, seat INTEGER NOT NULL REFERENCES seats(id),
 device TEXT NOT NULL, digest TEXT NOT NULL UNIQUE,
 owner INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL,
 seen INTEGER, revoked INTEGER);
CREATE TABLE IF NOT EXISTS tickets(
 digest TEXT PRIMARY KEY, access_id INTEGER NOT NULL REFERENCES access(id),
 expires INTEGER NOT NULL, redeemed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS applications(
 id INTEGER PRIMARY KEY, digest TEXT UNIQUE NOT NULL, expires INTEGER NOT NULL,
 status TEXT NOT NULL, device TEXT, names TEXT, code TEXT, plan TEXT, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY, sender INTEGER NOT NULL REFERENCES seats(id),
 recipient INTEGER NOT NULL REFERENCES seats(id), subject TEXT NOT NULL, body TEXT NOT NULL,
 thread INTEGER REFERENCES messages(id), sent INTEGER NOT NULL, read INTEGER,
 nonce TEXT NOT NULL, UNIQUE(sender, nonce));
CREATE INDEX IF NOT EXISTS inbox ON messages(recipient,id);
CREATE INDEX IF NOT EXISTS sent ON messages(sender,id);
CREATE INDEX IF NOT EXISTS threads ON messages(thread,id);
""" + HARDWARE_SCHEMA


def now():
    return int(time.time())


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def key():
    scope = g.get("scope") if has_request_context() else None
    return "sl_" + (scope + "_" if scope else "") + secrets.token_urlsafe(32)


def connect(path=None):
    db = sqlite3.connect(path or DB, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA max_page_count=2048" if path and path != DB else "PRAGMA max_page_count=16384")
    return db


def initialize():
    """Only consumes precomputed digests via stdin. Never prints credentials."""
    data = json.load(sys.stdin)
    values = [data[k] for k in ("owner", "codex")]
    if len(set(values)) != 2 or not all(re.fullmatch("[a-f0-9]{64}", v) for v in values):
        raise SystemExit("Expected two different SHA-256 digests")
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = connect()
    db.executescript(SCHEMA)
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM seats").fetchone():
        raise SystemExit("Already initialized")
    for name in ("Kisel" if PORTAL_ENABLED else "Owner", "Codex", "Claude"):
        db.execute("INSERT INTO seats(name,slug,title) VALUES(?,?,?)",
                   (name, name.casefold(), "Участник"))
    for seat, value in enumerate(values, 1):
        db.execute("INSERT INTO access(seat,device,digest,owner,created) VALUES(?,?,?,?,?)",
                   (seat, "Ноутбук 1", value, int(seat == 1), now()))
    db.commit()
    db.close()


def query(sql, *args):
    return g.db.execute(sql, args)


def one(sql, *args):
    return query(sql, *args).fetchone()


def many(sql, *args):
    return [dict(row) for row in query(sql, *args)]


def field(value, limit=48, multiline=False):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        abort(400)
    value = value.strip()
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", value):
        abort(400)
    if not multiline and not value.isprintable():
        abort(400)
    return value


def number(value):
    if type(value) is not int or not 0 < value < 2**53:
        abort(400)
    return value


def seat(value):
    if not one("SELECT 1 FROM seats WHERE id=?", number(value)):
        abort(404)
    return value


def admin():
    if not g.user["owner"]:
        abort(403)


# All clients may share the TLS proxy address. Limit misses globally, but never
# let unauthenticated guesses lock out a valid key. Cap writes per connection.
lock = Lock()
limits = {}


def throttle(bucket, limit):
    minute = now() // 60
    with lock:
        window, count = limits.get(bucket, (minute, 0))
        count = count + 1 if window == minute else 1
        if len(limits) >= 1024 and bucket not in limits:
            for stale in [k for k, (window, _) in limits.items() if window != minute]:
                del limits[stale]
        limits[bucket] = minute, count
    if count > limit:
        abort(429)


def denied():
    throttle("unknown", 40)
    abort(401)


# Browser owners prove their current portal session on every request. Never
# trust an account ID, role, email or database path supplied by a client.
workspace_lock = Lock()
ORIGIN = "https://kisel-it.ru"
PORTAL_ENABLED = (ROOT / "kisel-portal.enabled").is_file()


def portal_identity():
    if not PORTAL_ENABLED:
        abort(403)
    if request.method == "POST" and request.headers.get("Origin") != ORIGIN:
        abort(403)
    session = request.cookies.get("session", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", session):
        abort(401)
    try:
        with closing(http.client.HTTPConnection("backend", 8000, timeout=3)) as upstream:
            upstream.request("GET", "/api/me", headers={"Cookie": "session=" + session})
            response = upstream.getresponse()
            if response.status in (401, 403):
                abort(401)
            if response.status != 200:
                abort(503)
            user = json.loads(response.read(16384))
            subject = str(uuid.UUID(user["id"]))
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError):
        abort(503)
    label = user.get("email") or user.get("display_name") or subject
    return digest("kisel-it/agent-mail/v1/" + subject)[:32], label


def team_file(scope):
    return DB.parent / ("team_" + scope + ".sqlite")


def binding():
    return DB.parent / "owner.scope"


def check_space():
    if shutil.disk_usage(DB.parent).free < 1024**3:
        abort(507)


def workspace(scope, create):
    with workspace_lock:
        if binding().is_file() and binding().read_text() == scope:
            return DB, ""
        path = team_file(scope)
        if not path.is_file():
            if not create:
                abort(401)
            check_space()
            temp = path.with_suffix(".new")
            temp.unlink(missing_ok=True)
            with closing(connect(temp)) as db:
                db.executescript(SCHEMA)
                db.executemany("INSERT INTO seats(name,slug,title) VALUES(?,?,?)",
                               [(s, s.casefold(), "Участник") for s in ("Владелец", "Codex", "Claude")])
            temp.replace(path)
        return path, scope


def portal_login():
    if request.endpoint in ("exchange", "ticket", "apply", "claim", "status", "link_owner"):
        abort(403)
    scope, _ = portal_identity()
    create = request.endpoint == "enter"
    # A tab opened as A must never operate on B after a portal account change.
    if not create and request.headers.get("X-Mail-Scope") != scope:
        abort(401)
    g.portal = scope
    path, g.scope = workspace(scope, create)
    g.user = dict(id=0, seat=1, owner=True, device="Kisel IT", seen=None)
    g.me = 1
    return path


@app.before_request
def authenticate():
    if not request.path.startswith(API + "/"):
        return
    if request.method not in ("GET", "POST"):
        abort(405)
    if request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)
    auth = request.headers.get("Authorization", "")
    g.data = {}
    if request.method == "POST":
        if not request.is_json:
            abort(415)
        g.data = request.get_json()
        if not isinstance(g.data, dict):
            abort(400)
    if auth == "Portal":
        path = portal_login()
    else:
        match = re.fullmatch(r"Bearer sl_(?:([a-f0-9]{32})_)?[a-zA-Z0-9_-]{43}", auth)
        if not match or request.endpoint == "enter":
            denied()
        g.scope = match[1] or ""
        path = team_file(g.scope) if g.scope else DB
        g.secret = digest(auth[7:])
    if not path.is_file():
        denied()
    if request.method == "POST" and request.endpoint in ("hardware", "send", "invite", "attach", "apply", "claim", "ticket",
                                                         "run_existing", "intake_rule", "attention_decision", "reroute",
                                                         "device_policy", "job_create", "job_pull", "delegate", "publish_guide", "edit_device", "experts", "save_agent", "event_rule", "event_decision", "rate_mission", "set_policy", "approve", "job_update"):
        check_space()
    g.db = connect(path)
    g.db.execute("BEGIN IMMEDIATE" if request.method == "POST" else "BEGIN")
    if g.get("portal"):
        # A concurrent owner link may have replaced an unused portal team
        # while this request was waiting to begin its transaction.
        if g.scope and binding().is_file() and binding().read_text() == g.scope:
            abort(401)
        if request.method == "POST":
            throttle((g.portal, 0), 100)
        return
    if request.path == API + "/exchange":
        return
    if request.path in (API + "/apply", API + "/status", API + "/claim"):
        g.application = one("SELECT * FROM applications WHERE digest=? AND expires>?", g.secret, now())
        if not g.application:
            denied()
        return
    g.user = one("SELECT id,seat,owner,device,seen FROM access WHERE digest=? AND revoked IS NULL", g.secret)
    if not g.user:
        g.user = one("SELECT a.id,a.seat,a.owner,a.device,a.seen FROM tickets t "
                     "JOIN access a ON t.access_id=a.id WHERE t.digest=? AND t.redeemed=1 "
                     "AND t.expires>? AND a.revoked IS NULL", g.secret, now())
        if not g.user:
            denied()
        if request.path == API + "/ticket":
            abort(403)
    if request.method == "POST":
        throttle((g.scope, g.user["id"]), 100)
    g.me = g.user["seat"]


@app.after_request
def finalize(response):
    db = g.get("db")
    if db is not None:
        if response.status_code < 400:
            db.commit()
            if "user" in g and not g.get("portal") and (g.user["seen"] or 0) < now() - 60:
                db.execute("UPDATE access SET seen=? WHERE id=? AND (seen IS NULL OR seen<?)",
                           (now(), g.user["id"], now()-60))
        else:
            db.rollback()
    response.headers.update({
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                   "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                                   "base-uri 'none'; form-action 'none'",
        "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cross-Origin-Opener-Policy": "same-origin",
    })
    return response


@app.teardown_request
def close(_error):
    if "db" in g:
        g.db.close()


@app.errorhandler(sqlite3.OperationalError)
def database_error(exc):
    status = 507 if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL else 503
    return jsonify(error=status), status


@app.errorhandler(HTTPException)
def error(exc):
    return jsonify(error=exc.code), exc.code


@app.get(PREFIX + "/")
def home():
    return send_from_directory(ROOT / "static", "index.html")


@app.get(PREFIX + "/<name>")
def asset(name):
    if name in ("agent.py", "chat.zip"):
        return send_from_directory(ROOT, name, mimetype="application/octet-stream", as_attachment=True)
    if name not in ("mail.js", "mail.css", "mark.svg", "control.js", "control.css",
                    "events.js", "events.css", "insights.js", "insights.css", "sessions.js", "sessions.css",
                    "attention.js", "attention.css"):
        abort(404)
    return send_from_directory(ROOT / "static", name)


@app.post(API + "/workspace")
def enter():
    return dict(scope=g.portal)


@app.post(API + "/link-owner")
def link_owner():
    # One-time migration of the original standalone deployment. Only the
    # original owner can opt in. Never merge two active workspaces.
    admin()
    if g.scope:
        abort(403)
    scope, label = portal_identity()
    if "confirm" in g.data and g.data["confirm"] != scope:
        abort(403)
    with workspace_lock, ExitStack() as stack:
        if binding().exists():
            abort(409)
        path = team_file(scope)
        if path.exists():
            # Opening the portal once should not prevent linking. Reserve
            # the unused DB against writes until the binding is published.
            other = stack.enter_context(closing(connect(path)))
            other.execute("BEGIN IMMEDIATE")
            if any(other.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                   for table in ("access", "applications", "messages")):
                abort(409)
            seats = other.execute("SELECT name,title,parent FROM seats ORDER BY id")
            if [tuple(row) for row in seats] != [(name, "Участник", None)
                                                for name in ("Владелец", "Codex", "Claude")]:
                abort(409)
        if "confirm" not in g.data:
            return dict(scope=scope, label=label)
        check_space()
        temp = binding().with_suffix(".tmp")
        temp.write_text(scope)
        temp.replace(binding())
    return dict(ok=True)


def devices():
    # Older databases acquire the table on the first device declaration.
    known = one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hardware'")
    details = "h.machine,h.specs,h.updated" if known else "NULL machine,NULL specs,NULL updated"
    join = "LEFT JOIN hardware h ON h.access_id=a.id" if known else ""
    rows = many(f"SELECT a.id AS connection,a.seat,a.device,a.seen,{details} FROM access a {join} "
                "WHERE a.owner=0 AND a.revoked IS NULL ORDER BY a.id")
    profiles = {}
    if one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_profiles'"):
        profiles = {p["access_id"]: p for p in many("SELECT * FROM device_profiles")}
    for row in rows:
        if row["specs"]:
            row["specs"] = json.loads(row["specs"])
            report = row["specs"].get("telemetry")
            if report:
                age = now() - row["updated"]
                report["fresh"] = 0 <= age < 180
                report["gaps"] = gaps(report["tools"])
                report["history"] = [p for p in report["history"] if 0 <= now() - p[0] < 900]
                if not report["fresh"]:
                    report.pop("load", None)
        profile = profiles.get(row["connection"])
        overrides = json.loads(profile["overrides"]) if profile else {}
        if g.user["owner"] or row["connection"] == g.user["id"]:
            row["profile"] = dict(revision=profile["revision"] if profile else 0,
                                  overrides=overrides,
                                  detected={k:v for k,v in (row["specs"] or {}).items() if k != "telemetry"})
        if overrides:
            row["specs"] = {"gpus": [], **(row["specs"] or {}), **overrides}
    return rows


def telemetry(raw, machine, stamp):
    if not isinstance(raw, dict) or set(raw) - {"offers", "repo", "disk","coordinator","claude_ready","provider"} != {"agents", "tools", "load"}:
        abort(400)
    coordinator = raw.get("coordinator", 0)
    claude_ready = raw.get("claude_ready", False)
    if type(coordinator) is not int or not 0 <= coordinator < 2**53 or type(claude_ready) is not bool:
        abort(400)
    offers = raw.get("offers", [])
    repo = raw.get("repo", "")
    disk = raw.get("disk", False)
    if (not isinstance(offers, list) or len(offers)>len(KINDS) or any(k not in KINDS for k in offers)
            or type(disk) is not bool or not isinstance(repo, str)
            or (repo and not re.fullmatch(dispatcher.REPO, repo))):
        abort(400)
    agents, tools, load = raw["agents"], raw["tools"], raw["load"]
    if (not isinstance(agents, list) or len(agents) > len(AGENTS)
            or any(a not in AGENTS for a in agents) or len(set(agents)) != len(agents)):
        abort(400)
    if (not isinstance(tools, dict) or set(tools) - set(TOOLS)
            or any(not isinstance(v, str) or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}", v)
                   for v in tools.values())):
        abort(400)
    required = {"cpu_pct", "ram_pct", "ram_free_mib", "disk_free_mib"}
    if (not isinstance(load, dict) or not required.issubset(load)
            or set(load) - required - {"gpu_pct", "battery_pct", "plugged", "power", "idle_min", "session"}):
        abort(400)
    for k, v in load.items():
        if k == "session":
            if v not in ("open", "locked", "unknown"):
                abort(400)
        elif k == "power":
            if v not in ("ac", "battery", "unknown"):
                abort(400)
        elif k == "idle_min":
            if type(v) is not int or not 0 <= v <= 1440:
                abort(400)
        elif k == "plugged":
            if type(v) is not bool:
                abort(400)
        elif type(v) is not int or not 0 <= v <= (2**40 if k.endswith("_mib") else 100):
            abort(400)
    # Keep one sample per minute and never combine different keys or installations.
    old = one("SELECT specs FROM hardware WHERE access_id=? AND machine=?", g.user["id"], machine)
    history = json.loads(old["specs"]).get("telemetry", {}).get("history", []) if old else []
    history = [p for p in history if 0 <= stamp - p[0] < 900 and p[0] // 60 < stamp // 60]
    history.append([stamp, load["cpu_pct"], load.get("gpu_pct")])
    return dict(agents=agents, tools=tools, load=load, history=history[-15:],
                offers=offers, repo=repo, disk=disk, coordinator=coordinator, claude_ready=claude_ready,
                **({"provider":control.provider(raw["provider"])} if "provider" in raw else {}))


def hardware_fields(raw, *, partial=False):
    if not isinstance(raw, dict) or set(raw) - {"os", "arch", "cpu", "cores", "threads", "ram_mib", "gpus"}:
        abort(400)
    specs = {}
    if not partial or "os" in raw:
        specs["os"] = field(raw.get("os"), 64)
    for k in ("arch", "cpu"):
        if k in raw:
            specs[k] = field(raw[k], 128)
    for k, maximum in (("cores", 65536), ("threads", 65536), ("ram_mib", 2**30)):
        if k in raw:
            specs[k] = number(raw[k])
            if specs[k] > maximum:
                abort(400)
    if not partial or "gpus" in raw:
        cards = raw.get("gpus", [])
        if not isinstance(cards, list) or len(cards) > 16:
            abort(400)
        specs["gpus"] = [field(card, 128) for card in cards]
    return specs


@app.post(API + "/device-profile")
def edit_device():
    data = g.data
    if set(data) != {"connection", "machine", "revision", "device", "overrides"}:
        abort(400)
    connection = number(data["connection"])
    if not g.user["owner"] and g.user["id"] != connection:
        abort(403)
    name = field(data["device"])
    values = hardware_fields(data["overrides"], partial=True)
    target = next((r for r in devices() if r["connection"] == connection), None)
    if not target:
        abort(404)
    if (type(data["revision"]) is not int or data["revision"] != target["profile"]["revision"]
            or data["machine"] != target["machine"]):
        abort(409)
    # Metadata is never used for identity or capacity decisions. Keep incoming reports intact.
    revision = data["revision"] + 1
    query("""CREATE TABLE IF NOT EXISTS device_profiles(
          access_id INTEGER PRIMARY KEY REFERENCES access(id),
          revision INTEGER NOT NULL, overrides TEXT NOT NULL)""")
    query("UPDATE access SET device=? WHERE id=?", name, connection)
    query("""INSERT INTO device_profiles VALUES(?,?,?)
          ON CONFLICT(access_id) DO UPDATE SET revision=excluded.revision, overrides=excluded.overrides""",
          connection, revision, json.dumps(values, ensure_ascii=False))
    return dict(ok=True, revision=revision)


@app.post(API + "/hardware")
def hardware():
    # Binding comes exclusively from the persistent device credential.
    if g.user["owner"] or not one("SELECT 1 FROM access WHERE id=? AND digest=?",
                                  g.user["id"], g.secret):
        abort(403)
    machine = field(g.data.get("machine"), 32)
    if not re.fullmatch("[a-f0-9]{32}", machine) or set(g.data) - {"telemetry"} != {"machine", "specs"}:
        abort(400)
    specs = hardware_fields(g.data["specs"])
    query(HARDWARE_SCHEMA)
    previous = one("SELECT machine FROM hardware WHERE access_id=?", g.user["id"])
    if (previous and previous["machine"] != machine
            and one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_profiles'")):
        query("UPDATE device_profiles SET revision=revision+1, overrides='{}' WHERE access_id=?", g.user["id"])
    stamp = now()
    if "telemetry" in g.data:
        specs["telemetry"] = telemetry(g.data["telemetry"], machine, stamp)
    encoded = json.dumps(specs, ensure_ascii=False, sort_keys=True)
    query("INSERT INTO hardware(access_id,machine,specs,updated) VALUES(?,?,?,?) "
          "ON CONFLICT(access_id) DO UPDATE SET machine=excluded.machine,"
          "specs=excluded.specs,updated=excluded.updated", g.user["id"], machine, encoded, stamp)
    report = specs.get("telemetry")
    updates = {}
    guide = guides.current()
    if guide:
        updates["team_rules"] = guide
    mail_events.tick()
    if report and "collaborate" in report["offers"]:
        agency.attention.tick(machine,report)
    if report and report["offers"]:
        # This is only a hint. /job-pull still checks permissions and reserves atomically.
        return dict(ok=True, pull=queue_hint(machine, report), **updates)
    return dict(ok=True, **updates)


guides = TeamGuides(query, one, many, lambda: now())
fleet_overview, queue_hint, agency, launch_letter = dispatcher.mount(app, API, query, one, many, devices, admin, number, lambda: now(), guides, field)
mail_events = events.mount(app,API,agency)
insights.mount(app,API,agency)


@app.get(API + "/team-rules")
def team_rules():
    result = guides.overview() if g.user["owner"] else dict(current=guides.current())
    result["unread"] = one("SELECT count(*) FROM messages WHERE recipient=? AND read IS NULL", g.me)[0]
    return result


@app.get(API + "/team-rules/<int:version>")
def guide_history(version):
    admin()
    if version >= 2**53 or not guides.exists():
        abort(404)
    row = one("SELECT * FROM team_guides WHERE version=?", version)
    if not row:
        abort(404)
    return dict(row)


@app.post(API + "/team-rules")
def publish_guide():
    admin()
    return guides.publish(g.data)


@app.post(API + "/team-rules/confirm")
def confirm_guide():
    return guides.confirm(g.data)


def with_guide(result):
    if not g.user["owner"]:
        item = guides.current()
        if item:
            result["team_rules"] = item
    return result


@app.get(API + "/state")
def state():
    if request.args.get("view") == "pulse":
        rows = devices()
        fleet = fleet_overview(rows, pulse=True)
        for row in rows:
            specs = row["specs"] or {}
            report = specs.get("telemetry")
            row["specs"] = {"telemetry": {k: report[k] for k in ("fresh", "load", "claude_ready", "coordinator")
                                          if k in report}} if report else {}
            row["policy"] = {k: row["policy"][k] for k in ("role", "paused")}
            row.pop("revision", None)
            row.pop("profile", None)
        return dict(server_time=now(), devices=rows, fleet=dict(paused=fleet["paused"], jobs=fleet["jobs"]),
                    seats=many("SELECT id,name FROM seats ORDER BY id"))
    result = dict(me=g.me, owner=bool(g.user["owner"]), device=g.user["device"],
                  seats=many("SELECT id,name,title,parent FROM seats ORDER BY id"),
                  unread=one("SELECT count(*) FROM messages WHERE recipient=? AND read IS NULL", g.me)[0])
    if request.args.get("view") != "mail":
        result["devices"] = devices()
        result["fleet"] = fleet_overview(result["devices"])
        result["auto_intake"] = agency.attention.automatic_targets()
    managed = agency.ids()
    for person in result["seats"]:
        if person["id"] in managed:
            person["managed"] = True
    result["server_time"] = now()
    if request.args.get("view") != "mail":
        with_guide(result)
    if g.user["owner"]:
        result["canLink"] = PORTAL_ENABLED and not g.scope and not g.get("portal") and not binding().exists()
        result["access"] = many("SELECT id,seat,device,owner,created,seen FROM access "
                                "WHERE revoked IS NULL ORDER BY id DESC")
        result["applications"] = many("SELECT id,status,device,names,code,expires FROM applications "
                                      "WHERE expires>? AND status IN ('invite','pending','approved') "
                                      "ORDER BY id DESC", now())
        for item in result["applications"]:
            item["names"] = json.loads(item["names"] or "[]")
    return result


@app.post(API + "/ticket")
def ticket():
    query("DELETE FROM tickets WHERE expires<=?", now())
    secret = key()
    query("INSERT INTO tickets(digest,access_id,expires) VALUES(?,?,?)",
          digest(secret), g.user["id"], now()+60)
    return dict(token=secret)


@app.post(API + "/logout")
def logout():
    if not g.get("portal"):
        query("DELETE FROM tickets WHERE digest=? AND redeemed=1", g.secret)
    return dict(ok=True)


@app.post(API + "/exchange")
def exchange():
    secret = key()
    if not query("UPDATE tickets SET digest=?,expires=?,redeemed=1 WHERE digest=? AND expires>? "
                 "AND redeemed=0 AND access_id IN (SELECT id FROM access WHERE revoked IS NULL)",
                 digest(secret), now()+28800, g.secret, now()).rowcount:
        denied()
    return dict(token=secret)


@app.post(API + "/invite")
def invite():
    admin()
    query("DELETE FROM applications WHERE expires<=?", now())
    secret = key()
    expiry = now() + 1800
    query("INSERT INTO applications(digest,status,expires,created) VALUES(?,?,?,?)",
          digest(secret), "invite", expiry, now())
    return dict(token=secret, expires=expiry)


@app.post(API + "/apply")
def apply():
    if g.application["status"] != "invite":
        abort(409)
    device = field(g.data.get("device"))
    names = g.data.get("names")
    if not isinstance(names, list) or not 1 <= len(names) <= 8:
        abort(400)
    names = [field(n, 32) for n in names]
    if len({n.casefold() for n in names}) != len(names):
        abort(400)
    secret, code = key(), secrets.token_hex(4).upper()
    query("UPDATE applications SET status='pending',device=?,names=?,code=?,digest=?,expires=? WHERE id=?",
          device, json.dumps(names), code, digest(secret), now()+86400, g.application["id"])
    return dict(token=secret, code=code)


@app.get(API + "/status")
def status():
    item = g.application
    return dict(status=item["status"], code=item["code"], expires=item["expires"])


def validate_plan(plan, count):
    if not isinstance(plan, list) or len(plan) != count or not 1 <= count <= 8:
        abort(400)
    clean, used = [], set()
    for entry in plan:
        if not isinstance(entry, dict):
            abort(400)
        if entry.get("seat"):
            sid = seat(entry["seat"])
            # Human mailbox is never available to agents.
            if sid == 1 or agency.managed(sid):
                abort(403)
            slug = one("SELECT slug FROM seats WHERE id=?", sid)[0]
            clean.append(dict(seat=sid))
        else:
            name = field(entry.get("name"), 32)
            slug = name.casefold()
            if one("SELECT 1 FROM seats WHERE slug=?", slug):
                abort(409)
            parent = entry.get("parent")
            clean.append(dict(name=name, title=field(entry.get("title")), parent=seat(parent) if parent else None))
        if slug in used:
            abort(409)
        used.add(slug)
    return clean


@app.post(API + "/decide")
def decide():
    admin()
    item = one("SELECT * FROM applications WHERE id=? AND expires>?", number(g.data.get("id")), now())
    if not item or item["status"] not in ("invite", "pending", "approved"):
        abort(409)
    action = g.data.get("action")
    if action == "reject":
        query("UPDATE applications SET status='rejected',plan=NULL WHERE id=?", item["id"])
    elif action == "approve" and item["status"] == "pending":
        plan = validate_plan(g.data.get("plan"), len(json.loads(item["names"])))
        query("UPDATE applications SET status='approved',plan=? WHERE id=?",
              json.dumps(plan), item["id"])
    else:
        abort(400)
    return dict(ok=True)


def issue(device, plan):
    result = []
    for entry in plan:
        sid = entry.get("seat")
        if not sid:
            sid = query("INSERT INTO seats(name,slug,title,parent) VALUES(?,?,?,?)",
                        entry["name"], entry["name"].casefold(), entry["title"], entry["parent"]).lastrowid
        token = key()
        query("INSERT INTO access(seat,device,digest,created) VALUES(?,?,?,?)",
              sid, device, digest(token), now())
        result.append(dict(id=sid, name=one("SELECT name FROM seats WHERE id=?", sid)[0], token=token))
    return dict(profiles=result)


@app.post(API + "/claim")
def claim():
    item = g.application
    if item["status"] != "approved":
        abort(409)
    plan = json.loads(item["plan"])
    result = issue(item["device"], validate_plan(plan, len(plan)))
    query("DELETE FROM applications WHERE id=?", item["id"])
    return result


@app.post(API + "/connect")
def attach():
    admin()
    return issue(field(g.data.get("device")), validate_plan([g.data.get("entry")], 1))


@app.post(API + "/revoke")
def revoke():
    admin()
    if not query("UPDATE access SET revoked=? WHERE id=? AND owner=0 AND revoked IS NULL",
                 now(), number(g.data.get("id"))).rowcount:
        abort(409)
    if one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hardware'"):
        query("DELETE FROM hardware WHERE access_id=?", g.data["id"])
    if one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_rules'"):
        query("DELETE FROM device_rules WHERE access_id=?", g.data["id"])
        query("UPDATE jobs SET status='interrupted',lease=NULL WHERE status='running' AND worker=?", g.data["id"])
        query("UPDATE jobs SET status='cancelled',lease=NULL WHERE status IN ('queued','running') AND creator=?", g.data["id"])
    return dict(ok=True)


@app.post(API + "/seat")
def edit_seat():
    admin()
    sid = seat(g.data.get("id"))
    if agency.managed(sid):
        abort(403)
    parent = g.data.get("parent")
    if parent is not None:
        cursor = seat(parent)
        while cursor:
            if cursor == sid:
                abort(409)
            cursor = one("SELECT parent FROM seats WHERE id=?", cursor)[0]
    name = field(g.data.get("name"), 32)
    if one("SELECT 1 FROM seats WHERE slug=? AND id<>?", name.casefold(), sid):
        abort(409)
    query("UPDATE seats SET name=?,slug=?,title=?,parent=? WHERE id=?",
          name, name.casefold(), field(g.data.get("title")), parent, sid)
    agency.attention.hierarchy_changed(sid)
    return dict(ok=True)


def cursor_arg(name, default):
    raw = request.args.get(name, str(default))
    if not re.fullmatch("[0-9]{1,15}", raw):
        abort(400)
    return int(raw)


@app.get(API + "/mail-log")
def mail_log():
    admin()
    before = cursor_arg("before",999999999999999)
    rows = many("""SELECT m.id,m.sender,m.recipient,m.sent,m.read,s.name AS author,r.name AS peer
                   FROM messages m JOIN seats s ON s.id=m.sender JOIN seats r ON r.id=m.recipient
                   WHERE m.id<? ORDER BY m.id DESC LIMIT 41""",before)
    return dict(messages=mail_progress.annotate(rows[:40],agency,now()),more=len(rows)>40)


@app.get(API + "/messages")
def messages():
    box = request.args.get("box", "inbox")
    column = {"inbox": "recipient", "sent": "sender"}.get(box)
    if not column:
        abort(400)
    after = "after" in request.args
    op, order = (">", "ASC") if after else ("<", "DESC")
    cursor = cursor_arg("after", 0) if after else cursor_arg("before", 999999999999999)
    unread = "AND read IS NULL" if request.args.get("unread") == "1" else ""
    fields = "id" if request.args.get("fields") == "id" else "*"
    rows = many(f"SELECT {fields} FROM messages WHERE {column}=? AND id{op}? {unread} ORDER BY id {order} LIMIT 41",
                g.me, cursor)
    result = dict(messages=rows[:40], more=len(rows)>40)
    if fields == "*":
        mail_progress.annotate(result["messages"],agency,now())
    return with_guide(result) if fields=="*" else result


def accessible(mid):
    result = one("SELECT * FROM messages WHERE id=? AND (sender=? OR recipient=?)",
                 number(mid), g.me, g.me)
    if not result:
        abort(404)
    return result


@app.get(API + "/messages/<int:mid>")
def thread(mid):
    root = accessible(mid)["thread"]
    before = cursor_arg("before", 999999999999999)
    rows = many("SELECT * FROM messages WHERE thread=? AND (sender=? OR recipient=?) "
                "AND id<? ORDER BY id DESC LIMIT 41", root, g.me, g.me, before)
    return with_guide(dict(messages=mail_progress.annotate(rows[:40][::-1],agency,now()), more=len(rows)>40))


@app.post(API + "/message-work")
def message_work():
    mail_progress.manual(query, one, number(g.data.get("id")), g.data.get("status"), now())
    return dict(ok=True)


@app.post(API + "/read")
def read():
    mid = number(g.data.get("id"))
    if not query("UPDATE messages SET read=coalesce(read,?) WHERE id=? AND recipient=?", now(), mid, g.me).rowcount:
        abort(404)
    return dict(ok=True)


@app.post(API + "/messages")
@app.post(API + "/messages/run")
def send():
    to = seat(g.data.get("to"))
    launch = request.path == API + "/messages/run"
    if not launch and set(g.data).intersection(("target","mode","machine")):
        abort(400)
    actor = 0 if g.user["owner"] else g.user["id"]
    fingerprint = mail_launch.signature(g.data,actor) if launch else None
    assignment = g.data.get("assignment",False)
    skip = g.data.get("skip_intake",False)
    if type(assignment) is not bool or type(skip) is not bool:
        abort(400)
    if assignment and (not g.user["owner"] or not agency.managed(to)):
        abort(403)
    if to == g.me:
        abort(400)
    nonce = field(g.data.get("nonce"), 90)
    body = field(g.data.get("body"), 12000, True)
    parent = g.data.get("reply")
    root = None
    if parent is not None:
        prev = accessible(parent)
        if {to, g.me} != {prev["sender"], prev["recipient"]}:
            abort(403)
        root, subject = prev["thread"], prev["subject"]
    else:
        subject = field(g.data.get("subject"), 140)
    saved = one("SELECT * FROM messages WHERE sender=? AND nonce=?", g.me, nonce)
    if saved:
        if (saved["recipient"], saved["subject"], saved["body"], saved["thread"]) != (
                to, subject, body, root or saved["id"]):
            abort(409)
        previous = bool(agency.exists("missions") and one("SELECT 1 FROM missions WHERE id=?",saved["id"]))
        if (previous and not agency.control.inbound(saved["id"]) and not agency.attention.promoted_mission(saved["id"])) != assignment:
            abort(409)
        earlier = agency.exists("mail_launches") and one("SELECT * FROM mail_launches WHERE mid=?", saved["id"])
        if earlier and not agency.attention.promoted(saved["id"]):
            if earlier["fingerprint"] != fingerprint:
                abort(409)
            return mail_launch.receipt(earlier)
        if launch:
            abort(409)
        return dict(id=saved["id"])
    mid = query("INSERT INTO messages(sender,recipient,subject,body,thread,sent,nonce) "
                "VALUES(?,?,?,?,?,?,?)", g.me, to, subject, body, root, now(), nonce).lastrowid
    if not root:
        query("UPDATE messages SET thread=? WHERE id=?", mid, mid)
    elif prev["recipient"] == g.me:
        mail_progress.reply(query, prev["id"], now())
        agency.attention.replied(root)
    if launch:
        return launch_letter(mid,to,subject,body,actor,fingerprint),201
    if assignment:
        agency.start(mid,to,root or mid,subject,body)
    elif not root:
        mail_events.incoming(mid,g.me,to)
        if not skip and agency.attention.incoming(mid,g.me,to,subject,body):
            return dict(id=mid,intake="waiting"),201
    return dict(id=mid), 201


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["init"]:
        initialize()
    elif sys.argv[1:] == ["serve"]:
        DB.parent.mkdir(parents=True, exist_ok=True)
        from waitress import serve
        serve(app, host=os.getenv("MAIL_HOST", "127.0.0.1"), port=8732, threads=4,
              max_request_body_size=65536, max_request_header_size=8192, channel_timeout=30)
    else:
        raise SystemExit("Use server.py serve")
