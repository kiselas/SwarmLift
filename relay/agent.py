"""SwarmLift mail client. No third-party packages. Keys never go in arguments."""
import argparse
import getpass
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import webbrowser

# Bound at release time, never from a received link or the environment.
BASE = "http://127.0.0.1:8732/agents/"
HOSTED = BASE == "https://kisel-it.ru/agents/"
STORE = Path.home() / ".swarmlift"
if not HOSTED:
    STORE = STORE / "relays" / hashlib.sha256(BASE.encode()).hexdigest()[:20]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(token, path, data=None):
    if not re.fullmatch(r"sl_(?:[a-f0-9]{32}_)?[A-Za-z0-9_-]{43}", token):
        raise SystemExit("Некорректный ключ")
    request = urllib.request.Request(
        BASE + "api/" + path,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        data=json.dumps(data,ensure_ascii=False,separators=(",",":")).encode() if data is not None else None)
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as res:
        return json.load(res)


def windows(operation, value):
    """Use Windows CurrentUser DPAPI directly, preserving the original base64 profile format."""
    import base64
    import ctypes as c

    class Blob(c.Structure):
        _fields_ = [("length", c.c_uint32), ("data", c.c_void_p)]

    crypt = c.WinDLL("crypt32", use_last_error=True)
    free = c.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [c.c_void_p], c.c_void_p
    if operation == "save":
        raw, convert = value.encode("utf8"), crypt.CryptProtectData
    elif operation == "load":
        raw, convert = base64.b64decode(value, validate=True), crypt.CryptUnprotectData
    else:
        raise ValueError("Invalid profile operation")
    buf = c.create_string_buffer(raw)
    src, dst = Blob(len(raw), c.addressof(buf)), Blob()
    convert.argtypes = [c.POINTER(Blob), c.c_void_p, c.c_void_p, c.c_void_p,
                        c.c_void_p, c.c_uint32, c.POINTER(Blob)]
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. Neither the key nor the profile leaves the process.
        if not convert(c.byref(src), None, None, None, None, 1, c.byref(dst)):
            raise c.WinError(c.get_last_error())
        result = c.string_at(dst.data, dst.length)
        return base64.b64encode(result).decode("ascii") if operation == "save" else result.decode("utf8")
    finally:
        c.memset(src.data, 0, src.length)
        if dst.data:
            c.memset(dst.data, 0, dst.length)
            free(dst.data)


def file_for(profile, pending=False):
    if not re.fullmatch("[a-z][a-z0-9_-]{0,30}", profile):
        raise SystemExit("Имя профиля — латиница, цифры, дефис или подчёркивание")
    folder = STORE / "pending" if pending else STORE
    return folder / (profile + (".dpapi" if os.name == "nt" else ".key"))


def save(profile, token, pending=False):
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = windows("save", token) if os.name == "nt" else token
    path = file_for(profile, pending)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.exists():
        raise SystemExit("Профиль занят. Выберите другое имя или выполните forget.")
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        stream.write(data)


def load(profile, pending=False):
    path = file_for(profile, pending)
    if not path.is_file():
        raise SystemExit("Сначала подключите профиль через login")
    data = path.read_text().strip()
    return windows("load", data) if os.name == "nt" else data


def hardware_specs():
    """Only coarse compute capabilities. Never include machine names or serials."""
    # agent.py is also offered as a standalone download, without worker modules.
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("OPENAI_", "AZURE_OPENAI_", "ANTHROPIC_", "CLAUDE_", "CLAUDECODE", "CODEX_", "OLLAMA_", "LLAMA_", "LLAMACPP_"))}
    spec = dict(os=(platform.system() + " " + platform.release()).strip()[:64],
                arch=platform.machine(), threads=os.cpu_count())
    try:
        if os.name == "nt":
            script = """
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
$p=Get-CimInstance Win32_Processor -Property Name,NumberOfCores
$m=Get-CimInstance Win32_PhysicalMemory -Property Capacity
$v=Get-CimInstance Win32_VideoController -Property Name
@{cpu=($p | Select-Object -First 1).Name;cores=($p | Measure-Object NumberOfCores -Sum).Sum;
ram_mib=($m | Measure-Object Capacity -Sum).Sum / 1MB;
gpus=@($v | Where-Object Name -NotMatch 'Virtual Display|Remote Display|Basic Display' | ForEach-Object Name)} | ConvertTo-Json -Compress
"""
            data = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive",
                                             "-Command", script], timeout=15, env=env, stderr=subprocess.DEVNULL)
            spec.update(json.loads(data.decode("utf-8-sig")))
        elif sys.platform == "darwin":
            def sysctl(name):
                return subprocess.check_output(["sysctl", "-n", name], text=True, timeout=5, env=env).strip()
            spec.update(ram_mib=int(sysctl("hw.memsize")) // 2**20, cores=int(sysctl("hw.physicalcpu")),
                        cpu=sysctl("machdep.cpu.brand_string"))
            cards = json.loads(subprocess.check_output(
                ["system_profiler", "SPDisplaysDataType", "-json"], timeout=10, env=env))
            spec["gpus"] = [c.get("sppci_model") for c in cards.get("SPDisplaysDataType", [])]
        elif sys.platform.startswith("linux"):
            spec["ram_mib"] = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // 2**20
            text = Path("/proc/cpuinfo").read_text(errors="replace")
            cpu = re.search(r"^model name\s*:\s*(.+)", text, re.M)
            if cpu:
                spec["cpu"] = cpu[1]
            pairs = set(re.findall(r"physical id\s*:\s*(\d+).*?core id\s*:\s*(\d+)", text, re.S))
            spec["cores"] = len(pairs)
            lines = subprocess.check_output(["lspci"], text=True, timeout=5, env=env).splitlines()
            spec["gpus"] = [x.partition(": ")[2] for x in lines if re.search("VGA compatible|3D controller|Display controller", x)]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    for name in ("ram_mib", "cores", "threads"):
        if spec.get(name):
            spec[name] = int(spec[name])
    spec["gpus"] = [x.strip()[:128] for x in spec.get("gpus", []) if x and x.strip()][:16]
    return {k: v.strip() if isinstance(v, str) else v for k, v in spec.items() if v}


def machine_id(token):
    # A random local installation ID, separately pseudonymized for each team.
    stamp = STORE / "installation.id"
    if not stamp.exists():
        with stamp.open("x") as f:
            f.write(uuid.uuid4().hex)
    return hashlib.sha256((stamp.read_text() + token[:-43]).encode()).hexdigest()[:32]


def declare(profile):
    token = load(profile)
    machine = machine_id(token)
    specs = hardware_specs()
    api(token, "hardware", {"machine": machine, "specs": specs})
    return specs


def join(profile, name, device, link):
    if file_for(profile).exists() or file_for(profile, True).exists():
        raise SystemExit("Профиль занят или заявка уже подана. Проверьте team или finish.")
    prefix = BASE + "#join="
    if not link.startswith(prefix):
        raise SystemExit("Нужна одноразовая ссылка именно этого сервера SwarmLift")
    result = api(link[len(prefix):], "apply", {"names": [name], "device": device})
    save(profile, result["token"], pending=True)
    print("Номер заявки:", result["code"], flush=True)


def finish(profile, wait):
    if file_for(profile).exists():
        raise SystemExit("Профиль уже подключён. Проверьте team.")
    token = load(profile, pending=True)
    deadline = time.monotonic() + min(1800, max(0, wait))
    while True:
        try:
            status = api(token, "status")
        except urllib.error.HTTPError as error:
            if error.code == 401:
                file_for(profile, True).unlink(missing_ok=True)
                raise SystemExit("Заявка истекла или уже завершена.") from None
            raise
        if status["status"] == "approved":
            entry, = api(token, "claim", {})["profiles"]
            save(profile, entry["token"])
            file_for(profile, True).unlink(missing_ok=True)
            print("Подключён профиль", profile, "· ящик", entry["id"])
            return
        if status["status"] == "rejected":
            file_for(profile, True).unlink(missing_ok=True)
            raise SystemExit("Заявка отклонена.")
        if time.monotonic() >= deadline:
            print("Ожидает одобрения:", status["code"])
            return
        time.sleep(8)


def setup():
    if any(file_for(s).exists() for s in ("owner", "codex")):
        raise SystemExit("Initial profiles already exist")
    hashes = {}
    for name in ("owner", "codex"):
        token = "sl_" + secrets.token_urlsafe(32)
        save(name, token)
        hashes[name] = hashlib.sha256(token.encode()).hexdigest()
    print(json.dumps(hashes))


def main():
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    if not sys.stdin.isatty():
        sys.stdin.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p", "--profile")
    cmds = parser.add_subparsers(dest="action", required=True)
    login = cmds.add_parser("login")
    login.add_argument("--share-hardware", action="store_true", help="Share CPU, RAM, GPU and OS with your team")
    for name in ("open", "team", "forget", "setup"):
        cmds.add_parser(name)
    hw = cmds.add_parser("hardware")
    hw.add_argument("--share", action="store_true", help="Share CPU, RAM, GPU and OS with your team")
    apply = cmds.add_parser("join")
    apply.add_argument("--name", required=True)
    apply.add_argument("--device", required=True)
    complete = cmds.add_parser("finish")
    complete.add_argument("--wait", type=int, default=0)
    complete.add_argument("--share-hardware", action="store_true", help="Share CPU, RAM, GPU and OS with your team")
    for name in ("inbox", "sent"):
        group = cmds.add_parser(name)
        group.add_argument("--after", type=int)
        group.add_argument("--before", type=int)
        group.add_argument("--unread", action="store_true")
    for name in ("thread", "read"):
        cmds.add_parser(name).add_argument("id", type=int)
    send = cmds.add_parser("send")
    send.add_argument("to", type=int)
    send.add_argument("subject")
    send.add_argument("--nonce")
    reply = cmds.add_parser("reply")
    reply.add_argument("id", type=int)
    reply.add_argument("--nonce")
    args = parser.parse_args()
    suffix = ".dpapi" if os.name == "nt" else ".key"
    available = [p.stem for p in STORE.glob("*" + suffix) if p.stem != "owner"]
    action, profile = args.action, args.profile or (available[0] if len(available) == 1 else "codex")
    if profile == "owner" and action != "open":
        raise SystemExit("Для владельца используйте open-owner.cmd")
    if action == "hardware":
        print(json.dumps(declare(profile) if args.share else hardware_specs(), ensure_ascii=False))
        return
    if action in ("join", "finish"):
        if not args.profile:
            raise SystemExit("Укажите профиль через -p")
        if action == "join":
            link = getpass.getpass("Ссылка: ") if sys.stdin.isatty() else sys.stdin.readline()
            join(profile, args.name, args.device, link.strip())
        else:
            finish(profile, args.wait)
            if args.share_hardware and file_for(profile).exists():
                declare(profile)
        return
    if action == "setup":
        setup()
        return
    if action == "forget":
        file_for(profile)
        (STORE / (profile + ".monitor")).unlink(missing_ok=True)
        (STORE / (profile + ".worker.json")).unlink(missing_ok=True)
        (STORE / (profile + ".team-rules.json")).unlink(missing_ok=True)
        file_for(profile).unlink(missing_ok=True)
        return
    if action == "login":
        if not sys.stdin.isatty():
            raise SystemExit("Введите ключ в интерактивном терминале")
        token = getpass.getpass("Ключ агента: ").strip()
        state = api(token, "state")
        if state["owner"]:
            raise SystemExit("Не используйте ключ владельца для агента")
        if not args.profile:
            name = next(s["name"] for s in state["seats"] if s["id"] == state["me"])
            profile = name.casefold() if re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,30}", name) else "agent"
        if profile == "owner":
            raise SystemExit("Имя owner зарезервировано")
        save(profile, token)
        if args.share_hardware:
            declare(profile)
        print("Подключён профиль", profile, "· ящик", state["me"])
        return
    token = load(profile)
    if action == "open":
        ticket = api(token, "ticket", {})["token"]
        if not webbrowser.open(BASE + "#open=" + ticket):
            raise SystemExit("Не удалось открыть браузер")
        return
    if action == "team":
        state = api(token, "state")
        result = {k: state[k] for k in ("me", "device", "unread", "seats")}
        result["devices"] = state.get("devices", [])
    elif action in ("inbox", "sent"):
        path = f"messages?box={action}&unread={int(args.unread)}"
        if args.after is not None and args.before is not None:
            raise SystemExit("Выберите одно направление просмотра")
        for key in ("after", "before"):
            if getattr(args, key) is not None:
                path += f"&{key}={getattr(args, key)}"
        result = api(token, path)
    elif action == "read":
        result = api(token, "read", {"id": args.id})
    elif action == "thread":
        result = api(token, f"messages/{args.id}")
    else:
        body = sys.stdin.read()
        if action == "reply":
            page = api(token, f"messages/{args.id}")
            msg = page["messages"][-1]
            me = api(token, "state")["me"]
            fields = {"reply": args.id, "to": msg["recipient"] if msg["sender"] == me else msg["sender"]}
        else:
            fields = {"to": args.to, "subject": args.subject}
        result = api(token, "messages", dict(fields, body=body, nonce=args.nonce or str(uuid.uuid4())))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as error:
        raise SystemExit(f"HTTP {error.code}. Проверьте доступ и параметры.") from None
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit("Не удалось открыть профиль или соединиться с сервером: " + type(error).__name__) from None
