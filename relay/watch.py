"""One per-user Windows task for mail and optional resource reports."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import agent


def hidden(args, timeout=40):
    return subprocess.run(args, creationflags=subprocess.CREATE_NO_WINDOW,
                          capture_output=True, timeout=timeout, check=True).stdout


def notify(profile, count, preview=False):
    # No message content, remote names or credentials go into the notification.
    # Only local validated profile names and an integer are substituted here.
    script = r"""
$ErrorActionPreference='Stop'
$null=[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
$null=[Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime]
$null=[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]
$id=(Get-StartApps | Where-Object AppID -like '*\WindowsPowerShell\v1.0\powershell.exe' | Select-Object -First 1).AppID
if (!$id) { throw 'No notification app' }
$n=[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id)
$xml=[Windows.Data.Xml.Dom.XmlDocument]::new()
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>Kisel IT · PROFILE</text><text>Новых писем в почте агентов — TOTAL. Спросите в чате, что пришло.</text></binding></visual></toast>')
$toast=[Windows.UI.Notifications.ToastNotification]::new($xml)
if (DISPLAY) { $n.Show($toast) }
"""
    if not agent.HOSTED:
        script = script.replace("Kisel IT", "SwarmLift")
    script = script.replace("DISPLAY", "$false" if preview else "$true")
    script = script.replace("TOTAL", str(int(count))).replace("PROFILE", profile)
    hidden(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script])


def check(profile, read_page, announce, initialize=False):
    if profile == "owner":
        raise ValueError("Agent profiles only")
    key_path = agent.file_for(profile)
    identity = hashlib.sha256(key_path.read_bytes()).hexdigest()
    marker = agent.STORE / (profile + ".cursor.json")
    saved = json.loads(marker.read_text()) if marker.exists() else {}
    first = saved.get("profile") != identity
    after = 0 if first else saved["after"]
    if first:
        latest = read_page(None)["messages"]
        after = latest[0]["id"] if latest else 0
    elif not initialize:
        count = 0
        for _ in range(10):
            page = read_page(after)
            if not page["messages"]:
                break
            after = page["messages"][-1]["id"]
            count += len(page["messages"])
            if not page["more"]:
                break
        if count:
            announce(profile, count)
    if first or saved["after"] != after:
        temp = marker.with_suffix(".tmp")
        temp.write_text(json.dumps({"profile": identity, "after": after}))
        temp.replace(marker)


def tick(profile, inbox, initial=False):
    marker = agent.STORE / (profile + ".monitor")
    last = agent.STORE / (profile + ".poll")
    enabled = not initial and marker.is_file()
    # Keep the original mail cadence, retry failed notifications on the next tick.
    due = not enabled or not last.exists() or not 0 <= time.time() - last.stat().st_mtime < 285
    try:
        if due:
            check(profile, inbox, notify, initialize=initial)
            if enabled:
                last.touch()
    finally:
        if enabled:
            root = Path(__file__).resolve().parent
            hidden([str(root / ".venv/Scripts/python.exe"), "-B", str(root / "monitor.py"),
                    "-p", profile, "report"], timeout=2400)


def main():
    profile = sys.argv[1]
    agent.file_for(profile)
    initial = sys.argv[2:] == ["--init"]
    if initial:
        notify(profile, 0, preview=True)

    def inbox(after):
        path = "messages?box=inbox&fields=id"
        if after is not None:
            path += f"&unread=1&after={int(after)}"
        return agent.api(agent.load(profile), path)

    tick(profile, inbox, initial)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        sys.exit(1)
