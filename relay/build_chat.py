"""Build the allowlisted public client bundle without credentials or runtime files."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
CLIENT = ("agent.py", "watch.py", "install-watch.ps1", "mail_mcp.py", "setup_chat.py", "master.py", "MASTER.md",
                 "monitor.py", "harnesses.py", "claude_sessions.py", "usage_limits.py", "capabilities.py", "prepare_env.py", "fleet.py", "providers.py", "worker.py",
                 "connect_device.py", "connect-device.cmd", "connect-claude.cmd", "collab.py", "teamwork.py","DEVICES.md","TEAMWORK.md")

def bundle(dest, agent):
    with ZipFile(dest, "w") as archive:
        archive.writestr(ZipInfo("LICENSE"), (ROOT.parent / "LICENSE").read_bytes(), compress_type=ZIP_DEFLATED)
        for name in CLIENT:
            data = agent if name == "agent.py" else (ROOT / name).read_bytes()
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    bundle(ROOT / "chat.zip", (ROOT / "agent.py").read_bytes())
