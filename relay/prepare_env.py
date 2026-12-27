"""Plan a local Windows tool setup. Does not read the mailbox or install agents."""
import argparse
import os
import subprocess

from capabilities import PROFILES, gaps
from monitor import locate, version

PACKAGES = {"git": "Git.Git", "uv": "astral-sh.uv", "node": "OpenJS.NodeJS.LTS",
            "ffmpeg": "Gyan.FFmpeg"}


def plan(profiles, installed):
    required = {name for p in profiles for name in PROFILES[p]}
    for name, package in PACKAGES.items():
        if name in required and name not in installed and not locate(name):
            yield ["winget", "install", "--source", "winget", "--id", package, "--exact", "--no-upgrade"]
    if "python313" in required and "python313" not in installed and "uv" in installed:
        yield ["uv", "python", "install", "3.13"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", choices=list(PROFILES), nargs="+")
    parser.add_argument("--apply", action="store_true", help="Install only missing tools listed in the plan")
    args = parser.parse_args()
    if args.apply and os.name != "nt":
        parser.error("Automatic installation is Windows only.")
    installed = {}
    for name in sorted({name for p in args.profiles for name in PROFILES[p]}):
        try:
            value = version(name)
            if value:
                installed[name] = value
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
            pass
    missing = gaps(installed)
    for profile in args.profiles:
        print(profile, "missing or incompatible:", ", ".join(missing[profile]) or "none")
    for command in plan(args.profiles, installed):
        print(subprocess.list2cmdline(command), flush=True)
        if args.apply:
            path = locate(command[0])
            if not path:
                raise SystemExit("Install " + command[0] + " first.")
            subprocess.run([path, *command[1:]], check=True)
    if any(missing[p] for p in args.profiles):
        print("Review existing versions and Docker manually. After installing uv, reopen the terminal and repeat.")


if __name__ == "__main__":
    main()
