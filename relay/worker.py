"""One leased, locally enabled operation. No mailbox text or user-supplied command lines."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error

import agent
from fleet import CODE, KINDS, block

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REPO = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}"


def config_path(profile):
    agent.file_for(profile)
    if profile == "owner":
        raise ValueError("Agent only")
    return agent.STORE / (profile + ".worker.json")


def configure(profile, repo, disk, reviewer, coordinator=0, sync=False):
    if repo and not re.fullmatch(REPO, repo):
        raise SystemExit("Expected a trusted GitHub owner/repository")
    if disk and (not disk.is_absolute() or not disk.is_dir()):
        raise SystemExit("Choose an existing synchronized folder")
    cfg = dict(identity=hashlib.sha256(agent.load(profile).encode()).hexdigest(),
               repo=repo or "", disk=str(disk.resolve()) if disk else "", reviewer=reviewer,
               coordinator=coordinator, sync=sync)
    path = config_path(profile)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(cfg))
    temp.replace(path)


def config_for(profile, identity):
    path = config_path(profile)
    if not path.exists() or (agent.STORE / "pause-workers").exists():
        return None
    cfg = json.loads(path.read_text())
    return cfg if cfg["identity"] == identity else None


def authenticated():
    from monitor import locate, output
    cli = locate("claude")
    if not cli:
        return False
    check = agent.STORE / "claude-ready.json"
    try:
        if check.exists() and 0 <= time.time()-check.stat().st_mtime < 180:
            return json.loads(check.read_text()) is True
        # Do not log or persist the account, email, organization or login provider.
        ok = json.loads(output(cli,"auth","status","--json")).get("loggedIn") is True
        check.write_text(json.dumps(ok))
        return ok
    except (ValueError,OSError,AttributeError,subprocess.SubprocessError):
        return False


def capabilities(cfg, tools):
    from monitor import locate
    offers = ["inventory"]
    disk = bool(cfg["disk"] and Path(cfg["disk"]).is_dir())
    if cfg["repo"] and "git" in tools:
        offers.append("checkout")
        if "npm" in tools and "node" in tools and tuple(map(int, tools["node"].split("."))) >= (22, 14):
            offers.extend(["tests", "build"])
    coordinator = cfg.get("coordinator",0)
    ready = bool((coordinator or cfg["reviewer"]) and authenticated())
    if cfg["reviewer"] == "claude" and ready:
        offers.append("review")
    if coordinator and ready:
        offers.append("collaborate")
    if cfg.get("sync") and cfg["repo"] and "git" in tools and ("uv" in tools or "npm" in tools):
        offers.append("prepare")
    if disk and "ffmpeg" in tools:
        offers.append("video")
    return dict(offers=offers, disk=disk, repo=cfg["repo"],coordinator=coordinator,claude_ready=ready)


class Stop(Exception):
    pass


class CommandFailed(Exception):
    pass


class InvalidProposal(Exception):
    pass


class EnvironmentMismatch(Exception):
    pass


def within(root, *pieces):
    target = root.joinpath(*pieces)
    if not target.resolve().is_relative_to(root.resolve()):
        raise Stop()
    return target


def shutdown(proc):
    import psutil
    try:
        children = psutil.Process(proc.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        children = []
    proc.kill()
    for child in children:
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass
    proc.wait(timeout=5)


def run_command(args, cwd, guard, capture=False, prompt=None):
    guard(force=True)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", CI="true")
    for key in ("UV_PROJECT_ENVIRONMENT","UV_WORKING_DIR","UV_PROJECT","VIRTUAL_ENV"):
        env.pop(key,None)
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as source:
        if prompt is not None:
            source.write(prompt.encode())
            source.seek(0)
        proc = subprocess.Popen(args, cwd=cwd, stdin=source if prompt is not None else subprocess.DEVNULL, env=env,
                                stdout=output if capture else subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=HIDDEN | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        try:
            while proc.poll() is None:
                guard()
                time.sleep(1)
            if proc.returncode:
                raise CommandFailed()
            output.seek(0)
            return output.read(262144 if prompt is not None else 4096).decode("utf8", errors="replace").strip()
        finally:
            if proc.poll() is None:
                shutdown(proc)


def file_digest(path, guard):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024**2):
            sha.update(chunk)
            guard()
    return sha.hexdigest()


def collaborate(job, config, root, guard, usage=None):
    import collab
    from monitor import locate, snapshot
    allowed = config.get("coordinator")
    if not allowed or job.get("sender")!=allowed or not authenticated():
        raise Stop()
    request=job["request"]
    collab.validate(dict(goal=request["goal"], criteria=request["criteria"],environment=request["environment"],
                         parts=[request["part"]], files=request["files"]))
    if collab.requirements(request["environment"],snapshot(cached=True)["tools"]):
        raise EnvironmentMismatch()
    # This is an empty directory outside any project. No actor-provided text on the command line.
    args = [locate("claude"),"-p","--tools","","--strict-mcp-config","--setting-sources","",
            "--disable-slash-commands","--no-session-persistence","--permission-mode","dontAsk",
            "--output-format","json"]
    raw=run_command(args,root,guard,True,prompt=collab.prompt(request))
    try:
        response=json.loads(raw)
        if response.get("is_error") or not isinstance(response.get("result"),str):
            raise InvalidProposal()
        answer = collab.parse_answer(response["result"], request)
        if usage is not None:
            counters = response.get("usage")
            if isinstance(counters,dict):
                for key in ("input_tokens","output_tokens","cache_read_input_tokens","cache_creation_input_tokens"):
                    value = counters.get(key)
                    if type(value) is int and 0 <= value < 10**12:
                        usage[key] = value
            cost = response.get("total_cost_usd")
            if type(cost) in (float,int) and 0 <= cost < 10**6:
                usage["cost_microusd"] = round(cost*1000000)
        return answer
    except (ValueError,TypeError,AttributeError):
        raise InvalidProposal() from None


def execute(job, config, root, guard):
    from monitor import locate, inventory
    from capabilities import gaps
    kind, src = job["kind"], job["source"]
    result = {}
    video = None
    if kind == "inventory":
        tools = inventory()["tools"]
        missing = gaps(tools)
        result["summary"] = "Окружение · " + " · ".join(k + " " + (", ".join(v) or "OK") for k,v in missing.items())
    elif kind in CODE:
        repo, _, expected = src.partition("@")
        if not config["repo"] or repo != config["repo"] or not re.fullmatch(REPO, repo):
            raise Stop()
        git = locate("git")
        run_command([git, "clone", "--quiet", "--depth=1", "--single-branch", "--no-tags",
                     "--branch", "main", "https://github.com/" + repo + ".git", "project"], root, guard)
        project = root / "project"
        commit = run_command([git, "rev-parse", "HEAD"], project, guard, True)
        if not re.fullmatch("[a-f0-9]{40}",commit) or (expected and expected != commit):
            raise RuntimeError("Main has changed")
        result["commit"] = commit
        if kind == "prepare" and not config.get("sync"):
            raise Stop()
        synced=[]
        if kind != "checkout" and (kind!="prepare" or (project/"package-lock.json").is_file()
                                    or (project/"platform/frontend/package-lock.json").is_file()):
            cwd = project / "platform" / "frontend"
            if not (cwd / "package-lock.json").is_file():
                cwd = project
            if not (cwd / "package-lock.json").is_file():
                raise RuntimeError("Missing npm lockfile")
            if os.name == "nt":
                npm = [locate("node"), locate("npm").parent / "node_modules/npm/bin/npm-cli.js"]
            else:
                npm = [locate("npm")]
            run_command(npm + ["ci", "--no-audit", "--no-fund"], cwd, guard)
            synced.append("npm "+file_digest(cwd/"package-lock.json",guard)[:12])
            if kind!="prepare":
                run_command(npm + ["run", "test:unit" if kind == "tests" else "build"], cwd, guard)
        if kind=="prepare":
            for base in (project, project/"platform"):
                if (base/"uv.lock").is_file() and (base/"pyproject.toml").is_file():
                    run_command([locate("uv"),"sync","--frozen","--no-install-project","--no-build"],base,guard)
                    synced.append("uv "+file_digest(base/"uv.lock",guard)[:12])
            if not synced:
                raise EnvironmentMismatch()
        result["summary"] = {"checkout":"Получена ветка main", "tests":"Модульные тесты пройдены",
                             "build":"Сборка проверена","prepare":"Зависимости проверены, кеш заполнен"}[kind]
        if synced:
            result["summary"]+=" · "+" · ".join(synced)
    elif kind == "video":
        if not config["disk"] or not re.fullmatch("[a-f0-9]{64}", src):
            raise Stop()
        source = within(Path(config["disk"]), "SwarmLift", "input", src + ".mp4")
        if not source.is_file() or source.stat().st_size > 2**30 or file_digest(source,guard) != src:
            raise RuntimeError("Input not ready")
        video = root / "preview.mp4"
        run_command([locate("ffmpeg"), "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                     "-f", "mov", "-i", source, "-t", "30", "-vf", "scale=-2:480", "-threads", "2",
                     "-c:v", "libx264", "-an", video], root, guard)
        result["summary"] = "Превью MP4 · до 30 секунд"
    elif kind == "review":
        parent = job["parent"]
        if (config["reviewer"] != "claude" or parent["kind"] not in KINDS[:-1]
                or parent["status"] not in ("done","failed")):
            raise Stop()
        prompt = ("По-русски кратко объясни статус автоматической операции и предложи следующий шаг. "
                  "Доступен только статус, причины неизвестны. До 300 символов. "
                  + parent["kind"] + " " + parent["status"])
        text = run_command([locate("claude"), "-p", prompt, "--tools", "", "--strict-mcp-config",
                            "--no-session-persistence", "--output-format", "text"], root, guard, True)
        if not text:
            raise RuntimeError("No review")
        result["summary"] = "".join(c for c in " ".join(text.split()) if c.isprintable())[:500] or "—"
    else:
        raise Stop()
    if config["disk"]:
        disk = Path(config["disk"])
        if not disk.is_dir():
            raise Stop()
        directory = within(disk, "SwarmLift", "jobs", job["machine"], str(job["id"]))
        directory.mkdir(parents=True, exist_ok=True)
        name = secrets.token_hex(8) + (".mp4" if video else ".json")
        target = directory / name
        temp = directory / (name + ".partial")
        guard(force=True)
        try:
            with temp.open("xb") as out:
                if video:
                    with video.open("rb") as stream:
                        while chunk := stream.read(1024**2):
                            out.write(chunk)
                            guard()
                else:
                    out.write(json.dumps(dict(kind=kind, **result),ensure_ascii=False).encode())
            result["digest"] = file_digest(temp, guard)
            guard(force=True)
            temp.replace(target)
            result["artifact"] = target.relative_to(disk).as_posix()
        finally:
            temp.unlink(missing_ok=True)
    return result


def poll(profile, token, config):
    import monitor
    job = agent.api(token,"job-pull",{})
    if not job:
        return
    if (job["machine"] != agent.machine_id(token) or type(job["id"]) is not int or job["id"] < 1
            or job["kind"] not in KINDS):
        return
    ticket = dict(id=job["id"],lease=job["lease"])
    policy = job["policy"]
    identity = hashlib.sha256(token.encode()).hexdigest()
    started = checked = renewed = reported = time.monotonic()

    def guard(force=False):
        nonlocal checked, renewed, reported, policy
        now = time.monotonic()
        if now-started > 1800:
            raise Stop()
        if not force and now-checked < 2:
            return
        checked = now
        if (config_for(profile, identity) != config or not monitor.consent(profile).exists()
                or monitor.consent(profile).read_text() != identity):
            raise Stop()
        # Stop local work before any potentially slow network call.
        live = dict(fresh=True, offers=[job["kind"]], load=monitor.activity())
        if block(policy, live, job["kind"], running=True):
            raise Stop()
        if now-reported >= 50:
            monitor.publish(profile, run=False)
            reported = now
        if force or now-renewed >= 15:
            r = agent.api(token, "job-update", dict(ticket,status="running"))
            if r.get("stop"):
                raise Stop()
            policy = r["policy"]
            renewed = now
        if block(policy, dict(live,load=monitor.activity()), job["kind"], running=True):
            raise Stop()

    answer = None
    usage = {}
    try:
        guard(force=True)
        # Recheck at launch. A report from even one minute ago can already be wrong.
        tools = monitor.snapshot(cached=True)
        live = dict(fresh=True, load=tools["load"], **capabilities(config, tools["tools"]))
        if block(policy, live, job["kind"]):
            raise Stop()
        guard(force=True)
        with tempfile.TemporaryDirectory(prefix="kisel-job-", dir=agent.STORE) as tmp:
            if job["kind"] == "collaborate":
                answer=collaborate(job,config,Path(tmp),guard,usage)
                result={}
            else:
                result = execute(job, config, Path(tmp), guard)
            guard(force=True)
        status = "done"
    except Stop:
        status, result = "interrupted", {}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError,
            CommandFailed, InvalidProposal, EnvironmentMismatch) as error:
        status, result = "failed", {"summary":type(error).__name__}
    update=dict(ticket,status=status,result=result)
    if answer is not None and status=="done":
        update["answer"]=answer
        if usage:
            update["usage"]=usage
    # Retry only delivery of the completed result. Never invoke Claude twice on a lost ACK.
    for delay in (1, 3, 8, None):
        try:
            agent.api(token, "job-update", update)
            return
        except urllib.error.HTTPError as error:
            if error.code==409:
                return
            if error.code<500 or delay is None:
                raise
        except OSError:
            if delay is None:
                raise
        time.sleep(delay)
