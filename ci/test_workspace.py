import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time

import httpx
import pytest

import desk
import dispatch
import gateway
import modes
import setup_pc
import worker
import ticket


JOB = dict(action="create", id="a" * 32, target="pc", project="scratch", agent="codex",
           minutes=2, due=0, prompt="Summarize")
CLAIM = dict(action="claim", projects=["scratch"], agents=["codex"])


def test_large_wallpaper_in_chrome(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which(
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome:
        pytest.skip("Requires Chrome or Chromium")
    web = Path(__file__).resolve().parents[1] / "web"
    html = (web / "index.html").read_text().replace('="/', '="' + web.as_uri() + '/')
    html = html.replace("<head>", """<head><script>
      document.documentElement.setAttribute('data-web', '');
      window.fetch = async () => ({ok: true, json: async () => ({
        jobs: [], targets: {pc: {enabled:true, online:true, projects:['scratch'], agents:['codex']},
                            hub: {enabled:false, online:false, projects:['scratch'], agents:['claude']}},
        budget: {used:0, limit:120}, items: [], projects:['scratch']
      })});
    </script>""")
    page = tmp_path / "appearance.html"
    page.write_text(html.replace("</body>", """<script>
      addEventListener('load', () => {
        const data = 'data:image/png;base64,' + 'A'.repeat(4500000);
        applyAppearance({lang:'en', wallpaper:data});
        const hasImage = selector => getComputedStyle(document.querySelector(selector)).backgroundImage.includes(data);
        const ok = document.querySelector('#remote-view .rq-budget')?.textContent.includes('0 / 120')
          && document.querySelector('#remote-view .rq-composer select')?.value === 'pc'
          && hasImage('#wallpaper') && hasImage('.swatch');
        showImage('wallpaper', '');
        if (ok && !hasImage('#wallpaper') && !hasImage('.swatch')) document.title = 'wallpaper passed';
      });
    </script></body>"""))
    result = subprocess.run([chrome, "--headless", "--disable-background-networking",
                             f"--user-data-dir={tmp_path / 'chrome'}", "--dump-dom", page.as_uri()],
                            capture_output=True, timeout=30, check=True)
    assert b"<title>wallpaper passed</title>" in result.stdout


def test_web_boundaries_and_restart(tmp_path, monkeypatch):
    origin = "https://desk.example.org"
    for name in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_EMAIL"):
        monkeypatch.delenv("WORKSPACE_GOOGLE_" + name, raising=False)
    keys = {role: secrets.token_urlsafe(32) for role in ("owner", "hub", "pc")}
    for k, v in keys.items():
        monkeypatch.setenv(f"WORKSPACE_{k.upper()}_HASH", hashlib.sha256(v.encode()).hexdigest())
    monkeypatch.setenv("WORKSPACE_ORIGIN", origin)
    monkeypatch.setenv("WORKSPACE_DATA", str(tmp_path))
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(desk, "LOCAL", tmp_path)
    monkeypatch.setattr(desk.runner, "DATA", tmp_path)
    headers = {"x-forwarded-proto": "https", "origin": origin, "x-desk": "1"}

    async def run(restart):
        transport = httpx.ASGITransport(app=gateway.create())
        async with httpx.AsyncClient(transport=transport, base_url=origin, headers=headers) as user:
            assert 'id="google" hidden' in (await user.get("/")).text
            assert (await user.post("/api/library", json={})).status_code == 401
            assert (await user.get("/office")).status_code == 401
            assert (await user.post("/api/login", json={"key": keys["pc"]})).status_code == 401
            login = await user.post("/api/login", json={"key": keys["owner"]})
            assert login.is_success and "HttpOnly" in login.headers["set-cookie"]
            preview = await user.get("/office")
            assert preview.status_code == 200
            assert "sandbox allow-scripts" in preview.headers["content-security-policy"]
            assert "script-src 'self'" not in preview.headers["content-security-policy"]
            assert (await user.post("/api/jobs", json={}, headers={"origin": "https://wrong.example.org"})).status_code == 403
            for route in ("fleet", "hub"):
                assert (await user.post("/api/" + route, json={})).status_code == 404
            if restart:
                result = await user.post("/api/draft", json={"id": "b" * 32})
                assert result.json()["draft"]["body"] == "Example"
                library = (await user.post("/api/library", json={})).json()
                assert library["revision"] == 2 and library["profile"] == "# Owner\nUpdated"
                assert library["filenames"] == ["knowledge/code.md", "profile.md"]
                assert library["knowledge"] == [{"title": "Code", "body": "Private rules"}]
                return
            files = {"profile.md": "# Owner\r\n" + "x" * 3992, "knowledge/code.md": "# Code\r\n\r\nPrivate rules\r\n"}
            sync = dict(action="sync", revision=0, files=files)
            for invalid in ({"sources.md": "# Sources\nPrivate"}, {"knowledge/../private.md": "# Data\nValue"},
                            {"knowledge/sk-abcdefghijklmnop.md": "# Example\nText"},
                            {"profile.md": "# Long\n" + "x" * 4000},
                            {"profile.md": "# Owner\n" + keys["pc"]}, {"knowledge/code.md": "# Empty"}):
                assert (await user.post("/api/library", json=dict(sync, files=files | invalid))).status_code == 400
            (tmp_path / "profile.md").touch()
            assert (await user.post("/api/library", json={"action": "snapshot"})).status_code == 409
            (tmp_path / "profile.md").write_bytes(b"\xff")
            assert (await user.post("/api/library", json=sync)).status_code == 409
            (tmp_path / "profile.md").unlink()
            (tmp_path / "Profile.md").touch()
            assert (await user.post("/api/library", json={})).is_success
            expect = 409 if (tmp_path / "profile.md").exists() else 200
            assert (await user.post("/api/library", json={"action": "snapshot"})).status_code == expect
            (tmp_path / "Profile.md").unlink()
            (tmp_path / "knowledge").symlink_to(tmp_path / "missing")
            assert (await user.post("/api/library", json=sync)).status_code == 409
            (tmp_path / "knowledge").unlink()
            (tmp_path / "knowledge").touch()
            assert (await user.post("/api/library", json={})).is_success
            assert (await user.post("/api/library", json=sync)).status_code == 409
            (tmp_path / "knowledge").unlink()
            initial = (await user.post("/api/library", json=sync)).json()
            assert initial["revision"] == 1 and initial["profile"] == "# Owner\n" + "x" * 3992
            snapshot = (await user.post("/api/library", json={"action": "snapshot"})).json()
            assert snapshot == {"revision": 1, "files": {k: v.replace("\r\n", "\n") for k, v in files.items()}}
            sync["revision"] = 1
            assert (await user.post("/api/library", json=sync)).json()["revision"] == 1
            renamed = {"profile.md": files["profile.md"], "knowledge/new.md": "# New\nOther"}
            assert (await user.post("/api/library", json=dict(sync, files=renamed))).status_code == 409
            files["profile.md"] = "# Owner\nUpdated"
            assert (await user.post("/api/library", json=sync)).json()["revision"] == 2
            assert (await user.post("/api/library", json=sync)).status_code == 409
            (tmp_path / "pending.md").touch()
            disk = (await user.post("/api/library", json={})).json()
            assert disk["revision"] is None and not disk["profile"] and not disk["knowledge"]
            assert (await user.post("/api/library", json=dict(sync, revision=2))).status_code == 409
            (tmp_path / "pending.md").unlink()
            assert (await user.post("/api/inventory", json={"action": "list"})).json()["items"] == []
            draft = dict(id="b" * 32, rev=0, title="Title", summary="", slug="example", body="Example", kind="Note")
            assert (await user.post("/api/save", json=draft)).is_success
            assert (await user.post("/api/save", json=draft)).status_code == 409
            note = dict(action="propose", project="scratch", title="Rule", body="Test note", source="test", kind="memory")
            assert (await user.post("/api/inventory", json=dict(note, body=keys["hub"]))).status_code == 400
            ident = (await user.post("/api/inventory", json=note)).json()["item"]["id"]
            payload = dict(JOB, notes=[ident])
            assert (await user.post("/api/jobs", json=payload)).status_code == 400
            assert (await user.post("/api/inventory", json=dict(action="approve", id=ident, rev=1))).is_success
            assert (await user.post("/api/jobs", json=payload)).is_success
            with closing(desk.connect()) as db:
                assert db.execute("DELETE FROM dispatch_notes WHERE job_id=?", (payload["id"],)).rowcount == 1
                db.commit()
            assert (await user.post("/api/jobs", json=payload)).is_success
            assert (await user.post("/api/inventory", json=dict(action="retire", id=ident, rev=2))).is_success
            retry = await user.post("/api/jobs", json=payload)
            assert retry.is_success and len(retry.json()["jobs"]) == 1
            for change in (dict(prompt="Other"), dict(notes=[]), dict(id="f" * 32), dict(minutes=3)):
                assert (await user.post("/api/jobs", json=dict(payload, **change))).status_code == 400
            assert (await user.post("/worker", json=CLAIM)).status_code == 401
            assert (await user.post("/api/logout", json={})).is_success
            assert (await user.post("/api/library", json={})).status_code == 401
        async with httpx.AsyncClient(transport=transport, base_url=origin, headers={"x-forwarded-proto": "https"}) as pc:
            for role, code in (("owner", 401), ("hub", 400), ("pc", 200)):
                reply = await pc.post("/worker", json=CLAIM, headers={"authorization": "Bearer " + keys[role]})
                assert reply.status_code == code
            assert "Test note" in reply.json()["job"]["prompt"]
            assert "Private rules" not in reply.text and "Updated" not in reply.text

    previous = os.umask(0o077)
    try:
        asyncio.run(run(False))
        asyncio.run(run(True))
    finally:
        os.umask(previous)


def test_schedule_limit_lease_and_loss(monkeypatch):
    with closing(sqlite3.connect(":memory:")) as db:
        start = int(time.time())
        monkeypatch.setattr(dispatch.time, "time", lambda: start)
        dispatch.request(db, dict(JOB, due=start + 30), {"pc"})
        assert dispatch.worker(db, "pc", CLAIM)["job"] is None
        monkeypatch.setattr(dispatch.time, "time", lambda: start + 31)
        monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "1")
        assert dispatch.worker(db, "pc", CLAIM)["job"] is None
        monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "2")
        job = dispatch.worker(db, "pc", CLAIM)["job"]
        beat = dict(action="beat", id=job["id"], lease=job["lease"])
        with pytest.raises(ValueError):
            dispatch.worker(db, "hub", beat)
        dispatch.request(db, dict(action="cancel", id=job["id"]), {"pc"})
        assert dispatch.worker(db, "pc", beat)["stop"]
        monkeypatch.setattr(dispatch.time, "time", lambda: start + 150)
        assert dispatch.request(db, dict(action="list"), {"pc"})["jobs"][0]["status"] == "lost"
        assert dispatch.worker(db, "pc", CLAIM)["job"] is None


def test_guards(tmp_path):
    assert ticket.rendered("a", "a") == "a\n"
    assert ticket.rendered("a", "a\r\n") == "a\r\n"
    check = subprocess.run([sys.executable, "ci/check_runtime.py", "unknown"], capture_output=True)
    assert check.returncode and b"Unknown runtime check" in check.stderr
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"],
                          start_new_session=True) as agent:
        with subprocess.Popen([sys.executable, "-ISB", "-c", worker.runner.GUARD, str(agent.pid),
                               str(time.monotonic() + 0.1)], stdin=subprocess.PIPE) as guard:
            assert guard.wait(timeout=4) == 0
            assert agent.wait(timeout=2) < 0


def test_ticket_rejects_bare_key_before_publication(tmp_path, monkeypatch):
    text, name, base = "# Title\n" + "X" * 43, "doc.md", "a" * 40
    assert not ticket.check(text, "", name, tmp_path)[0]
    for folder in ("before", "files"):
        (tmp_path / folder).mkdir()
    (tmp_path / "files" / name).write_text(text)
    monkeypatch.setattr(ticket.delivery, "_api", lambda *a: pytest.fail("Unexpected GitHub request"))
    job = dict(project="workspace", target=name, base=base, approval="approved",
               digest=ticket.digest(name, base, "", text))
    with pytest.raises(ValueError):
        ticket.pull_request(job, tmp_path)


@pytest.mark.parametrize("stop", [True, False])
def test_snapshot_renews_lease_and_checks_deadline(tmp_path, monkeypatch, stop):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(worker, "refresh", lambda *args: "refs/workspace-worker/snapshot")
    beats, now = [], [1]
    monkeypatch.setattr(worker.time, "monotonic", lambda: now[0])
    def beat():
        beats.append(now[0])
        return stop and len(beats) == 2
    def git(argv, **kwargs):
        now[0] += 5
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == "" and kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        return b"abc" if "rev-parse" in argv else b"100644 blob abc 1\tx.py\0"
    monkeypatch.setattr(subprocess, "check_output", git)
    job = dict(JOB, project="example")
    assert worker.execute(dict(projects={"example": str(tmp_path)}), job, beat, {}, 10) == "cancelled"
    assert beats == [1, 6]


@pytest.mark.parametrize("managed", [True, False])
def test_pc_refresh_before_each_job(tmp_path, monkeypatch, managed):
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    upstream = home / "upstream"
    repo = setup_pc.public_path("workspace") if managed else home / "custom"
    branch = "main" if managed else "review"
    def git(*args):
        return subprocess.check_output(["git", *args], text=True, env=worker.runner.pc_git_env()).strip()
    git("init", "-q", "-b", branch, upstream)
    def commit(text):
        (upstream / "version.md").write_text(text)
        git("-C", upstream, "add", "version.md")
        git("-C", upstream, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", text)
        return git("-C", upstream, "rev-parse", "HEAD")
    original = commit("old")
    git("clone", "-q", upstream.as_uri(), repo)
    if not managed:
        git("-C", repo, "worktree", "add", "-q", "--detach", home / "linked")
        repo = home / "linked"
    monkeypatch.setattr(setup_pc, "public_url", lambda name: upstream.as_uri())
    (repo / "version.md").write_text("local edit")
    config = dict(projects={}, models={})
    setup_pc.register(config, "workspace", repo, branch)
    if managed:
        config["branches"]["workspace"] = "feat/workspace-core"
    monkeypatch.setattr(worker.runner, "MODELS", {})
    read_version = """printf '{"type":"item.completed","item":{"type":"agent_message","text":"%s"}}\\n' "$(cat version.md)" """
    monkeypatch.setattr(worker.runner, "command", lambda job, *, pc: (["sh", "-c", read_version], ""))
    snapshot = worker.runner.snapshot
    def concurrent_fetch(*args, **kwargs):
        if not managed:
            assert git("-C", repo, "rev-parse", "origin/" + branch) == original
            git("-C", repo, "replace", kwargs["source_ref"], original)
        git("-C", repo, "update-ref", "refs/remotes/origin/" + branch, original)
        return snapshot(*args, **kwargs)
    monkeypatch.setattr(worker.runner, "snapshot", concurrent_fetch)
    monkeypatch.setenv("GIT_DIR", str(home / "unrelated" / ".git"))

    def run(index):
        result = {"output": ""}
        status = worker.execute(config, dict(JOB, project="workspace", id=f"{index:032x}"),
                                lambda: False, result, time.monotonic() + 30)
        return status, result["output"]

    for index in (1, 2):
        new = commit(f"update {index}")
        assert run(index) == ("done", f"update {index}\n\n> Snapshot {new[:12]}")
        assert git("-C", repo, "rev-parse", "HEAD") == original
        assert (repo / "version.md").read_text() == "local edit"
    with monkeypatch.context() as skipped:
        skipped.setattr(setup_pc, "project_fetch", lambda *args: (branch, [sys.executable, "-c", "pass"]))
        status, output = run(6)
        assert status == "failed" and "No agent started" in output
        assert not (home / ".local/share/workspace-worker" / f"{6:032x}" / "files").exists()
    with monkeypatch.context() as restricted:
        policy = home / "policy"
        policy.write_text("[protocol \"file\"]\n\tallow = never\n")
        restricted.setenv("GIT_CONFIG_GLOBAL", str(policy))
        assert run(5)[0] == "failed"
    upstream.rename(home / "offline")
    status, output = run(3)
    assert status == "failed" and "refresh failed" in output and str(home) not in output
    assert not (home / ".local/share/workspace-worker" / f"{3:032x}" / "files").exists()
    if managed:
        git("-C", repo, "remote", "set-url", "origin", (home / "offline").as_uri())
        assert run(4)[0] == "failed"
    else:
        (repo / "nested/.git").mkdir(parents=True)
        with pytest.raises((ValueError, subprocess.CalledProcessError)):
            setup_pc.project_fetch(repo / "nested", "example", branch)


def test_pc_cancel_during_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "unrelated"))
    subprocess.run(["git", "init", "-q", tmp_path], check=True, env=worker.runner.pc_git_env())
    assert not (tmp_path / "unrelated").exists()
    marker = tmp_path / "stopped"
    script = """import os, signal, sys, time
from pathlib import Path
assert os.environ['GIT_ASKPASS'] == '/bin/false' and os.environ['GIT_TERMINAL_PROMPT'] == '0'
def stop(*args):
    Path(sys.argv[1]).touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
time.sleep(30)
"""
    monkeypatch.setattr(setup_pc, "project_fetch", lambda *args: ("main", [sys.executable, "-c", script, marker]))
    monkeypatch.setattr(worker.runner, "snapshot", lambda *a, **kw: pytest.fail("Unexpected snapshot"))
    config = dict(projects={"example": str(tmp_path)})
    assert worker.execute(config, dict(JOB, project="example"), lambda: False, {},
                          time.monotonic() + 0.5) == "cancelled"
    assert marker.exists()


def test_pc_redacts_before_output_limit():
    result = {"output": ""}
    key = secrets.token_urlsafe(32)
    event = dict(type="item.completed", item=dict(type="agent_message", text=key + " " * 11970 + "ok"))
    worker.receive(json.dumps(event), result, {"key": key})
    assert key[-12:] not in result["output"] and result["output"].endswith("ok\n")
    text = "a" * 65 + " " + "x." * 5966 + ".\n\nSnapshot 0123456789ab"
    assert len(text) == 12022
    clipped = worker.safe_output(text, {})
    assert dispatch._text(clipped, 12000).endswith("Snapshot 0123456789ab")
    footer = "\n\n> Snapshot 0123456789ab"
    assert worker.safe_output("password:" + footer, {}).endswith(footer)
    line = "a" * len(footer) + "Bearer " + "x" * 12 + "\n"
    clipped = worker.safe_output(line.ljust(12000, ".") + footer, {})
    assert dispatch._text(clipped, 12000).endswith(footer)


def test_codex_usage_counts_all_turns():
    result = {}
    counts = dict(input_tokens=12, output_tokens=2, cached_input_tokens=5)
    for _ in range(2):
        worker.receive(json.dumps(dict(type="turn.completed", usage=counts)), result)
    assert result == dict(tokens=28, usage=dict(input=24, output=4, cached=10))
    del counts["cached_input_tokens"]
    worker.receive(json.dumps(dict(type="turn.completed", usage=counts)), result)
    assert result == dict(tokens=42, usage=dict(input=36, output=6, cached=None))


def test_pc_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    executable = tmp_path / "codex"
    executable.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$HOME/args\"\nread -r line; printf '%s' \"$line\" > \"$HOME/first\"\nprintf '%s\\n' " +
                          """'{"type":"item.completed","item":{"type":"agent_message","text":"Ready KEY test"}}' """.replace("KEY", "x"*43) +
                          """'{"type":"turn.completed","usage":{"input_tokens":70,"cached_input_tokens":50,"output_tokens":5}}'\n""")
    executable.chmod(0o700)
    monkeypatch.setattr(worker.runner, "MODELS", {})
    with closing(sqlite3.connect(":memory:")) as db:
        attempts = []
        def simulate(host, key, path, payload):
            response = dispatch.worker(db, "pc", payload)
            attempts.append(payload["action"])
            if attempts.count("finish") == 1:
                raise OSError("Response lost")
            return response
        monkeypatch.setattr(worker, "call", simulate)
        monkeypatch.setattr(worker.time, "sleep", lambda _: None)
        dispatch.request(db, JOB, {"pc"})
        assert worker.once(dict(role="pc", url="https://desk.example.org", key="test", projects={}, models={}))
        job = dispatch.request(db, dict(action="list"), {"pc"})["jobs"][0]
        assert job["status"] == "done" and job["output"].strip() == "Ready [redacted] [redacted]"
        assert job["tokens"] == 75 and job["usage"] == dict(input=70, output=5, cached=50)
        assert attempts.count("claim") == 1 and attempts.count("finish") == 2
        params = dict(agent="codex", events=[dict(text="test")])
        command = worker.runner.command(params)[0]
        assert "-p" not in command and "features.apps=false" in command
        assert "model_auto_compact_token_limit=150000" in command
        pc = (tmp_path / "args").read_text().splitlines()
        assert (tmp_path / "first").read_text().startswith("[WORKER]")
        assert {"--ignore-user-config", "--ephemeral", 'model_reasoning_effort="medium"',
                "features.hooks=false", "features.apps=false", "features.plugins=false", "agents.enabled=false",
                "features.multi_agent=false", "features.skip_host_skill_discovery=true", "features.skill_search=false",
                "model_auto_compact_token_limit=150000", 'default_permissions="desk"', worker.runner.codex_permissions()} <= set(pc)
        instructions, = [arg for arg in pc if arg.startswith("model_instructions_file=")]
        assert Path(json.loads(instructions.split("=", 1)[1])).samefile(Path(worker.__file__).with_name("pc-worker.md"))
        assert instructions not in command and "-m" not in pc and "-p" not in pc
        (tmp_path / ".codex").mkdir()
        (tmp_path / ".codex/worker.config.toml").touch()
        assert "-p" in worker.runner.command(params)[0]
        assert worker.runner.command(params, pc=True)[0] == ["codex", *pc]
        worker.runner.MODELS["codex"] = "test-model"
        custom = worker.runner.command(params, pc=True)[0]
        assert custom[custom.index("-m") + 1] == "test-model"


def test_invalid_worker_output(monkeypatch):
    job = dict(JOB, target="hub", agent="claude", lease="example")
    sent = []
    def call(host, key, path, payload):
        sent.append(payload)
        return {"job": job, "stop": False}
    def bridge(config, job, beat, result, deadline):
        result["output"] = "label\0" + "a" * 43
        result.update(tokens=4, usage=dict(input=3, output=1, cached=0))
        beat()
        return "done"
    monkeypatch.setattr(worker, "call", call)
    monkeypatch.setattr(worker, "bridge", bridge)
    worker.once(dict(role="hub-api", url="https://desk.example.org", key="test"))
    assert sent[-1]["output"] == "[redacted]"
    assert sent[-2]["tokens"] == 4 and "usage" not in sent[-2]
    assert sent[-1]["tokens"] == 4 and "usage" not in sent[-1]


def test_usage_compatibility():
    counts = dict(input_tokens=10, output_tokens=2)
    usage = worker.runner.token_usage
    assert usage(dict(counts, cache_read_input_tokens=4, cache_creation_input_tokens=1)) == dict(input=15, output=2, cached=4)
    assert usage(dict(counts, cache_read_tokens=3, total_tokens=12)) == dict(input=10, output=2, cached=3)
    assert usage(dict(counts, cache_read_tokens=3, total_tokens=15)) == dict(input=13, output=2, cached=3)
    with closing(sqlite3.connect(":memory:")) as db:
        dispatch.request(db, JOB, {"pc"})
        job = dispatch.worker(db, "pc", CLAIM)["job"]
        finish = dict(action="finish", id=job["id"], lease=job["lease"], tokens=12, status="done")
        for detail in ([], dict(input=11, output=2), dict(input=10, output=2, cached=11)):
            with pytest.raises(ValueError):
                dispatch.worker(db, "pc", dict(finish, usage=detail))
        dispatch.worker(db, "pc", finish)
        assert "usage" not in dispatch.request(db, dict(action="list"), {"pc"})["jobs"][0]


def test_linux_codex_binary_only(tmp_path, monkeypatch):
    import tomllib
    from types import SimpleNamespace
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "uname", lambda: SimpleNamespace(machine="x86_64"))
    cli = tmp_path.resolve() / "codex"
    monkeypatch.setattr(shutil, "which", lambda name: str(cli))
    package = cli.parent / "@openai/codex"
    script = package / "bin/codex.js"
    script.parent.mkdir(parents=True)
    script.touch()
    bundled = package / "node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex"
    bundled.parent.mkdir(parents=True)
    for binary in (cli, bundled):
        if binary == bundled:
            cli.unlink()
            cli.symlink_to(script)
        binary.write_bytes(b"\x7fELF")
        binary.chmod(0o700)
        policy = tomllib.loads(worker.runner.codex_permissions())["permissions"]["desk"]
        assert policy["filesystem"] == {":minimal": "read", ":workspace_roots": "write", str(binary): "read"}
        assert not policy["network"]["enabled"]
    cli.unlink()
    cli.write_text('#!/bin/sh\nexec node "$basedir/@openai/codex/bin/codex.js" "$@"\n')
    link = package / "node_modules/@openai/codex-linux-x64"
    target = cli.parent / ".pnpm/codex-linux-x64@1.0.0"
    target.parent.mkdir()
    link.rename(target)
    link.symlink_to(target, target_is_directory=True)
    assert str(bundled.resolve()) in worker.runner.codex_permissions()
    cli.unlink()
    standalone = cli.parent / "Dev's CLI (work)/codex-x86_64-unknown-linux-musl"
    standalone.parent.mkdir()
    bundled.rename(standalone)
    cli.symlink_to(standalone)
    policy = tomllib.loads(worker.runner.codex_permissions())["permissions"]["desk"]
    assert policy["filesystem"][str(standalone)] == "read"

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(type(cli), "open", denied)
    policy = tomllib.loads(worker.runner.codex_permissions())["permissions"]["desk"]
    assert policy["filesystem"] == {":minimal": "read", ":workspace_roots": "write"}


def test_pc_setup(tmp_path, monkeypatch):
    folder = tmp_path.resolve()
    monkeypatch.setattr(setup_pc.setup_keys, "HOME", folder)
    monkeypatch.setattr(setup_pc, "check_codex", lambda: True)
    path = folder / "pc.json"
    settings = dict(role="pc", key=secrets.token_urlsafe(32), url="https://desk.example.org",
                    projects={"workspace": str(folder / "custom")}, models={})
    path.write_text(json.dumps(settings))
    path.chmod(0o600)
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    with pytest.raises(ValueError):
        setup_pc.startup(True)
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu 24.04")
    scripts = []
    run = subprocess.run
    def simulate(argv, **kwargs):
        assert argv[0] == "powershell.exe" and kwargs["check"]
        scripts.append(argv[-1])
    monkeypatch.setattr(subprocess, "run", simulate)
    monkeypatch.setattr(sys, "argv", ["setup_pc.py", "--add", "workspace", "--startup", "on"])
    previous = os.umask(0o077)
    try:
        setup_pc.main()
        launch = folder / "start-pc.sh"
        run(["sh", "-n", launch], check=True)
        assert "worker.py" in launch.read_text() and settings["key"] not in launch.read_text()
        assert "Ubuntu 24.04" in scripts[-1] and settings["key"] not in scripts[-1]
        setup_pc.startup(False)
        assert not launch.exists() and "Remove-Item" in scripts[-1] and json.loads(path.read_text()) == settings
        monkeypatch.setattr(sys, "argv", ["setup_pc.py", "--project", "example="])
        with pytest.raises(SystemExit, match="NAME=PATH"):
            setup_pc.main()
    finally:
        os.umask(previous)


def test_project_snapshot_and_draft(tmp_path, monkeypatch):
    runner = worker.runner
    monkeypatch.setattr(runner, "ORG", "")
    key = secrets.token_urlsafe(32)
    def git(argv, **kwargs):
        if "rev-parse" in argv:
            assert argv[-1] == "refs/remotes/origin/example"
            return b"abc"
        if "ls-tree" in argv:
            return b"100644 blob 1 43\tprivate.md\0" + b"100644 blob 2 5\tguide.md\0"
        return key.encode() if argv[-1] == "1" else b"test_duplicate_rule_cannot_claim_two_checks"
    monkeypatch.setattr(subprocess, "check_output", git)
    runner.snapshot(tmp_path, tmp_path, branch="example")
    assert [p.name for p in (tmp_path / "files").iterdir()] == ["guide.md"]
    draft = dict(id="c" * 32, rev=1, slug="how-to-run-your-first-personal-worker-on-pc",
                 title="Guide", summary="", body="Hello", updated="2026-01-01T00:00:00Z", kind="Note")
    runner.delivery.validate(draft)
    with pytest.raises(ValueError):
        runner.delivery.validate(dict(draft, body=key))


def test_hub_bridge(monkeypatch):
    session = {"id": "id", "machine_id": "vm"}
    responses = iter([session, session, {}, dict(session, status="idle"),
                      {"items": [{"kind": "assistant", "text": "Reply"}]}])
    monkeypatch.setattr(worker, "call", lambda *args: next(responses))
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    result = {}
    config = dict(machine="vm", hub_token="test", models={})
    assert worker.bridge(config, JOB, lambda: False, result, time.monotonic() + 5) == "done"
    assert result["output"].endswith("Reply")


def test_company_profiles(tmp_path, monkeypatch):
    monkeypatch.setattr(modes, "BASE", tmp_path)
    a, settings, _ = modes.load("first")
    b, _, _ = modes.load("second")
    assert a != b and not settings["enabled"]
    with pytest.raises(ValueError):
        modes.network_check(settings)
    with pytest.raises(ValueError):
        modes.load("../escape")
    (a / "settings.json").unlink()
    (a / "settings.json").symlink_to(b / "settings.json")
    with pytest.raises(ValueError):
        modes.load("first")


def test_bridge_rejects_machine_mismatch(monkeypatch):
    paths = []

    def fake_call(host, token, path, payload=None):
        paths.append(path)
        return {"id": "id", "machine_id": "other"}

    monkeypatch.setattr(worker, "call", fake_call)

    with pytest.raises(ValueError):
        worker.bridge(
            config=dict(machine="vm", hub_token="fake", models={}),
            job=dict(prompt="public"),
            beat=lambda: False,
            result={},
            deadline=time.monotonic() + 5,
        )

    assert paths == ["/api/sessions"]


def test_hub_cancel_before_send(monkeypatch):
    paths = []

    def fake_call(host, token, path, payload=None):
        paths.append(path)
        return {"id": "id", "machine_id": "vm"}

    monkeypatch.setattr(worker, "call", fake_call)
    config = dict(machine="vm", hub_token="test", models={})
    deadline = time.monotonic() + 5
    assert worker.bridge(config, JOB, lambda: True, {}, deadline) == "cancelled"
    assert not paths
    stops = iter((False, True))
    assert worker.bridge(config, JOB, lambda: next(stops), {}, deadline) == "cancelled"
    expected = ["/api/sessions", "/api/sessions/id", "/api/sessions/id", "/api/sessions/id/interrupt"]
    assert paths == expected
    paths.clear()
    ticks = iter([0, 0, 0, 10])
    monkeypatch.setattr(worker.time, "monotonic", lambda: next(ticks))
    assert worker.bridge(config, JOB, lambda: False, {}, 5) == "cancelled"
    assert paths == expected


def test_hub_failed_cleanup_before_send_is_not_a_running_job(monkeypatch):
    def call(host, key, path, payload=None):
        assert not path.endswith("/send")
        if path.endswith("/interrupt"):
            raise TimeoutError
        return dict(id="id", machine_id="vm")
    monkeypatch.setattr(worker, "call", call)
    stops, result = iter([False, True]), {}
    status = worker.bridge(dict(machine="vm", hub_token="test", models={}), JOB, lambda: next(stops),
                           result, time.monotonic() + 5)
    assert status == "cancelled" and "No prompt sent" in result["output"]


@pytest.mark.parametrize("preflight", [True, False])
def test_hub_requires_session_identity_on_poll(monkeypatch, preflight):
    session = {"id": "id", "machine_id": "vm"}
    responses = iter([session, {"status": "idle"}] if preflight else [session, session, {}, {"status": "idle"}])
    monkeypatch.setattr(worker, "call", lambda *args: next(responses))
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    result = {}
    with pytest.raises(ValueError, match="session changed"):
        worker.bridge(dict(machine="vm", hub_token="test", models={}), JOB, lambda: False, result, time.monotonic() + 5)
    assert "https://" not in result["output"]


def test_hub_preflight_timeout(monkeypatch):
    paths, result = [], {}
    def call(host, token, path, payload=None):
        paths.append(path)
        if path == "/api/sessions/id":
            raise TimeoutError
        return {"id": "id", "machine_id": "vm"}
    monkeypatch.setattr(worker, "call", call)
    with pytest.raises(TimeoutError):
        worker.bridge(dict(machine="vm", hub_token="test", models={}), JOB, lambda: False, result, time.monotonic() + 5)
    assert result["output"] == "Unverified CC Hub session id"
    assert paths == ["/api/sessions", "/api/sessions/id"]


def test_hub_rechecks_before_interrupt(monkeypatch):
    session = {"id": "id", "machine_id": "vm"}
    responses = iter([session, session, {}, dict(session, machine_id="other")])
    stops = iter([False, False, True])
    result = {}
    monkeypatch.setattr(worker, "call", lambda *args: next(responses))
    with pytest.raises(ValueError, match="session changed"):
        worker.bridge(dict(machine="vm", hub_token="test", models={}), JOB, lambda: next(stops), result,
                      time.monotonic() + 5)
    assert "https://" not in result["output"]


@pytest.mark.parametrize("outcome", ["recovered", "timeout", "running", "background", "finish-lost"])
def test_hub_stop_timeout(monkeypatch, outcome):
    session = dict(id="id", machine_id="vm", status="idle")
    job = dict(JOB, target="hub", agent="claude", lease="test")
    sent, paths = [], []
    now = 0
    def call(host, key, path, payload=None):
        nonlocal now
        if path == "/worker":
            sent.append(payload)
            if payload["action"] == "finish" and outcome == "finish-lost":
                raise OSError
            return {"job": job, "stop": False}
        paths.append(path)
        if path.endswith("/send"):
            now = 121
        if path.endswith("/id") and now and (outcome == "timeout" or paths.count(path) == 2):
            raise TimeoutError
        if path.endswith("/id") and "/api/sessions/id/interrupt" in paths:
            return dict(session, status="idle" if outcome in ("recovered", "background") else "running",
                        bg=outcome == "background")
        return session
    monkeypatch.setattr(worker, "call", call)
    monkeypatch.setattr(worker.time, "monotonic", lambda: now)
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    config = dict(role="hub-api", url="https://desk.example.org", key="test",
                  machine="vm", models={}, hub_token="test")
    recovered = outcome == "recovered"
    if recovered:
        assert worker.once(config)
    else:
        with pytest.raises(SystemExit, match="Stop unconfirmed"):
            worker.once(config)
    assert sent[-1]["status"] == ("cancelled" if recovered else "failed")
    assert ("/api/sessions/id/interrupt" in paths) == (outcome != "timeout")
    assert ("Stop unconfirmed" in sent[-1]["output"]) != recovered
    assert ("https://cc.khoindq.com/#/s/id" in sent[-1]["output"]) == (outcome != "timeout")


def test_composer_in_chrome(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which(
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome:
        pytest.skip("Requires Chrome or Chromium")
    web = Path(__file__).resolve().parents[1] / "web"
    html = (web / "index.html").read_text().replace('="/', '="' + web.as_uri() + '/')
    html = html.replace("<head>", """<head><script>
      document.documentElement.setAttribute('data-web', '');
      localStorage.setItem('workspace.job-route', JSON.stringify({target:'hub', agent:'claude', project:'scratch'}));
      window.fixture = {jobs:[], targets:{
        pc:{enabled:true, online:true, projects:['scratch'], agents:['codex']},
        hub:{enabled:true, online:true, projects:['scratch'], agents:['claude']}},
        budget:{used:0, limit:120}, items:[], projects:['scratch']};
      window.fetch = async (_, options) => {
        const body = JSON.parse(options?.body || '{}');
        if (body.action === 'create') {
          window.created = body;
          window.fixture.jobs = [{...body, thread:body.id, status:'done', created:1, output:'Fixture reply'}];
        }
        return {ok:true, json:async () => window.fixture};
      };
    </script>""")
    page = tmp_path / "composer.html"
    page.write_text(html.replace("</body>", """<script>
      addEventListener('load', async () => {
        await new Promise(resolve => setTimeout(resolve, 100));
        const form = document.querySelector('#remote-view .rq-composer');
        const [target, agent, project] = form.querySelectorAll('select');
        const prompt = form.querySelector('textarea');
        const due = form.querySelector('[type=datetime-local]');
        const check = value => { if (!value) throw Error('composer regression'); };
        check(form.querySelector('label').contains(prompt));
        check(target.value === 'hub' && agent.value === 'claude');
        localStorage.removeItem('workspace.job-route');
        check(!form.querySelector('.rq-options').open);
        project.add(new Option('Removed project', 'removed'));
        project.value = 'removed';
        project.dispatchEvent(new Event('change', {bubbles:true}));
        check(document.querySelector('.rq-dot form button').disabled);
        project.value = 'scratch';
        project.dispatchEvent(new Event('change', {bubbles:true}));
        check(!document.querySelector('.rq-dot form button').disabled);
        prompt.value = 'Summarize this fixture';
        const runtime = form.querySelector('[type=number]');
        runtime.value = '0';
        form.requestSubmit();
        check(!window.created && form.querySelector('.rq-options').open);
        runtime.value = '5';
        form.querySelector('.rq-options').open = false;
        due.value = '2020-01-01T12:00';
        form.requestSubmit();
        check(!window.created && !due.checkValidity() && form.querySelector('.rq-options').open);
        due.value = '';
        form.dispatchEvent(new Event('input', {bubbles:true}));
        form.requestSubmit();
        await new Promise(resolve => setTimeout(resolve, 100));
        check(window.created.target === 'hub' && window.created.notes.length === 0);
        check(JSON.parse(localStorage.getItem('workspace.job-route')).target === 'hub');
        check(prompt.value === '' && due.value === '');
        document.querySelector('.rq-new').click();
        window.fixture.targets.hub.agents = ['gemini'];
        window.remote.close(); window.remote.open();
        await new Promise(resolve => setTimeout(resolve, 100));
        check(agent.value === 'claude' && form.querySelector('[type=submit]').disabled);
        agent.value = 'gemini';
        agent.dispatchEvent(new Event('change', {bubbles:true}));
        check(!form.querySelector('[type=submit]').disabled);
        window.fixture.targets.hub.enabled = false;
        window.remote.close(); window.remote.open();
        await new Promise(resolve => setTimeout(resolve, 100));
        check(target.value === 'hub' && form.querySelector('[type=submit]').disabled);
        document.title = 'composer passed';
      });
    </script></body>"""))
    result = subprocess.run([chrome, "--headless", "--disable-background-networking",
                             f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=2000",
                             "--dump-dom", page.as_uri()], capture_output=True, timeout=30, check=True)
    assert b"<title>composer passed</title>" in result.stdout
