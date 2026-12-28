"""Coordinator CLI and MCP helpers for Kisel Mail. No shell, workspace writes or automatic merges."""
import argparse
import json
import re
from pathlib import Path
import sys
import time
import urllib.error
import uuid

import agent
import collab
from fleet import block
from capabilities import gaps


def audit(data, environment="text"):
    rows = []
    sender=data["fleet"].get("connection")
    machine=next((d["machine"] for d in data["devices"] if d["connection"]==sender),None)
    for d in data["devices"]:
        t=(d.get("specs") or {}).get("telemetry") or {}
        policy=d.get("policy",{})
        if not d.get("approved"):
            reason="needs_setup"
        elif not t.get("fresh"):
            reason="stale"
        elif d["connection"]==data["fleet"].get("connection") and policy.get("submit"):
            reason="coordinator"
        elif machine and d["machine"]==machine:
            reason="same_device"
        elif not t.get("coordinator"):
            reason="no_coordinator"
        elif t["coordinator"]!=data["fleet"].get("connection"):
            reason="another_coordinator"
        elif not t.get("claude_ready"):
            reason="claude_login"
        elif collab.requirements(environment,t.get("tools",{})):
            reason="environment"
        elif data["fleet"]["paused"] or d.get("busy"):
            reason="paused" if data["fleet"]["paused"] else "busy"
        else:
            reason=block(policy,t,"collaborate") or "ready"
        if reason == "ready" and d.get("availability",{}).get("collaborate")=="expert":
            reason="expert"
        rows.append(dict(connection=d["connection"],device=d["device"],
                         experts={k:v["title"] for k,v in d.get("experts",{}).items() if v["enabled"]},
                         role=policy.get("role") if d["approved"] else None,
                         status=reason,offers=t.get("offers",[]),tools=t.get("tools",{}),
                         gaps=gaps(t["tools"]) if t.get("tools") else None,repo=t.get("repo"),
                         operations=d.get("availability",{}),
                         coordinator=t.get("coordinator"),claude_ready=t.get("claude_ready",False)))
    ready=[r["connection"] for r in rows if r["status"]=="ready"] if data["fleet"]["can_submit"] else []
    return dict(connection=sender,can_submit=data["fleet"]["can_submit"],mode="paired" if ready else "solo",
                ready=ready,devices=rows,paused=data["fleet"]["paused"])


def submit(call, spec, target=0, nonce=None, message_id=None):
    collab.validate(spec)
    payload=dict(spec=spec,target=target,nonce=nonce or str(uuid.uuid4()))
    if message_id is not None:
        collab.require(bool(target), "Pin the recipient connection to link an outgoing letter")
        payload["message_id"]=message_id
    if not target:
        check=audit(call("state"),spec["environment"])
        if not check["ready"]:
            if nonce:
                # Retry a lost receipt without sending a second copy of the snapshot.
                collab.require(isinstance(nonce,str) and re.fullmatch("[a-zA-Z0-9_-]{8,64}",nonce))
                receipt=call("delegations/receipt/"+nonce)
                if receipt:
                    collab.require(receipt["fingerprint"]==collab.digest(payload),"Nonce already used")
                    return dict(batch=receipt["batch"],target=receipt["target"],snapshot=collab.digest(spec["files"]))
            return dict(mode="solo",queued=False,can_submit=check["can_submit"],
                        reasons={str(d["connection"]):d["status"] for d in check["devices"]})
    result=call("delegate",payload)
    collab.require(result["snapshot"]==collab.digest(spec["files"]),"Snapshot mismatch")
    return result


def collect(call,batch,current=None,wait=0,expected_snapshot=None):
    collab.require(type(batch) is int and 0<batch<2**53)
    end=time.monotonic()+min(300,max(0,wait))
    interval=2
    while time.monotonic()<end:
        progress=call(f"delegations/{batch}/progress")
        if not progress["pending"]:
            break
        time.sleep(max(0,min(interval,end-time.monotonic())))
        interval=min(15,interval*2)
    response=call(f"delegations/{batch}")
    result=collab.aggregate(response["entries"],current() if callable(current) else current)
    if expected_snapshot:
        collab.require(expected_snapshot==result["snapshot"],"Unexpected snapshot")
    result["batch"]=batch
    return result


def local_files(root, paths):
    root=root.resolve(strict=True)
    collab.require(isinstance(paths,list) and len(paths)<=16)
    data={}
    for name in paths:
        collab.filename(name)
        path=(root/name).resolve()
        collab.require(path.is_relative_to(root),"Path outside the requested workspace")
        if not path.exists():
            data[name]=""
            continue
        collab.require(path.is_file() and path.stat().st_size<=collab.MAX_BYTES)
        data[name]=path.read_bytes().decode("utf-8")
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p","--profile",default="codex")
    cmds=parser.add_subparsers(dest="action",required=True)
    cmds.add_parser("audit")
    cmds.add_parser("resume")
    cmds.add_parser("recipes")
    send=cmds.add_parser("delegate",help="Read JSON specification from stdin")
    send.add_argument("--target",type=int,default=0)
    send.add_argument("--nonce")
    send.add_argument("--root",type=Path,help="Load explicit inputs from this folder")
    read=cmds.add_parser("collect",help="Return proposals without applying them")
    read.add_argument("batch",type=int)
    read.add_argument("--wait",type=int,default=0)
    cancel=cmds.add_parser("cancel")
    cancel.add_argument("batch",type=int)
    args=parser.parse_args()
    if args.action=="recipes":
        print(json.dumps({k:collab.recipe(k) for k in collab.RECIPES},ensure_ascii=False,indent=2))
        return
    if args.profile=="owner":
        raise SystemExit("Use a coordinator profile.")
    token=agent.load(args.profile)
    def call(path,payload=None):
        return agent.api(token,path,payload)
    folder=agent.STORE/"results"/args.profile
    if args.action=="audit":
        result=audit(call("state"))
    elif args.action=="resume":
        result=call("delegations")
    elif args.action=="delegate":
        spec=json.loads(sys.stdin.buffer.read(65537).decode("utf-8-sig"))
        spec.setdefault("environment","text")
        if "recipe" in spec:
            collab.require("parts" not in spec)
            spec["parts"]=[collab.recipe(spec.pop("recipe"),spec.pop("write",[]))]
        if args.root:
            collab.require("files" not in spec)
            spec["files"]=local_files(args.root,spec.pop("inputs"))
        result=submit(call,spec,args.target,args.nonce)
        if result.get("queued") is False:
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        record=dict(root=str(args.root.resolve()) if args.root else None,
                    paths=list(spec["files"]),snapshot=result["snapshot"],installation=agent.machine_id(token))
        (folder/f"{result['batch']}.json").write_text(json.dumps(record))
    elif args.action=="cancel":
        result=call(f"delegations/{args.batch}/cancel",{})
    else:
        path=folder/f"{args.batch}.json"
        record=json.loads(path.read_text()) if path.exists() else {}
        if record:
            collab.require(record["installation"]==agent.machine_id(token),"Different team")
        current=(lambda: local_files(Path(record["root"]),record["paths"])) if record.get("root") else None
        result=collect(call,args.batch,current,args.wait,record.get("snapshot"))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except urllib.error.HTTPError as error:
        sys.exit(f"HTTP {error.code}. Check device authorization, readiness and task ID.")
    except (ValueError,TypeError,KeyError,OSError) as error:
        sys.exit("Check the task format, file limits and profile. "+type(error).__name__)
