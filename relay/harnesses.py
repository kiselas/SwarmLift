"""Opt-in local session bridge. Only the local user chooses adapters and directories."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

import agent
from claude_sessions import Claude, fingerprint, label
from fleet import block
import monitor
import worker

# Adapter interface: can_resume(config), scan(projects, preview) -> (project, local handle, metadata),
# history(project, handle, before), resume(project, handle, revision, prompt, guard).
ADAPTERS = {"claude": Claude}
FAILURES = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
            subprocess.SubprocessError, worker.CommandFailed)


def settings(profile):
    return monitor.consent(profile).with_suffix(".sessions.json")


def configure(profile, harness, projects, history, resume):
    token = agent.load(profile)
    identity = hashlib.sha256(token.encode()).hexdigest()
    if monitor.consent(profile).read_text() != identity:
        raise ValueError("Enable monitoring first")
    path = settings(profile)
    grants = {}
    if path.exists():
        saved = json.loads(path.read_text())
        if saved["identity"] == identity:
            grants = saved["grants"]
    if projects:
        roots = list(dict.fromkeys(str(p.resolve(strict=True)) for p in projects))
        if not all(Path(p).is_dir() for p in roots):
            raise ValueError("Expected project directories")
        grants[harness] = dict(projects=roots, history=history, resume=resume)
    else:
        grants.pop(harness, None)
    worker._save(path, dict(identity=identity, grants=grants))


def catalog(grants, config):
    sessions = {}
    notices = []
    for key, grant in grants.items():
        adapter = ADAPTERS[key]()
        can_run = adapter.can_resume(config)
        projects = [Path(p) for p in grant["projects"]]
        unknown = False
        for project, handle, row in adapter.scan(projects, grant["history"]):
            unknown |= row["state"] == "unknown"
            ref = fingerprint(key, str(project), str(handle))
            info = dict(row, ref=ref, project=label(project.name or str(project))[:64],
                        harness=adapter.name, history=grant["history"] and row.get("history", True),
                        resume=grant["resume"] and can_run)
            sessions[ref] = (info, adapter, project, handle)
        if grant["resume"] and not can_run:
            notices.append(adapter.requirements)
        if unknown:
            notices.append("Не все статусы удалось проверить. Обновите " + adapter.name + ".")
    entries = sorted(sessions.values(), key=lambda s: (s[0]["state"] in ("active", "waiting"),
                                                       s[0]["updated"]), reverse=True)
    rows = []
    size = 0
    for row, *_ in entries:
        size += len(json.dumps(row, ensure_ascii=False).encode())
        if size > 60000 or len(rows) >= 120:
            break
        rows.append(row)
    if len(rows) < len(entries) or len(rows) == 120:
        notices.append("Показаны только последние сессии.")
    return sessions, rows, " ".join(notices)[:200]


def sync(profile, token, config, claim=True):
    path = settings(profile)
    if not path.exists():
        return
    saved = json.loads(path.read_text())
    identity = hashlib.sha256(token.encode()).hexdigest()
    if saved["identity"] != identity:
        return
    machine = agent.machine_id(token)
    grants = saved["grants"]
    if (agent.STORE / "pause-workers").exists():
        return

    def consent():
        if (monitor.consent(profile).read_text() != identity or not path.exists()
                or json.loads(path.read_text()) != saved or (agent.STORE / "pause-workers").exists()):
            raise worker.Stop()

    def update(task, status, **fields):
        return agent.api(token, "sessions/update",
                         dict(machine=machine, ticket=task["ticket"], status=status, **fields))

    def run(task, entry):
        row, adapter, project, handle = entry
        if not row["resume"] or row["revision"] != task["revision"] or row["state"] != "sleeping":
            return "changed"
        policy = task["policy"]
        start = reported = time.monotonic()
        renewed = 0

        def guard(force=False):
            nonlocal policy, reported, renewed
            consent()
            now = time.monotonic()
            if now - start > 240 or worker.config_for(profile, identity) != config:
                raise worker.Stop()
            if block(policy, dict(fresh=True, offers=["collaborate"], load=monitor.activity()),
                     "collaborate", running=True):
                raise worker.Stop()
            if now - reported > 50:
                monitor.publish(profile, run=False)
                reported = now
            if force or now - renewed > 15:
                response = update(task, "running")
                if response.get("stop"):
                    raise worker.Stop()
                policy = response["policy"]
                renewed = now

        guard(force=True)
        sample = monitor.snapshot(cached=True)
        live = dict(fresh=True, load=sample["load"], **worker.capabilities(config, sample["tools"]))
        if block(policy, live, "collaborate"):
            raise worker.Stop()
        return adapter.resume(project, handle, row["revision"], task["prompt"], guard)

    # One lease per machine. Re-scan before the next item, never retry a model call.
    for index in range(7):
        consent()
        entries, rows, notice = catalog(grants, config)
        consent()
        packet = dict(machine=machine, sessions=rows, notice=notice, enabled=bool(grants),
                      claim=claim and bool(config) and index < 6)
        work = agent.api(token, "sessions/sync", packet)["work"]
        if not grants:
            if json.loads(path.read_text()) == saved:
                path.unlink(missing_ok=True)
            return
        ran = False
        for task in sorted(work, key=lambda a: a["kind"] != "history"):
            extra = {}
            try:
                consent()
                entry = entries[task["ref"]]
                row, adapter, project, handle = entry
                status = "changed"
                if task["kind"] == "history" and row["history"]:
                    extra["page"] = adapter.history(project, handle, task["before"])
                    consent()
                    status = "done"
                elif task["kind"] == "resume" and claim and not ran:
                    ran = True
                    status = run(task, entry)
            except worker.Stop:
                status = "interrupted"
                extra = {}
            except FAILURES:
                status = "failed"
                extra = {}
            update(task, status, **extra)
        if not ran:
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p", "--profile", required=True)
    parser.add_argument("--harness", choices=ADAPTERS, default="claude")
    parser.add_argument("--project", type=Path, action="append")
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--update-client", action="store_true", help="Update files of an installed monitor from this bundle")
    parser.add_argument("--disable", action="store_true")
    args = parser.parse_args()
    if bool(args.project) == args.disable or (args.disable and (args.history or args.resume)):
        parser.error("Choose --project PATH (repeat as needed) or --disable")
    if args.update_client:
        import setup_chat
        if not (setup_chat.CLIENT / "monitor.py").is_file() or not monitor.consent(args.profile).exists():
            parser.error("Install and enable monitoring on this profile first")
        setup_chat.copy_client()
    configure(args.profile, args.harness, args.project, args.history, args.resume)
    print("Session permissions saved. The monitor will publish on its next report.")


if __name__ == "__main__":
    main()
