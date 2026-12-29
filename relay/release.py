"""Build a self-contained app directory with a client pinned to the operator's origin."""
import argparse
import ipaddress
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit

from build_chat import ROOT, bundle

LOCAL = "http://127.0.0.1:8732"
KISEL = "https://kisel-it.ru"


def validate_origin(value):
    # Plain HTTP is only for the loopback quickstart. No userinfo, paths or query strings.
    if value == LOCAL:
        return value
    if not re.fullmatch(r"https://[A-Za-z0-9.\[\]:-]+", value) or value.endswith(":"):
        raise ValueError("Expected an HTTPS origin without a trailing slash")
    url = urlsplit(value)
    host = url.hostname or ""
    if ":" in host:
        host = "[" + ipaddress.IPv6Address(host).compressed + "]"
    elif not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                 for label in host.split(".")):
        raise ValueError("Invalid host")
    port = url.port
    if port == 0:
        raise ValueError("Invalid port")
    origin = "https://" + host + (f":{port}" if port and port != 443 else "")
    canonical = value.lower().removesuffix(":443")
    if origin != canonical:
        raise ValueError("Use the canonical origin")
    return origin


def build(dest, origin, portal=False):
    origin = validate_origin(origin)
    if portal != (origin == KISEL):
        raise ValueError("Use --kisel-portal only for the hosted Kisel IT origin")
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "static").mkdir()
    shutil.copyfile(ROOT.parent / "LICENSE", dest / "LICENSE")
    for name in ("server.py", "agency.py", "control.py", "events.py", "insights.py", "team_guides.py", "collab.py", "dispatcher.py", "fleet.py", "capabilities.py",
                 "session_hub.py", "usage_limits.py", "mail_progress.py", "mail_launch.py", "attention.py",
                 "static/attention.js", "static/attention.css", "static/sessions.js", "static/sessions.css",
                 "requirements.txt", "static/mail.js", "static/mail.css", "static/control.js", "static/control.css",
                 "static/insights.js", "static/insights.css", "static/events.js", "static/events.css", "static/mark.svg"):
        shutil.copyfile(ROOT / name, dest / name)
    index = (ROOT / "static/index.html").read_text(encoding="utf-8")
    if portal:
        (dest / "kisel-portal.enabled").touch()
        index = index.replace('<html lang="ru">', '<html lang="ru" data-portal="kisel">')
        index = index.replace("SwarmLift ·", "Kisel IT ·")
    (dest / "static/index.html").write_text(index, encoding="utf-8", newline="\n")
    src = (ROOT / "agent.py").read_text(encoding="utf-8")
    template = f'BASE = "{LOCAL}/agents/"'
    if src.count(template) != 1:
        raise ValueError("Unknown client template")
    client = src.replace(template, f'BASE = "{origin}/agents/"').encode()
    (dest / "agent.py").write_bytes(client)
    bundle(dest / "chat.zip", client)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--origin", default=LOCAL)
    parser.add_argument("--kisel-portal", action="store_true")
    args = parser.parse_args()
    build(args.dest, args.origin, args.kisel_portal)
