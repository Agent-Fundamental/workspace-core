"""Machine-local routing. One process owns one identity for its entire lifetime."""
import fcntl
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address, ip_network
import json
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
from urllib.parse import urlsplit

BASE = Path.home() / ".config/workspace-hub"
DEFAULTS = {"gemini": "gemini-4-neon-medium", "codex": "", "kiro": "claude-opus-5.5", "claude": "sonnet"}
TOOLS = {"gemini": "agy", "codex": "codex", "kiro": "kiro-cli", "claude": "claude"}
LIMITS = {"pro": (4, 96000), "plus": (2, 48000)}
NAME = re.compile("[a-z][a-z0-9-]{0,31}")
INTERNAL = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


def local(path):
    if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
        raise ValueError("Cần đường dẫn riêng cho hồ sơ.")
    return path


class InternalHTTPSConnection(HTTPSConnection):
    def connect(self):
        def connect_internal(address, timeout, source):
            for family, kind, proto, _, peer in socket.getaddrinfo(*address, type=socket.SOCK_STREAM):
                if any(ip_address(peer[0]) in block for block in INTERNAL):
                    sock = socket.socket(family, kind, proto)
                    try:
                        sock.settimeout(timeout)
                        sock.connect(peer)
                        return sock
                    except BaseException:
                        sock.close()
                        raise
            raise ValueError()

        self._create_connection = connect_internal
        super().connect()


def _probe(url):
    try:
        if (not isinstance(url, str) or not url.isascii() or not url.isprintable()
                or any(c in url for c in (" ", "\\", "#"))):
            raise ValueError()
        endpoint = urlsplit(url)
        if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None or endpoint.port == 0:
            raise ValueError()
        connection = InternalHTTPSConnection(endpoint.hostname, endpoint.port or 443, timeout=2,
                                            context=ssl.create_default_context())
        try:
            target = endpoint.path or "/"
            connection.request("GET", target + ("?" + endpoint.query if endpoint.query else ""))
            if not 200 <= connection.getresponse().status < 300:
                raise ValueError()
        finally:
            connection.close()
    except (ValueError, OSError, HTTPException, UnicodeError):
        raise ValueError("Không xác minh được mạng công ty. Kiểm tra network_check và kết nối.") from None


def network_check(settings):
    url = settings.get("network_check")
    if not isinstance(url, str) or not url:
        raise ValueError("Thiếu network_check trong cấu hình công ty.")
    # Bound DNS resolution and the full TLS exchange as well as socket operations.
    try:
        subprocess.run([sys.executable, "-ISB", str(Path(__file__).resolve())], input=url, text=True,
                       timeout=3, check=True, env={}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise ValueError("Không xác minh được mạng công ty. Kiểm tra network_check và kết nối.") from None


def check_company_route(home, agent, model, expected_url):
    config = json.loads(local(home.parent / "settings.json").read_text())
    if (config.get("enabled") is not True or agent not in config["agents"] or config["models"].get(agent) != model
            or config.get("network_check") != expected_url):
        raise ValueError("Cấu hình công ty đã thay đổi.")
    network_check(config)


def load(org=""):
    if org and (not NAME.fullmatch(org) or org == "personal"):
        raise ValueError("Tên công ty không hợp lệ.")
    root = BASE / (org or "personal")
    if root.resolve() != root:
        raise ValueError("Cần thư mục cục bộ riêng cho từng hồ sơ.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    settings = local(root / "settings.json")
    allowed = ("kiro", "claude") if org else ("gemini", "codex")
    with local(root / ".init").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not settings.exists():
            initial = {"enabled": False, "agents": ["kiro"], "network_check": ""} if org else {"enabled": True, "agents": list(allowed), "plan": "pro"}
            initial["models"] = {k: DEFAULTS[k] for k in allowed}
            with settings.open("x") as stream:
                json.dump(initial, stream, indent=2)
                stream.write("\n")
        if org and not local(root / "projects.json").exists():
            with (root / "projects.json").open("x") as stream:
                stream.write("{}\n")
        conf = json.loads(settings.read_text())
    names = conf["agents"]
    models = conf["models"]
    if (not isinstance(names, list) or not names or len(names) != len(set(names))
            or not isinstance(models, dict) or set(models) - set(allowed)
            or any(k not in allowed or (not (k == "codex" and models[k] == "")
                   and not re.fullmatch(r"[a-zA-Z0-9][\w.:/-]{0,99}", models[k])) for k in names)
            or conf.get("plan", "pro") not in LIMITS or type(conf["enabled"]) is not bool):
        raise ValueError("Kiểm tra agent, model và gói trong settings.json.")
    if org:
        home = root / "cli"
        if home.resolve() != home:
            raise ValueError("Cần thư mục CLI riêng.")
        home.mkdir(mode=0o700, exist_ok=True)
    return root, conf, {k: models[k] for k in names}


def agents(models, enabled):
    return [dict(id=k, name={"kiro": "Kiro"}.get(k, k.title()), model=model or "worker",
                 available=enabled and bool(shutil.which(TOOLS[k]))) for k, model in models.items()]


def cli_home(home):
    home = local(Path(home))
    if not home.is_dir():
        raise ValueError("Cần thư mục CLI riêng.")
    for path in home.rglob("*"):
        local(path)
    return home


def company_command(agent, model, home=None):
    home = cli_home(home)
    if agent == "kiro":
        path = Path(home) / ".kiro/agents/workspace-text.json"
        config = dict(name="workspace-text", tools=[], allowedTools=[], resources=[], includeMcpJson=False)
        if path.resolve() != path:
            raise ValueError("Cần hồ sơ Kiro riêng cho Workspace.")
        with local(home.parent / ".init").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not path.exists():
                with path.open("x") as stream:
                    json.dump(config, stream)
            if json.loads(path.read_text()) != config:
                raise ValueError("Hồ sơ Kiro workspace-text đã thay đổi. Kiểm tra lại quyền công cụ.")
        return ["kiro-cli", "chat", "--no-interactive", "--agent-engine", "v2",
                "--agent", config["name"], "--trust-tools=", "--model", model]
    if agent == "claude":
        return ["claude", "-p", "--model", model, "--tools", "", "--no-session-persistence",
                "--disable-slash-commands", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--setting-sources", "", "--settings", '{"disableAllHooks":true}', "--permission-mode", "dontAsk"]
    raise ValueError("Agent không thuộc hồ sơ công ty.")


if __name__ == "__main__":
    _probe(sys.stdin.read())
