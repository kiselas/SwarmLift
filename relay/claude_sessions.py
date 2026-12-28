"""Claude Code adapter. Only explicitly shared directories and top-level transcripts."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from collab import SECRET
import monitor
import providers
import worker

UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
SENSITIVE = re.compile(r"(?i)authorization:\s*|(?:token|secret|password|api[_-]?key)\s*[=:]|"
                       r"\b(?:sk-|xox[baprs]-|AKIA)[A-Za-z0-9_-]{12,}")


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:32]


def visible(value):
    return "[Содержимое скрыто]" if SECRET.search(value) or SENSITIVE.search(value) else value


def label(value):
    return visible(" ".join("".join(c if c.isprintable() else " " for c in value).split())[:100])


def text_turn(row):
    role = row.get("type")
    msg = row.get("message")
    if (role not in ("assistant", "user") or not isinstance(msg, dict) or msg.get("role") != role
            or row.get("isSidechain") or row.get("isMeta") or row.get("isCompactSummary")):
        return None
    body = msg.get("content")
    if isinstance(body, list):
        body = "\n".join(b["text"] for b in body if isinstance(b, dict)
                         and b.get("type") == "text" and isinstance(b.get("text"), str))
    if not isinstance(body, str) or not body.strip():
        return None
    return dict(role=role, text=visible(body.strip()))


def records(stream, limit):
    # Skip huge tool payloads without allocating the whole file.
    while stream.tell() < limit:
        pos = stream.tell()
        line = stream.readline(min(limit - pos, 1024 * 1024))
        if not line.endswith(b"\n"):
            while stream.tell() < limit and not line.endswith(b"\n"):
                line = stream.readline(min(limit - stream.tell(), 65536))
            continue
        try:
            row = json.loads(line.decode("utf-8", "replace"))
            if isinstance(row, dict):
                yield pos, row
        except (ValueError, RecursionError):
            continue


def same_project(row, project, sid):
    cwd = row.get("cwd")
    return (row.get("sessionId") == sid and isinstance(cwd, str)
            and os.path.normcase(cwd) == os.path.normcase(str(project)))


def legacy_live(home):
    """Older versions: do not infer sleep from a transcript's age."""
    import psutil
    live = {}
    unknown = False
    for proc in psutil.process_iter(["name"]):
        try:
            name = (proc.info["name"] or "").lower()
            if name in ("node", "node.exe"):
                if not any("claude-code" in s.lower() for s in proc.cmdline()[:2]):
                    continue
            elif name not in ("claude", "claude.exe"):
                continue
            marker = home / "sessions" / f"{proc.pid}.json"
            info = json.loads(marker.read_text(encoding="utf-8"))
            sid = info.get("sessionId")
            if info.get("pid") == proc.pid and isinstance(sid, str) and UUID.fullmatch(sid):
                live[sid] = "active"
            else:
                unknown = True
        except psutil.NoSuchProcess:
            continue
        except (OSError, ValueError, AttributeError, psutil.AccessDenied):
            unknown = True
    return live, unknown


class Claude:
    name = "Claude Code"
    requirements = "Нужен исполнитель Claude CLI с разрешением совместной работы."

    def __init__(self):
        self.home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve()
        self.cli = monitor.locate("claude")
        self.started = {}
        if self.cli and os.name == "nt" and self.cli.suffix.lower() != ".exe":
            self.cli = None

    def can_resume(self, config):
        return bool(self.cli and config and config.get("coordinator") and
                    providers.selection(config)["kind"] == "claude-cli")

    def live(self):
        if not self.cli:
            return {}, True
        try:
            help_text = monitor.output(self.cli, "agents", "--help", for_claude=True)
            if "--json" not in help_text:
                return legacy_live(self.home)
            data = json.loads(monitor.output(self.cli, "agents", "--json", for_claude=True))
            if not isinstance(data, list):
                return {}, True
            live, unknown = {}, False
            self.started.clear()
            for entry in data:
                sid = entry.get("sessionId")
                if not isinstance(sid, str) or not UUID.fullmatch(sid):
                    unknown = True
                    continue
                waiting = entry.get("state") == "blocked" or entry.get("status") == "waiting"
                live[sid] = "waiting" if waiting else "active"
                if isinstance(entry.get("cwd"), str) and type(entry.get("startedAt")) is int:
                    self.started[sid] = (Path(entry["cwd"]), entry["startedAt"] // 1000)
            return live, unknown
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            return {}, True

    def bucket(self, project):
        # Claude Code sanitizes non-alphanumerics. Verify cwd as different paths can collide.
        return self.home / "projects" / re.sub("[^A-Za-z0-9]", "-", str(project))

    def files(self, projects):
        for project in projects:
            folder = self.bucket(project)
            if not project.is_dir() or project.resolve() != project or folder.resolve() != folder:
                continue
            for path in folder.glob("*.jsonl"):
                if UUID.fullmatch(path.stem) and path.is_file() and path.resolve() == path:
                    yield project, path

    def inspect(self, project, path, live, unknown, preview=False):
        stat = path.stat()
        title = ""
        matched = False
        with path.open("rb") as stream:
            for _, row in records(stream, min(stat.st_size, 2**20)):
                if not same_project(row, project, path.stem):
                    continue
                matched = True
                if not preview:
                    break
                turn = text_turn(row)
                if turn and turn["role"] == "user":
                    title = label(turn["text"])
                    break
            if not matched:
                return None
            stream.seek(max(0, stat.st_size - 32768))
            for _, row in records(stream, stat.st_size):
                if (row.get("type") == "custom-title" and row.get("sessionId") == path.stem
                        and isinstance(row.get("customTitle"), str)):
                    title = label(row["customTitle"])
        return dict(title=title or "Диалог " + path.stem[:8], updated=int(stat.st_mtime),
                    revision=fingerprint(stat.st_size, stat.st_mtime_ns, stat.st_ino),
                    state=live.get(path.stem, "unknown" if unknown else "sleeping"))

    def scan(self, projects, preview):
        live, unknown = self.live()
        files = sorted(self.files(projects), key=lambda x: (x[1].stem in live, x[1].stat().st_mtime),
                       reverse=True)
        found = set()
        for project, path in files[:120]:
            try:
                row = self.inspect(project, path, live, unknown, preview)
            except OSError:
                continue
            if row:
                found.add(path.stem)
                yield project, path, row
        for sid, (project, started) in self.started.items():
            if project in projects and sid in live and sid not in found:
                yield project, self.bucket(project) / (sid + ".jsonl"), dict(
                    title="Диалог " + sid[:8], updated=started, state=live[sid],
                    revision=fingerprint(sid, started), history=False)

    def history(self, project, path, before):
        # Byte offsets are local to the already resolved file; never accept a remote filename.
        if path.resolve() != path or self.bucket(project) != path.parent:
            raise ValueError()
        size = path.stat().st_size
        end = min(size, before or size)
        start = max(0, end - 4 * 1024**2)
        turns = []
        with path.open("rb") as stream:
            if start:
                stream.seek(start - 1)
                stream.readline(end - start + 1)
                start = stream.tell()
            for pos, row in records(stream, end):
                if same_project(row, project, path.stem) and (turn := text_turn(row)):
                    turns.append((pos, turn))
        page, count = [], 0
        for pos, turn in reversed(turns):
            if len(turn["text"]) > 8000:
                turn["text"] = turn["text"][:8000] + " … [сокращено]"
            length = len(json.dumps(turn, ensure_ascii=False).encode())
            if page and (count + length > 48000 or len(page) == 60):
                start = previous
                break
            page.append(turn)
            previous = pos
            count += length
        return dict(before=start if start < end else 0, messages=page[::-1])

    def resume(self, project, path, revision, prompt, guard):
        if (not self.cli or path.resolve() != path or project.resolve() != project
                or path.parent != self.bucket(project) or not UUID.fullmatch(path.stem)):
            return "changed"
        current = self.inspect(project, path, *self.live())
        if not current or current["revision"] != revision or current["state"] != "sleeping":
            return "changed"
        # Keep the native transcript, but give this one turn no tools, MCP or slash commands.
        args = [self.cli, "-p", "--resume", path.stem, "--tools", "", "--strict-mcp-config",
                "--setting-sources", "", "--disable-slash-commands", "--permission-mode", "dontAsk",
                "--output-format", "json"]
        result = json.loads(worker.run_command(args, project, guard, True, prompt=prompt, for_claude=True))
        return ("done" if result.get("session_id") == path.stem and not result.get("is_error")
                and result.get("subtype") == "success" else "failed")
