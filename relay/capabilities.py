"""Shared environment checks for the chat bundle and the mail service."""

AGENTS = ("codex", "claude", "gemini", "opencode", "aider", "copilot", "ollama", "kimi")
TOOLS = ("git", "gh", "python", "python313", "uv", "node", "npm", "docker", "ffmpeg")
# Names and numeric version constraints only. Nothing here is a remote command.
PROFILES = {
    "base": {"git": "2", "python": "3.10", "uv": "0.5"},
    "portal": {"git": "2", "uv": "0.5", "python313": "3.13", "node": "22.14", "npm": "10"},
    "containers": {"docker": "24"},
    "video": {"ffmpeg": "6"},
}


def gaps(tools):
    def meets(name, minimum):
        version = tools.get(name)
        if not version or (name == "python313" and not version.startswith("3.13.")):
            return False
        return tuple(map(int, version.split("."))) >= tuple(map(int, minimum.split(".")))

    return {profile: [f"{name}>={version}" if name != "python313" else "Python 3.13"
                      for name, version in needs.items() if not meets(name, version)]
            for profile, needs in PROFILES.items()}
