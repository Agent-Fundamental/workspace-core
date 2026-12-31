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
    branch, _ = project_fetch(repo, name, branch)
    projects = config["projects"]
    if projects.get(name, str(repo)) != str(repo) or len(projects.keys() | {name}) > 127:
        raise ValueError("Project name already used or project limit reached.")
    subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "refs/remotes/origin/" + branch + "^{commit}"],
                   stdout=subprocess.DEVNULL, check=True, env=runner.pc_git_env())
    projects[name] = str(repo)
    config.setdefault("branches", {})[name] = branch


def public_path(name):
    return Path.home() / ".local/share/workspace-worker/projects" / name


def public_url(name):
    return "https://github.com/Agent-Fundamental/" + ticket.REPOS[name] + ".git"


def project_fetch(repo, name, branch):
    managed = name in ticket.REPOS and repo == public_path(name)
    gitdir = repo / ".git"
    if repo.resolve() != repo or gitdir.is_symlink() or not (gitdir.is_dir() or (not managed and gitdir.is_file())):
        raise ValueError("Invalid project directory.")
    git = ["git", "-C", repo]
    env = runner.pc_git_env()
    top = subprocess.check_output([*git, "rev-parse", "--show-toplevel"], env=env, stderr=subprocess.DEVNULL, timeout=5)
    if top != os.fsencode(repo) + b"\n":
        raise ValueError("Unexpected project root.")
    if gitdir.is_file():
        linked = subprocess.check_output([*git, "worktree", "list", "--porcelain", "-z"],
                                         env=env, stderr=subprocess.DEVNULL, timeout=5)
        if b"worktree " + os.fsencode(repo) not in linked.split(b"\0"):
            raise ValueError("Unregistered project worktree.")
    origin = subprocess.check_output([*git, "remote", "get-url", "origin"], env=env, stderr=subprocess.DEVNULL, timeout=5)
    if managed:
        if origin.strip() != public_url(name).encode():
            raise ValueError("Unexpected project origin.")
        # Older PC installations tracked a temporary feature branch before the first release.
        if name == "workspace" and branch == "feat/workspace-core":
            branch = "main"
    subprocess.run([*git, "check-ref-format", "refs/heads/" + branch], check=True, timeout=5, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cmd = [*git, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--refmap="]
    if managed:
        cmd.extend(["--depth=1", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"])
    else:
        # A developer's origin ref also protects their future push --force-with-lease.
        cmd.append("origin")
    return branch, cmd


def public_project(config, name):
    repo = public_path(name)
    if name in config["projects"] and config["projects"][name] != str(repo):
        print(name, "already mapped to a custom checkout. Keeping that mapping.")
        return
    if repo.resolve() != repo:
        raise ValueError("Use a private location without symlinks.")
    url = public_url(name)
    if not repo.exists():
        repo.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--no-checkout", "--depth=1", "--branch", "main", url, repo],
                       check=True, env=runner.pc_git_env())
    branch, cmd = project_fetch(repo, name, "main")
    subprocess.run(cmd, check=True, env=runner.pc_git_env())
    register(config, name, repo, branch)
    print(name, "origin/" + branch, subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "--short", "origin/" + branch], text=True, env=runner.pc_git_env()).strip())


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
