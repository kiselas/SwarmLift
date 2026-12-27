"""Deterministic policy shared by server and worker. No remote commands."""
KINDS = ("inventory", "checkout", "tests", "build", "video", "prepare", "collaborate", "review")
CODE = ("checkout", "tests", "build", "prepare")
HEAVY = ("tests", "build", "video")
RESERVE = {  # minimum available RAM and free disk, MiB
    "inventory": (512, 128), "checkout": (1024, 2048), "review": (2048, 1024),
    "tests": (4096, 6144), "build": (6144, 10240), "video": (2048, 4096),
    "collaborate": (1536, 512), "prepare": (3072, 10240),
}


def preset(role, cpu, idle, allow, ac=True):
    return dict(role=role, cpu=cpu, gpu=cpu, idle=idle, ac=ac, allow=list(allow),
                paused=False, submit=role == "primary")


PRESETS = {
    "primary": preset("primary", 25, 25, ["inventory"]),
    "secondary": preset("secondary", 60, 20, KINDS),
    "compute": preset("compute", 90, 5, KINDS),
    "dedicated": preset("dedicated", 95, 0, KINDS),
}
DEFAULT = dict(PRESETS["secondary"], paused=True, allow=[])


def block(policy, report, kind, running=False):
    if policy["paused"]:
        return "paused"
    if kind not in policy["allow"]:
        return "forbidden"
    if not report or not report.get("fresh"):
        return "stale"
    if kind not in report.get("offers", []):
        return "environment"
    load = report["load"]
    if policy["ac"] and load.get("power") != "ac":
        return "power"
    if policy["idle"] and (load.get("session") not in ("open", "locked")
                           or load.get("idle_min", -1) < policy["idle"]):
        return "active"
    if running:
        # A running child contributes to utilization. Never kill it for its own CPU usage.
        return None
    samples = report.get("history", [])[-5:]
    cpu = [s[1] for s in samples] or [load["cpu_pct"]]
    gpu = [s[2] for s in samples if s[2] is not None]
    if max(load["cpu_pct"], sum(cpu)/len(cpu)) >= policy["cpu"]:
        return "cpu"
    if max(load.get("gpu_pct", 0), sum(gpu)/max(1, len(gpu))) >= policy["gpu"]:
        return "gpu"
    ram, disk = RESERVE[kind]
    if load["ram_free_mib"] < ram or load["disk_free_mib"] < disk:
        return "space"
    return None


def score(policy, report):
    load = report["load"]
    bias = {"dedicated": 40, "compute": 30, "secondary": 10, "primary": -100}
    return (bias[policy["role"]] + 100 - load["cpu_pct"] - load.get("gpu_pct", 0) / 3
            + min(32, load["ram_free_mib"] / 1024) + min(20, load.get("idle_min", 0)))
