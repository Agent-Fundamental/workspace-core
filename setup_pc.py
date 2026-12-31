"""Manage personal project snapshots and optional Windows sign-in startup from WSL."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

import delivery
import modes
import runner
import setup_keys
import ticket


def replace(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        stream.write(data)
    os.replace(stream.name, path)


def register(config, name, repo, branch="main"):
    if not modes.NAME.fullmatch(name) or name == "scratch" or delivery.PRIVATE.search(name):
        raise ValueError("Invalid project name.")
    repo = repo.expanduser().absolute()
    if repo.resolve() != repo or not (repo / ".git").is_dir() or (repo / ".git").is_symlink():
        raise ValueError("Use a standalone personal Git checkout without symlinks.")
    projects = config["projects"]
    if projects.get(name, str(repo)) != str(repo) or len(projects.keys() | {name}) > 127:
        raise ValueError("Project name already used or project limit reached.")
    subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "refs/remotes/origin/" + branch + "^{commit}"],
                   stdout=subprocess.DEVNULL, check=True)
    projects[name] = str(repo)
    config.setdefault("branches", {})[name] = branch


def public_project(config, name):
    repo = Path.home() / ".local/share/workspace-worker/projects" / name
    if name in config["projects"] and config["projects"][name] != str(repo):
        print(name, "already mapped to a custom checkout. Keeping that mapping. Fetch updates there.")
        return
    if repo.resolve() != repo:
        raise ValueError("Use a private location without symlinks.")
    url = "https://github.com/Agent-Fundamental/" + ticket.REPOS[name] + ".git"
    if not repo.exists():
        repo.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--no-checkout", "--depth=1", "--branch", "main", url, repo], check=True)
    git = ["git", "-C", repo]
    if (repo / ".git").is_symlink() or not (repo / ".git").is_dir() or subprocess.check_output(
            [*git, "remote", "get-url", "origin"], text=True).strip() != url:
        raise ValueError("Unexpected project origin.")
    def fetch(branch):
        subprocess.run([*git, "fetch", "--depth=1", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], check=True)
    branch = "main"
    fetch(branch)
    if name == "workspace" and not subprocess.check_output([*git, "ls-tree", "origin/main", "worker.py"]):
        branch = "feat/workspace-core"
        fetch(branch)
    register(config, name, repo, branch)
    print(name, "origin/" + branch, subprocess.check_output([*git, "rev-parse", "--short", "origin/" + branch], text=True).strip())


def startup(enable):
    distro = os.environ.get("WSL_DISTRO_NAME", "")
    user = pwd.getpwuid(os.getuid()).pw_name
    if not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,99}", s) for s in (distro, user)):
        raise ValueError("Run this option inside your WSL distribution.")
    launcher = setup_keys.HOME / "start-pc.sh"
    script = """
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$path = Join-Path ($shell.SpecialFolders.Item('Startup')) 'Workspace PC.lnk'
$shortcut = $shell.CreateShortcut($path)
if ((Test-Path -LiteralPath $path) -and $shortcut.Description -ne 'Workspace Core PC worker') {
    throw 'Existing shortcut is not managed by Workspace Core'
}
"""
    if enable:
        worker = Path(__file__).resolve().with_name("worker.py")
        bins = [Path(sys.executable).parent]
        for tool in ("codex", "agy", "node", "git"):
            if exe := shutil.which(tool):
                bins.append(Path(exe).absolute().parent)
        path = ":".join(dict.fromkeys(map(str, bins + ["/usr/local/bin", "/usr/bin", "/bin"])))
        launch = shlex.join([sys.executable, str(worker), "pc"])
        replace(launcher, f"set -eu\nexport PATH={shlex.quote(path)}\nexec {launch}\n")
        script += rf"""
$shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\wsl.exe'
$shortcut.Arguments = '-d "{distro}" -u "{user}" --cd ~ --exec /bin/sh .config/workspace-worker/start-pc.sh'
$shortcut.Description = 'Workspace Core PC worker'
$shortcut.WindowStyle = 7
$shortcut.Save()
"""
    else:
        script += "if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }"
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True)
    if not enable:
        launcher.unlink(missing_ok=True)
    print("Windows sign-in startup", "enabled" if enable else "disabled")


def check_codex():
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "probe.txt").write_text("ok")
        try:
            check = subprocess.run(["codex", "sandbox", "-c", runner.codex_permissions(),
                                    "-P", "desk", "--", "/bin/cat", "probe.txt"],
                                   env={k: os.environ[k] for k in ("PATH", "HOME", "LANG", "USER", "TERM") if k in os.environ},
                                   cwd=folder, capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return check.returncode == 0 and check.stdout.strip() == b"ok"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--add", choices=ticket.REPOS, nargs="+", default=[])
    parser.add_argument("--project", metavar="NAME=PATH", action="append", default=[])
    parser.add_argument("--startup", choices=("on", "off"))
    args = parser.parse_args()
    if not setup_keys.HOME.is_dir() or setup_keys.HOME.resolve() != setup_keys.HOME:
        raise SystemExit("Run sh install.sh pc first. Use a private folder without symlinks.")
    with (setup_keys.HOME / "setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        configure(args)


def configure(args):
    if args.startup == "off":
        startup(False)
        if not args.add and not args.project:
            return
    path = setup_keys.HOME / "pc.json"
    if path.resolve() != path or not path.is_file() or path.stat().st_mode & 0o077:
        raise SystemExit("Run sh install.sh pc first. Keep pc.json private (0600).")
    config = json.loads(path.read_text())
    setup_keys.origin(config["url"])
    if config["role"] != "pc":
        raise SystemExit("Expected the PC configuration.")
    for name in args.add:
        public_project(config, name)
    for spec in args.project:
        name, _, location = spec.partition("=")
        if not location:
            raise SystemExit("Provide a checkout path as NAME=PATH.")
        register(config, name, Path(location))
    if args.project or args.add:
        replace(path, json.dumps(config, indent=2) + "\n")
    if args.startup == "on":
        startup(True)
        if shutil.which("codex"):
            print("Codex file check:", "PASS" if check_codex() else "FAILED - check CLI installation before file tasks")
    print("PC projects:", ", ".join(["scratch", *config["projects"]]))


if __name__ == "__main__":
    main()
