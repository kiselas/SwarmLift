"""Opt-in resource reports for Kisel IT. Run preview without opening a profile."""
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import agent
import providers
from capabilities import AGENTS, TOOLS, gaps

ROOT = Path(__file__).resolve().parent
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def busiest_engine(samples):
    # Windows exposes per-process contributions to each physical engine.
    totals = {}
    for name, value in samples:
        _, sep, engine = name.partition("_luid_")
        if sep:
            totals[engine] = totals.get(engine, 0) + max(0, value)
    return min(100, round(max(totals.values()))) if totals else None


def windows_gpu():
    class Item(C.Structure):
        _fields_ = [("name", C.c_wchar_p), ("status", C.c_uint32), ("value", C.c_double)]

    pdh = C.WinDLL("pdh")
    query, counter = C.c_void_p(), C.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, C.byref(query)):
        return None
    try:
        path = r"\GPU Engine(*)\Utilization Percentage"
        if pdh.PdhAddEnglishCounterW(query, path, 0, C.byref(counter)) or pdh.PdhCollectQueryData(query):
            return None
        time.sleep(1)
        if pdh.PdhCollectQueryData(query):
            return None
        size, count = C.c_uint32(), C.c_uint32()
        args = (counter, 0x200, C.byref(size), C.byref(count))  # PDH_FMT_DOUBLE
        pdh.PdhGetFormattedCounterArrayW(*args, None)
        if not 0 < size.value <= 16 * 1024**2:
            return None
        buf = C.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(*args, buf):
            return None
        items = C.cast(buf, C.POINTER(Item))
        return busiest_engine((items[i].name, items[i].value) for i in range(count.value)
                              if items[i].status in (0, 1))
    finally:
        pdh.PdhCloseQuery(query)


def locate(name):
    # No execution via the shell, relative PATH components or the current project.
    for directory in os.get_exec_path():
        base = Path(directory.strip('"'))
        if base.is_absolute() and base != Path.cwd():
            found = shutil.which(str(base / name))
            if found:
                return Path(found)
    return None


def output(binary, *args, for_claude=False):
    return subprocess.check_output([binary, *args], cwd=ROOT, timeout=4, stdin=subprocess.DEVNULL,
                                   env=providers.environment(for_claude), stderr=subprocess.DEVNULL,
                                   creationflags=HIDDEN,
                                   text=True, errors="replace").strip()


def gpu_percent():
    if os.name == "nt":
        value = windows_gpu()
        if value is not None:
            return value
    nvidia = locate("nvidia-smi")
    if nvidia:
        lines = output(nvidia, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits")
        return max((int(x) for x in lines.splitlines() if x.isdigit() and int(x) <= 100), default=None)
    if sys.platform.startswith("linux"):
        return max((int(p.read_text()) for p in Path("/sys/class/drm").glob("card*/device/gpu_busy_percent")),
                   default=None)


def activity():
    """Local session only. Report whole idle minutes, never keys or desktop contents."""
    data = {"session": "unknown", "power": "unknown"}
    if os.name != "nt":
        return data
    user, kernel = C.WinDLL("user32"), C.WinDLL("kernel32")
    last = (C.c_uint32 * 2)(8, 0)
    if user.GetLastInputInfo(C.byref(last)):
        elapsed = (kernel.GetTickCount() - last[1]) & 0xffffffff
        data["idle_min"] = min(1440, elapsed // 60000)
    status = (C.c_ubyte * 12)()
    if kernel.GetSystemPowerStatus(C.byref(status)):
        data["power"] = {0: "battery", 1: "ac"}.get(status[0], "unknown")
    # WTSSessionInfoEx level 1 on Windows 10/11. Only read the lock flag.
    wts = C.WinDLL("wtsapi32")
    buf, size = C.c_void_p(), C.c_uint32()
    if wts.WTSQuerySessionInformationW(None, -1, 25, C.byref(buf), C.byref(size)):
        try:
            if size.value >= 20 and C.c_uint32.from_address(buf.value).value == 1:
                flag = C.c_uint32.from_address(buf.value + 16).value
                data["session"] = {0: "locked", 1: "open"}.get(flag, "unknown")
        finally:
            wts.WTSFreeMemory(buf)
    return data


def sample():
    import psutil
    start = time.monotonic()
    psutil.cpu_percent()
    try:
        gpu = gpu_percent()
    except (OSError, ValueError, subprocess.SubprocessError):
        gpu = None
    time.sleep(max(0, 1 - (time.monotonic() - start)))
    load = dict(activity(), cpu_pct=round(psutil.cpu_percent()))
    if gpu is not None:
        load["gpu_pct"] = gpu
    mem = psutil.virtual_memory()
    load.update(ram_pct=round(mem.percent), ram_free_mib=mem.available // 2**20,
                disk_free_mib=shutil.disk_usage(Path.home()).free // 2**20)
    try:
        battery = psutil.sensors_battery()
        if battery is not None:
            load.update(battery_pct=round(battery.percent), plugged=bool(battery.power_plugged))
    except (AttributeError, OSError, psutil.Error):
        pass
    return load


def version(name):
    if name == "python":
        return ".".join(map(str, sys.version_info[:3]))
    if name == "python313":
        if sys.version_info[:2] == (3, 13):
            return version("python")
        uv = locate("uv")
        if not uv:
            return None
        binary = Path(output(uv, "python", "find", "--offline", "--no-python-downloads", "--system", "3.13"))
        if not binary.is_absolute() or not binary.is_file():
            return None
        raw = output(binary, "-I", "--version")
    else:
        binary = locate(name)
        if not binary:
            return None
        if name == "npm" and os.name == "nt":
            raw = json.loads((binary.parent / "node_modules/npm/package.json").read_text(encoding="utf8"))["version"]
        else:
            if binary.suffix.lower() in (".cmd", ".bat", ".ps1"):
                return None
            raw = output(binary, "-version" if name == "ffmpeg" else "--version").splitlines()[0]
    match = re.search(r"(?<!\d)[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}(?!\d)", raw)
    return match[0] if match else None


def inventory():
    tools = {}
    for name in TOOLS:
        try:
            value = version(name)
            if value:
                tools[name] = value
        except (OSError, ValueError, IndexError, KeyError, subprocess.SubprocessError):
            continue
    return dict(specs=agent.hardware_specs(), tools=tools)


def snapshot(cached=False):
    cache = agent.STORE / "inventory.json"
    data = None
    if cached and cache.exists() and 0 <= time.time() - cache.stat().st_mtime < 3600:
        try:
            data = json.loads(cache.read_text(encoding="utf8"))
        except (OSError, ValueError):
            pass
    if data is None:
        data = inventory()
        if cached:
            temp = cache.with_suffix(f".{os.getpid()}.tmp")
            temp.write_text(json.dumps(data), encoding="utf8")
            temp.replace(cache)
    return dict(**data, agents=[name for name in AGENTS if locate(name)], load=sample())


def consent(profile):
    agent.file_for(profile)
    if profile == "owner":
        raise ValueError("Agent profiles only")
    return agent.STORE / (profile + ".monitor")


def sync_rules(profile, token, receipt, machine):
    """Persist as data only. Do not write to executable config, prompts or user instructions."""
    item = receipt.get("team_rules")
    if not item:
        return
    version, body = item["version"], item["body"]
    if (type(version) is not int or version < 1 or not isinstance(body, str)
            or len(body.encode()) > 8192 or hashlib.sha256(body.encode()).hexdigest() != item["digest"]):
        raise ValueError("Invalid team rules")
    identity = hashlib.sha256(token.encode()).hexdigest()
    if consent(profile).read_text() != identity:
        return
    cache = agent.STORE / (profile + ".team-rules.json")
    record = dict(version=version, digest=item["digest"], machine=machine, identity=identity)
    saved = dict(record, body=body, confirmed=True)
    if cache.exists():
        try:
            before = json.loads(cache.read_text(encoding="utf-8"))
            if before == saved:
                return
            if (isinstance(before, dict) and before.get("identity")==identity
                    and type(before.get("version")) is int and before["version"] > version):
                return
        except ValueError:
            pass
    import tempfile
    def persist(confirmed):
        with tempfile.NamedTemporaryFile(dir=agent.STORE,delete=False,mode="w",encoding="utf-8") as f:
            json.dump(dict(saved, confirmed=confirmed), f, ensure_ascii=False)
        Path(f.name).replace(cache)
    persist(False)
    if consent(profile).read_text() != identity:
        return
    answer = agent.api(token,"team-rules/confirm",dict(version=version,digest=item["digest"],
                                                      kind="synced",machine=machine))
    if answer.get("version")==version:
        persist(True)


def publish(profile, enable=False, run=True):
    marker = consent(profile)
    token = agent.load(profile)
    identity = hashlib.sha256(token.encode()).hexdigest()
    if not enable and (not marker.exists() or marker.read_text() != identity):
        return
    report = snapshot(cached=not enable)
    specs = report.pop("specs")
    import worker
    config = worker.config_for(profile, identity)
    if config:
        report.update(worker.capabilities(config, report["tools"]))
    if not enable and (not marker.exists() or marker.read_text() != identity):
        return
    receipt = agent.api(token, "hardware", dict(machine=agent.machine_id(token), specs=specs, telemetry=report))
    if enable:
        marker.write_text(identity)
        print("Monitoring enabled", json.dumps(dict(**report, gaps=gaps(report["tools"]))))
    if isinstance(receipt,dict) and receipt.get("team_rules"):
        try:
            sync_rules(profile,token,receipt,agent.machine_id(token))
        except (KeyError, OSError, TypeError, ValueError):
            # Keep monitoring and job delivery working. Retry unconfirmed downloads next tick.
            pass
    if not enable and marker.with_suffix(".sessions.json").is_file():
        import harnesses
        try:
            harnesses.sync(profile, token, config, claim=run)
        except (*harnesses.FAILURES, worker.Stop):
            # Optional bridge failures must not break mail, telemetry or job dispatch.
            pass
    if not enable and run and marker.with_suffix(".limits.json").exists():
        import usage_limits
        try:
            usage_limits.publish(profile,token)
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            pass
    if not enable and config and run and report.get("offers") and receipt.get("pull", True):
        worker.poll(profile, token, config)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p", "--profile", default="codex")
    parser.add_argument("action", choices=("preview", "enable", "disable", "report"))
    args = parser.parse_args()
    if args.action == "preview":
        data = snapshot()
        print(json.dumps(dict(**data, gaps=gaps(data["tools"])), ensure_ascii=False, indent=2))
    elif args.action == "disable":
        import worker
        worker.config_path(args.profile).unlink(missing_ok=True)
        marker = consent(args.profile)
        marker.with_suffix(".sessions.json").unlink(missing_ok=True)
        marker.with_suffix(".limits.json").unlink(missing_ok=True)
        if marker.exists():
            identity = marker.read_text()
            marker.unlink()
            if identity == hashlib.sha256(agent.load(args.profile).encode()).hexdigest():
                agent.declare(args.profile)
    else:
        publish(args.profile, enable=args.action == "enable")


if __name__ == "__main__":
    import psutil
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, psutil.Error) as error:
        sys.exit("Monitor failed: " + type(error).__name__)
