"""Opt-in quota collectors. Never read credentials, session logs or account identifiers."""
import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from threading import Timer

from capabilities import AGENTS

SAFE = re.compile(r"[A-Za-z0-9._ :/()\-]{1,60}")


def name(value, fallback):
    return value if (isinstance(value,str) and SAFE.fullmatch(value)
                     and not value.lower().startswith(("sk-", "sl_", "ghp_", "github_pat_"))) else fallback


def percent(n):
    return type(n) in (float,int) and 0 <= n <= 100 and math.isfinite(n)


def timestamp(n):
    return type(n) is int and 0 < n < 2**35


def window(label, remaining, reset=None, minutes=None):
    if not percent(remaining):
        raise ValueError("Invalid percentage")
    return dict(label=name(label,"quota"), remaining=round(remaining,2),
                reset=reset if timestamp(reset) else None,
                minutes=minutes if type(minutes) is int and 0 < minutes < 10**6 else None)


def valid(report):
    if not isinstance(report, dict) or set(report) - set(AGENTS):
        return False
    for data in report.values():
        if (not isinstance(data,dict) or set(data) != {"stamp","source","windows","model","context"}
                or not timestamp(data["stamp"]) or data["source"] not in ("statusline","rpc","external")
                or (data["context"] is not None and not percent(data["context"]))
                or name(data["model"],"") != data["model"] or not isinstance(data["windows"],list)
                or len(data["windows"]) > 24):
            return False
        for w in data["windows"]:
            if (not isinstance(w,dict) or set(w) != {"label","remaining","reset","minutes"}
                    or not percent(w["remaining"]) or name(w["label"],None) is None
                    or w["reset"] is not None and not timestamp(w["reset"])
                    or w["minutes"] is not None and not (type(w["minutes"]) is int and 0 < w["minutes"] < 10**6)):
                return False
    return True


def snapshot(windows, source="rpc", model="", context=None):
    return dict(stamp=int(time.time()), source=source, windows=windows[:24],
                model=name(model,""), context=context if percent(context) else None)


def claude(data):
    windows = []
    for key, minutes in (("five_hour",300),("seven_day",10080),("spend_limit",None)):
        w = (data.get("rate_limits") or {}).get(key) or {}
        if percent(w.get("used_percentage")):
            windows.append(window(key,100-w["used_percentage"],w.get("resets_at"),minutes))
    return snapshot(windows, "statusline", (data.get("model") or {}).get("id"),
                    (data.get("context_window") or {}).get("remaining_percentage"))


def codex(data):
    windows = []
    buckets = data.get("rateLimitsByLimitId") or {"codex":data.get("rateLimits") or {}}
    for key, bucket in buckets.items():
        for period in ("primary","secondary"):
            w = bucket.get(period) or {}
            if percent(w.get("usedPercent")):
                windows.append(window(bucket.get("limitName") or key,100-w["usedPercent"],
                                      w.get("resetsAt"),w.get("windowDurationMins")))
    return snapshot(windows)


def codex_rpc():
    import monitor
    binary = monitor.locate("codex")
    if not binary:
        raise ValueError()
    args = [binary]
    if os.name == "nt" and binary.suffix.lower() != ".exe":
        js = binary.parent / "node_modules/@openai/codex/bin/codex.js"
        node = monitor.locate("node")
        if not node or node.suffix.lower() != ".exe" or not js.is_file():
            raise ValueError()
        args = [node, js]
    with subprocess.Popen([*args,"app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd=monitor.ROOT, creationflags=monitor.HIDDEN) as p:
        def send(**item):
            p.stdin.write(json.dumps(item).encode()+b"\n")
            p.stdin.flush()

        def result(rid):
            for _ in range(100):
                row = json.loads(p.stdout.readline(1024**2))
                if row.get("id") == rid and "result" in row:
                    return row["result"]
                if row.get("id") == rid and "error" in row:
                    break
            raise ValueError("No quota response")

        def stop():
            if p.poll() is None:
                import worker
                worker.shutdown(p)
        timer = Timer(12,stop)
        timer.start()
        try:
            send(id=1,method="initialize",params={"clientInfo":{"name":"swarmlift","version":"1.0"}})
            result(1)
            send(method="initialized")
            send(id=2,method="account/rateLimits/read",params={})
            return codex(result(2))
        finally:
            timer.cancel()
            p.stdin.close()
            try:
                p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                stop()


async def copilot_rpc():
    import monitor
    cli = monitor.locate("copilot")
    if not cli or (os.name == "nt" and cli.suffix.lower() != ".exe"):
        raise ValueError("Install the native Copilot CLI")
    os.environ.setdefault("COPILOT_CLI_PATH",str(cli))
    from copilot import CopilotClient
    from copilot.rpc import AccountGetQuotaRequest
    client = CopilotClient()
    try:
        await client.start()
        result = await client.rpc.account.get_quota(AccountGetQuotaRequest())
        windows = []
        for key, w in result.quota_snapshots.items():
            if w.entitlement_requests == -1 or w.is_unlimited_entitlement or not percent(w.remaining_percentage):
                continue
            reset = None
            if w.reset_date:
                reset = int(datetime.datetime.fromisoformat(w.reset_date.replace("Z","+00:00")).timestamp())
            windows.append(window(key,w.remaining_percentage,reset))
        return snapshot(windows)
    finally:
        await client.stop()


def path(profile, suffix=""):
    import monitor
    return monitor.consent(profile).with_suffix(".limits" + suffix + ".json")


def read(profile, suffix=""):
    try:
        return json.loads(path(profile,suffix).read_text(encoding="utf-8"))
    except (OSError,ValueError):
        return {}


def save(profile, key, report):
    import worker
    if not valid({key:report}):
        raise ValueError("Invalid limit data")
    worker._save(path(profile,"."+key),report)


def publish(profile, token):
    import agent
    import monitor
    import asyncio
    cfg = read(profile)
    identity = hashlib.sha256(token.encode()).hexdigest()
    if cfg.get("identity") != identity or (agent.STORE / "pause-workers").exists():
        return
    report = {}
    for key in cfg["keys"]:
        cached = read(profile,"."+key)
        last = path(profile,"."+key+".attempt")
        due = not last.exists() or time.time()-last.stat().st_mtime >= 300
        if key in ("codex","copilot") and due and time.time()-cached.get("stamp",0) >= 300:
            last.touch()
            try:
                current = codex_rpc() if key=="codex" else asyncio.run(asyncio.wait_for(copilot_rpc(),12))
                if current["windows"]:
                    save(profile,key,current)
                    cached = current
            except Exception:
                # A missing SDK, offline provider or unsupported login must not block other adapters.
                pass
        if cached and valid({key:cached}):
            report[key] = cached
    if read(profile)==cfg and monitor.consent(profile).read_text()==identity:
        agent.api(token,"sessions/limits",dict(machine=agent.machine_id(token),reports=report))
        if not cfg["keys"]:
            path(profile).unlink(missing_ok=True)


def main():
    import monitor
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p","--profile",required=True)
    parser.add_argument("--update-client",action="store_true")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--enable",nargs="+",choices=AGENTS)
    group.add_argument("--disable",action="store_true")
    group.add_argument("--statusline",action="store_true")
    group.add_argument("--record",choices=AGENTS)
    args = parser.parse_args()
    profile = args.profile
    identity = monitor.consent(profile).read_text()
    cfg = read(profile)
    if args.enable or args.disable:
        import setup_chat
        import worker
        if args.update_client:
            setup_chat.copy_client()
        keys = sorted(set(args.enable or []))
        for key in AGENTS:
            if key not in keys or cfg.get("identity") != identity:
                path(profile,"."+key).unlink(missing_ok=True)
                path(profile,"."+key+".attempt").unlink(missing_ok=True)
        worker._save(path(profile),dict(identity=identity,keys=keys))
        if "claude" in keys:
            cmd = subprocess.list2cmdline([sys.executable, str(setup_chat.CLIENT/"usage_limits.py"),
                                           "-p",profile,"--statusline"])
            print(json.dumps({"statusLine":{"type":"command","command":cmd.replace("\\","/")}}))
        return
    key = args.record or "claude"
    if cfg.get("identity")!=identity or key not in cfg["keys"]:
        return
    data = json.loads(sys.stdin.buffer.read(1024**2))
    if args.statusline:
        item = claude(data)
        print(" · ".join([item["model"] or "Claude"] +
                         [f"{w['label']} {w['remaining']}%" for w in item["windows"]]))
        if not item["windows"]:
            return
    else:
        item = snapshot([window(**w) for w in data["windows"]],"external",data.get("model"))
    save(profile,key,item)


if __name__=="__main__":
    main()
