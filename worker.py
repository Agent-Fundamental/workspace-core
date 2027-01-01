"""Outbound worker for a personal PC or dedicated VM. Never accepts shell commands."""
import argparse
import contextlib
import fcntl
import hashlib
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import time

import dispatch
import runner
import setup_keys
import setup_pc


def call(host, token, path, payload=None):
    conn = HTTPSConnection(host, timeout=8)
    try:
        conn.request("POST" if payload is not None else "GET", path,
                     None if payload is None else json.dumps(payload).encode(),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise OSError("Remote request declined")
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Response too large")
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Invalid response")
        return data
    finally:
        conn.close()


class StopUnconfirmed(ValueError):
    pass


def bridge(config, job, beat, result, deadline):
    machine = config["machine"]
    if not re.fullmatch(r"[\w-]{1,128}", machine, re.ASCII):
        raise ValueError("Invalid machine")
    def stopped():
        return time.monotonic() >= deadline or beat() or time.monotonic() >= deadline
    if stopped():
        return "cancelled"
    def hub(path, payload=None):
        return call("cc.khoindq.com", config["hub_token"], "/api/sessions" + path, payload)
    session = hub("", dict(machine_id=machine, chat=True, mode="normal", effort="",
                           model=config["models"].get("claude", "")))
    sid = session["id"]
    if not isinstance(sid, str) or not re.fullmatch("[a-zA-Z0-9_]{1,128}", sid) or str(session.get("machine_id", "")) != machine:
        raise ValueError("Unrecognized CC Hub session")
    path = "/" + sid
    interrupt = True
    sent = False
    def verified_state(retry=False):
        nonlocal interrupt
        previous = result.get("output", "")
        result["output"] = "Unverified CC Hub session " + sid
        try:
            state = hub(path)
        except (OSError, HTTPException):
            if not retry:
                raise
            state = hub(path)
        if str(state.get("machine_id", "")) != machine or state.get("id") != sid:
            interrupt = False
            if sent:
                raise StopUnconfirmed("CC Hub session changed")
            raise ValueError("CC Hub session changed")
        result["output"] = previous
        return state
    verified_state()
    result["output"] = link = "https://cc.khoindq.com/#/s/" + sid + "\n"
    try:
        if stopped():
            return "cancelled"
        sent = True
        hub(path + "/send", dict(text=job["prompt"], file_ids=[], queue=False, voice=False))
        while time.monotonic() < deadline:
            if stopped():
                return "cancelled"
            time.sleep(3)
            if time.monotonic() >= deadline:
                return "cancelled"
            state = verified_state()
            messages = hub(path + "/items")["items"]
            replies = [m["text"] for m in messages if m["kind"] == "assistant" and isinstance(m.get("text"), str)]
            result["output"] = link + runner.clean("\n".join(replies))[-11600:]
            if state["status"] in ("ended", "error") or any(m["kind"] == "error" for m in messages):
                return "failed"
            if state["status"] == "idle" and replies and not state.get("bg"):
                interrupt = False
                return "done"
        return "cancelled"
    finally:
        if interrupt:
            try:
                verified_state(retry=True)
                hub(path + "/interrupt", {})
                if sent:
                    state = verified_state(retry=True)
                    if state.get("status") not in ("idle", "ended", "error") or state.get("bg"):
                        raise StopUnconfirmed("CC Hub session still active")
            except StopUnconfirmed:
                raise
            except Exception as exc:
                if sent:
                    raise StopUnconfirmed("Cannot confirm CC Hub stop") from exc
                result["output"] += "\nNo prompt sent. Check the empty session in CC Hub."


def safe_output(text, config):
    if "\0" in text:
        return "[redacted]"
    for key in ("key", "hub_token"):
        if config.get(key):
            text = text.replace(config[key], "[redacted]")
    text = dispatch.KEY_TEXT.sub("[redacted]", runner.clean(text))
    # Clipping can turn a longer identifier into a key-shaped suffix.
    if len(text) > 12000:
        text = dispatch.KEY_TEXT.sub("[redacted]", runner.clean(text[-12000:]))[-12000:]
    return text


def receive(raw, result, config=None):
    try:
        event = json.loads(raw)
        msg = event.get("item") or {}
        usage = None
        text = ""
        if event.get("type") == "item.completed" and msg.get("type") == "agent_message":
            text = msg["text"]
        elif event.get("type") == "turn.completed":
            usage = event.get("usage")
        elif event.get("event") == "result":
            reply = event["result"]
            if reply["status"] != "SUCCESS":
                raise RuntimeError("Agent failed")
            text, usage = reply["response"], reply.get("usage")
        elif event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError("Agent failed")
            text, usage = event["result"], event.get("usage")
            result["usd"] = event.get("total_cost_usd")
        if text:
            result["output"] = (result["output"] + safe_output(text, config or {}) + "\n")[-12000:]
        if detail := runner.token_usage(usage):
            if event.get("type") == "turn.completed" and "usage" in result:
                previous = result["usage"]
                for field, count in detail.items():
                    prior = previous[field]
                    detail[field] = None if prior is None or count is None else prior + count
                if detail["input"] + detail["output"] >= 2**63:
                    return
            result["tokens"] = detail["input"] + detail["output"]
            result["usage"] = detail
    except (ValueError, AttributeError, KeyError, TypeError):
        return


def refresh(repo, project, branch, checkpoint, deadline):
    branch, cmd = setup_pc.project_fetch(repo, project, branch)
    # One pc.lock per home. Linked worktrees and other users can fetch concurrently.
    ref = "refs/worktree/workspace-worker/" + hashlib.sha256(os.fsencode(Path.home())).hexdigest()[:24]
    cmd.append(f"+refs/heads/{branch}:{ref}")
    env = dict(runner.pc_git_env(), GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_ASKPASS="/bin/false", SSH_ASKPASS="/bin/false", SSH_ASKPASS_REQUIRE="never")
    checkpoint()
    # A shallow remote can skip a ref update even when Git exits successfully.
    subprocess.run(["git", "-C", repo, "update-ref", "--no-deref", "-d", ref], check=True, timeout=5,
                   env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    checkpoint()
    with subprocess.Popen(cmd, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            with subprocess.Popen([sys.executable, "-ISB", "-c", runner.GUARD, str(proc.pid), str(deadline), "git"],
                                  stdin=subprocess.PIPE, env={}, start_new_session=True) as guard:
                while proc.poll() is None:
                    if guard.poll() is not None:
                        raise ValueError("Fetch guard stopped")
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        checkpoint()
        finally:
            if proc.poll() is None:
                runner.notify_group(proc, signal.SIGKILL)
    checkpoint()
    if proc.returncode or subprocess.run(["git", "-C", repo, "show-ref", "--verify", "--quiet", ref],
                                        env=env, timeout=5, stderr=subprocess.DEVNULL).returncode:
        raise ValueError("Fetch failed")
    return ref


def execute(config, job, beat, result, deadline):
    root = Path.home() / ".local/share/workspace-worker" / job["id"]
    root.mkdir(mode=0o700, parents=True)
    project = job["project"]
    repo = None if project == "scratch" else Path(config["projects"][project]).expanduser()
    ref = None
    next_update = 0
    class Stopped(Exception):
        pass
    def checkpoint():
        nonlocal next_update
        now = time.monotonic()
        if now >= deadline:
            raise Stopped
        if now >= next_update:
            if beat() or time.monotonic() >= deadline:
                raise Stopped
            next_update = time.monotonic() + 4
    try:
        checkpoint()
        if repo:
            try:
                branch = config.get("branches", {}).get(project, "main")
                ref = refresh(repo, project, branch, checkpoint, deadline)
            except (OSError, ValueError, subprocess.SubprocessError):
                result["output"] = "Project refresh failed. Check the PC network, origin and branch. No agent started."
                return "failed"
        base = runner.snapshot(repo, root, source_ref=ref, checkpoint=checkpoint)
    except Stopped:
        return "cancelled"
    agent = job["agent"]
    model = config["models"].get(agent, runner.modes.DEFAULTS[agent])
    if model and not re.fullmatch(r"[a-zA-Z0-9][\w.:/-]{0,99}", model):
        raise ValueError("Invalid model")
    if agent == "claude":
        argv = ["claude", "-p", "--model", model, "--tools", "", "--no-session-persistence",
                "--disable-slash-commands", "--strict-mcp-config", "--permission-mode", "dontAsk",
                "--output-format", "json"]
        data = "[WORKER] Text only. No tools or delegation.\n" + job["prompt"]
    else:
        runner.MODELS = {agent: model}
        argv, data = runner.command(dict(agent=agent, events=[dict(text=job["prompt"])]), pc=True)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "USER", "TERM") if k in os.environ}
    if beat() or time.monotonic() >= deadline:
        return "cancelled"
    with (root / "prompt").open("w+") as stream, selectors.DefaultSelector() as selector:
        stream.write(data)
        stream.seek(0)
        proc = subprocess.Popen(argv, stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=root / "files", env=env, start_new_session=True)
        guard = None
        try:
            guard = subprocess.Popen([sys.executable, "-ISB", "-c", runner.GUARD, str(proc.pid), str(deadline)],
                                     stdin=subprocess.PIPE, env=env, start_new_session=True)
            selector.register(proc.stdout, selectors.EVENT_READ)
            next_update = time.monotonic() + 4
            pending = b""
            while time.monotonic() < deadline:
                if time.monotonic() >= next_update:
                    if beat():
                        return "cancelled"
                    next_update = time.monotonic() + 4
                if not selector.select(timeout=0.5):
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    if pending:
                        receive(pending, result, config)
                    if proc.wait(timeout=3) or not result["output"]:
                        return "failed"
                    if base:
                        result["output"] = result["output"].rstrip() + "\n\n> Snapshot " + base[:12]
                    return "done"
                pending += chunk
                if len(pending) > 2_000_000:
                    return "failed"
                lines = pending.split(b"\n")
                pending = lines.pop()
                for line in lines:
                    receive(line, result, config)
            return "cancelled"
        finally:
            if guard is not None:
                guard.stdin.close()
                guard.wait()
            if guard is None or guard.returncode:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            proc.stdout.close()
            (root / "prompt").unlink(missing_ok=True)


def once(config):
    role = config["role"]
    target = role.split("-")[0]
    agents = [a for a in dispatch.AGENTS[target] if role == "hub-api" or shutil.which(runner.modes.TOOLS[a])]
    if not agents:
        raise SystemExit("Install and sign in to an agent CLI first.")
    projects = ["scratch"] + (list(config["projects"]) if role == "pc" else [])
    def send(**payload):
        if "output" in payload:
            payload["output"] = safe_output(payload["output"], config)
        retries = 3 if payload["action"] == "finish" else 0
        for attempt in range(retries + 1):
            try:
                return call(config["url"][8:], config["key"], "/worker", payload)
            except (OSError, HTTPException):
                if attempt == retries:
                    raise
                time.sleep(2 ** attempt)
    job = send(action="claim", projects=projects, agents=agents)["job"]
    if not job:
        return False
    if (job["target"] != target or job["agent"] not in agents or job["project"] not in projects
            or not re.fullmatch("[0-9a-f]{32}", job["id"]) or not 1 <= job["minutes"] <= 60
            or not 0 < len(job["prompt"]) <= 4000):
        raise ValueError("Invalid job")
    result = dict(id=job["id"], lease=job["lease"], output="")
    def beat():
        return send(action="beat", **{k: v for k, v in result.items() if k != "usage"})["stop"] is not False
    deadline = time.monotonic() + 60 * job["minutes"]
    halt = False
    try:
        status = (bridge if role == "hub-api" else execute)(config, job, beat, result, deadline)
    except StopUnconfirmed:
        result["output"] += "\nStop unconfirmed. Check the session in CC Hub."
        status, halt = "failed", True
    except Exception:
        status = "failed"
    if time.monotonic() >= deadline and not (role == "hub-api" and status == "failed"):
        status = "cancelled"
    if not result["output"] and status == "failed":
        result["output"] = "Check worker login, model and project configuration."
    if job.get("usage_version") != 1:
        result.pop("usage", None)
    try:
        send(action="finish", status=status, **result)
    finally:
        if halt:
            raise SystemExit("Stop unconfirmed. Check the CC Hub session before restarting the bridge.") from None
    print(job["id"], status, flush=True)
    return True


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=["pc", "hub", "hub-api"])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    path = setup_keys.HOME / (args.role + ".json")
    if path.resolve() != path or path.stat().st_mode & 0o077:
        raise SystemExit("Require a private worker configuration (mode 0600).")
    config = json.loads(path.read_text())
    setup_keys.origin(config["url"])
    if config["role"] != args.role or not re.fullmatch("[a-zA-Z0-9_-]{43}", config["key"]):
        raise SystemExit("Invalid configuration.")
    if args.role == "hub-api" and (not re.fullmatch(r"[\w-]{1,128}", config.get("machine", ""), re.ASCII)
                                   or not config.get("hub_token") or config["hub_token"] == config["key"]):
        raise SystemExit("Set a dedicated machine ID and a separate CC Hub API token before claiming jobs.")
    lock = (setup_keys.HOME / (args.role.split("-")[0] + ".lock")).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Worker already running for this target.") from None
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        try:
            if once(config):
                if args.once:
                    return
                continue
        except (HTTPException, OSError, ValueError, KeyError):
            if args.once:
                raise SystemExit("Check HTTPS origin, worker key and service status.") from None
            print("Worker disconnected. Retrying.", flush=True)
        if args.once:
            return
        time.sleep(12)


if __name__ == "__main__":
    main()
