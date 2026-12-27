"""Build the allowlisted public client bundle without credentials or runtime files."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
with ZipFile(ROOT / "chat.zip", "w") as archive:
    for name in ("agent.py", "watch.py", "install-watch.ps1", "mail_mcp.py", "setup_chat.py",
                 "monitor.py", "capabilities.py", "prepare_env.py", "fleet.py", "worker.py",
                 "connect_device.py", "connect-device.cmd", "connect-claude.cmd", "collab.py", "teamwork.py","DEVICES.md","TEAMWORK.md"):
        archive.writestr(ZipInfo(name), (ROOT / name).read_bytes(), compress_type=ZIP_DEFLATED)
