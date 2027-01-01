import asyncio
from contextlib import closing
import hashlib
import json
import shutil
import secrets
import sqlite3
import subprocess

import httpx
import pytest

import desk
import dispatch
import dot
import gateway
import inventory


@pytest.mark.skipif(not shutil.which("node"), reason="Requires Node.js")
def test_registration_recovers_after_partial_failure():
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const calls = [], elements = {};
      const el = id => elements[id] ??= {
        hasAttribute(key) { return key in this; },
        setAttribute(key, value) { this[key] = value; },
        removeAttribute(key) { delete this[key]; },
        reset() {}
      };
      const document = {getElementById: el, querySelector: el};
      const page = {document, window:{}, navigator:{}, AbortController, fetch: () => new Promise(() => {}), clearTimeout};
      require('node:vm').runInNewContext(require('node:fs').readFileSync('web/dot.js', 'utf8'), page);
      (async () => {
        assert.equal(el('refresh-form').toolname, undefined);
        await page.register(false);
        assert.equal(el('refresh-form').toolname, 'list_jobs');
        assert.equal(el('notes-form').toolname, 'read_context');
        assert.equal(el('proposal').toolname, undefined);
        await page.register(true);
        assert.equal(el('proposal').toolname, 'propose_job');
        await page.register(false);
        assert.equal(el('proposal').toolname, undefined);
        const legacy = [];
        let previous;
        page.window.toolManager = {registerTool: async ({name, signal, naturalLanguageProperties}) => {
          assert.equal(naturalLanguageProperties.outputSchema.type, 'object');
          previous = signal;
          legacy.push(name);
        }};
        await page.register(true);
        assert.deepEqual(legacy, ['list_jobs', 'read_context', 'propose_job']);
        let signal;
        document.modelContext = {registerTool: async ({name, annotations}, options) => {
          signal = options.signal;
          assert.equal(annotations.readOnlyHint, name !== 'propose_job');
          calls.push(name);
          if (calls.length === 2) throw Error('temporary');
        }};
        await page.register(true);
        assert.equal(calls.length, 4);
        await page.register(true);
        assert.deepEqual(calls, ['list_jobs', 'read_context', 'read_context', 'propose_job']);
        assert.equal(previous.aborted, true);
        assert.equal(el('tools').textContent, 'WebMCP ready');
        assert.equal(el('refresh-form').toolname, undefined);
        assert.equal(el('proposal').toolname, undefined);
        const writable = signal;
        await page.register(false);
        assert.equal(writable.aborted, true);
        assert.deepEqual(calls.slice(4), ['list_jobs', 'read_context']);
        page.clear();
        assert.equal(signal.aborted, true);
        await page.register(false);
        assert.equal(signal.aborted, false);
        assert.deepEqual(calls.slice(6), ['list_jobs', 'read_context']);
        delete document.modelContext;
        delete page.window.toolManager;
        const registered = new Set();
        page.navigator.modelContext = {
          registerTool({name}) {
            if (registered.has(name)) throw Error('duplicate');
            registered.add(name);
          },
          unregisterTool(name) { registered.delete(name); }
        };
        await page.register(true);
        assert.equal(registered.size, 3);
        await page.register(false);
        assert.deepEqual([...registered], ['list_jobs', 'read_context']);
        page.clear();
        assert.equal(registered.size, 0);
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], check=True, timeout=10)


@pytest.mark.skipif(not shutil.which("node"), reason="Requires Node.js")
def test_paired_reload_retries_first_read():
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const paths = [], tools = [];
      const elements = {};
      const el = id => elements[id] ??= {
        removeAttribute(key) { delete this[key]; },
        hasAttribute(key) { return key in this; },
        setAttribute(key, value) { this[key] = value; }
      };
      const form = el('proposal');
      form.elements = {agent:{value:'codex', replaceChildren() {}}, prompt:{value:'cancel'}, minutes:{value:'1'}};
      const document = {getElementById: el, querySelector: el};
      let ready, propose;
      const toolManager = {
        registerTool({name, execute}) {
          tools.push(name);
          if (name === 'propose_job') propose = execute;
        },
        waitForToolsUntil(promise) { ready = promise; }
      };
      const page = {document, toolManager, navigator:{}, AbortController, AbortSignal, clearTimeout, setTimeout() {},
        TextEncoder, crypto:{subtle:{async digest(_, bytes) {return bytes;}}},
        localStorage:{getItem(k) {return this[k];}, setItem(k,v) {this[k]=v;}, removeItem(k) {delete this[k];}},
        fetch: async path => {
          paths.push(path);
          if (paths.length === 2) return {status:503};
          return {ok:true, json:async () => path === '/dot/start' ? {} : {routes:{}, jobs:[], budget:{}, proposals:true}};
        }};
      page.window = page;
      require('node:vm').runInNewContext(require('node:fs').readFileSync('web/dot.js', 'utf8'), page);
      let settled = false;
      ready.then(async () => {
        assert.deepEqual(tools, ['list_jobs', 'read_context', 'propose_job']);
        let resume;
        page.fetch = () => new Promise(resolve => { resume = resolve; });
        const reading = page.update();
        const controller = new AbortController();
        const queued = propose({agent:'codex', prompt:'cancel', minutes:1}, {signal:controller.signal});
        controller.abort();
        await assert.rejects(queued, {name:'AbortError'});
        delete page.toolManager;
        const host = new EventTarget();
        page.addEventListener = host.addEventListener.bind(host);
        await page.register(true);
        const target = new EventTarget();
        target.getAttribute = key => form[key];
        let result;
        form.onsubmit({agentInvoked:true, currentTarget:target, preventDefault() {}, respondWith(p) { result = p; }});
        let duplicate;
        form.onsubmit({agentInvoked:true, currentTarget:target, preventDefault() {}, respondWith(p) { duplicate = p; }});
        assert.match((await duplicate).error, /in progress/);
        host.dispatchEvent(Object.assign(new Event('toolcancel'), {toolName:'propose_job'}));
        await assert.rejects(result, {name:'AbortError'});
        page.Option = function() {};
        const state = {routes:{codex:{online:true}}, jobs:[], budget:{}, proposals:true, remaining:8};
        page.toolManager = toolManager;
        resume({ok:true, json:async () => state});
        await reading;
        const late = new AbortController();
        page.fetch = async () => ({ok:true, json:async () => {
          late.abort();
          return {...state, jobs:[{status:'pending'}]};
        }});
        await assert.rejects(propose({agent:'codex', prompt:'late', minutes:1}, {signal:late.signal}), {name:'AbortError'});
        page.fetch = async (url, options) => {
          assert.equal(JSON.parse(options.body).action, 'propose');
          document.modelContext = {registerTool() {}};
          return {ok:true, json:async () => ({...state, jobs:[{status:'pending'}]})};
        };
        const job = await propose({agent:'codex', prompt:'test', minutes:1});
        assert.equal(job.status, 'pending');
        Object.assign(state, {persistent:true, remaining:null});
        let run, next = 1;
        let available = false;
        page.navigator.locks = {request(key, options, callback) {
          assert.ok(options.ifAvailable);
          return callback(available);
        }};
        document.modelContext = {registerTool({name, execute, annotations, inputSchema}) {
          if (name !== 'run_job') return;
          assert.equal(annotations.readOnlyHint, false);
          assert.equal(inputSchema.properties.minutes.maximum, 5);
          run = execute;
        }};
        page.fetch = async (url, options) => {
          const {action, slot} = JSON.parse(options.body);
          if (action === 'run') assert.equal(slot, next++);
          return {ok:true, json:async () => ({...state, slot:next, auto:{agent:'codex', minutes:5},
            jobs:[{id:slot, status:'queued'}], submitted:slot})};
        };
        await page.update();
        assert.equal(form.hidden, false);
        assert.doesNotMatch(el('status').textContent, /requests left/);
        await assert.rejects(run({agent:'codex', minutes:2, prompt:'one'}), /another tab/);
        available = true;
        const jobs = await Promise.all(['one', 'two'].map(prompt => run({agent:'codex', minutes:2, prompt})));
        assert.deepEqual(jobs.map(j => j.id), [1, 2]);
        const send = page.fetch;
        const input = {agent:'codex', minutes:2, prompt:'lost'};
        page.fetch = async (...args) => {
          const reply = await send(...args);
          if (JSON.parse(args[1].body).action === 'read') return reply;
          throw Error('network');
        };
        await assert.rejects(run(input), /network/);
        page.fetch = async () => ({ok:true, json:async () => ({...state,
          routes:{}, auto:{agent:'codex', minutes:5}, slot:4})});
        await page.update();
        assert.equal(form.hidden, false);
        assert.match(el('send-job').textContent, /Confirm/);
        const saved = Object.keys(page.localStorage).find(k => k.startsWith('dot-unconfirmed-'));
        page.localStorage.removeItem(saved);
        page.fetch = send;
        await assert.rejects(run({...input, prompt:'other'}), /No matching unconfirmed/);
        page.fetch = async (url, options) => {
          assert.equal(JSON.parse(options.body).action, 'confirm');
          assert.equal(JSON.parse(options.body).slot, 3);
          return {ok:true, json:async () => ({...state, auto:{agent:'codex', minutes:5},
            slot:4, jobs:[{id:3, status:'queued'}], submitted:3})};
        };
        const retry = run(input);
        await assert.rejects(run(input), /Already in progress/);
        assert.equal((await retry).id, 3);
        const cancel = new AbortController();
        const cancelled = {...input, prompt:'cancelled'};
        page.fetch = async (url, options) => {
          const {action, slot} = JSON.parse(options.body);
          if (action === 'run') {
            assert.equal(slot, 4);
            cancel.abort();
          }
          return {ok:true, json:async () => ({...state, auto:{agent:'codex', minutes:5},
            slot:cancel.signal.aborted ? 5 : 4, jobs:[{id:4, status:'queued'}], submitted:4})};
        };
        await assert.rejects(run(cancelled, {signal:cancel.signal}), {name:'AbortError'});
        await page.update();
        assert.equal((await run(cancelled)).id, 4);
        Object.defineProperty(page, 'localStorage', {get() {throw Error('disabled');}});
        page.fetch = async (url, options) => {
          const {action, slot} = JSON.parse(options.body);
          if (action === 'run') assert.equal(slot, 7);
          return {ok:true, json:async () => ({...state, auto:{agent:'codex', minutes:5},
            slot:7, jobs:[], submitted:7})};
        };
        assert.equal((await run(input)).status, 'already_submitted');
        form.reset = () => {};
        const stored = 'dot-unconfirmed-undefined-undefined-x';
        const future = 'dot-unconfirmed-9999999999-other-key';
        page.sessionStorage = {[stored]: 'pending', [future]: 'keep', removeItem(k) {delete this[k];}};
        page.clear();
        assert.equal(page.sessionStorage[stored], 'pending');
        await page.update();
        page.fetch = async (url, options) => {
          assert.equal(JSON.parse(options.body).action, 'read');
          return {ok:true, json:async () => ({...state, grant:'new', auto:{agent:'codex', minutes:5}, slot:8})};
        };
        await assert.rejects(run(input), /Pairing changed/);
        assert.equal(page.sessionStorage[stored], undefined);
        assert.equal(page.sessionStorage[future], 'keep');
        page.clear();
        assert.equal(el('view').hidden, true);
        settled = true;
      });
      setImmediate(() => {
        assert.ok(settled);
        assert.deepEqual(paths, ['/dot/start', '/dot/api', '/dot/api']);
      });
    """], check=True, timeout=10)


def test_legacy_note_checked_on_every_read(tmp_path):
    with closing(sqlite3.connect(":memory:")) as db:
        note = inventory.request(tmp_path, db, dict(action="propose", title="Style", body="Concise",
                                 kind="profile", project="", source="Author"), set())["item"]
        inventory.request(tmp_path, db, dict(action="approve", id=note["id"], rev=1), set())
        access = dot.Access(db)
        token, code = access.start(None)
        link = dict(action="link", project="scratch", proposals=False, notes=[note["id"]], **code)
        access.request(db, tmp_path, set(), link)
        path = tmp_path / (note["id"] + ".md")
        path.write_text(path.read_text().replace("Concise", "x" * 43))
        with pytest.raises(ValueError):
            access.request(db, tmp_path, set(), dict(action="read"), token)
        assert access.active is None


def test_pairing_and_owner_boundary(tmp_path, monkeypatch):
    origin = "https://desk.example.org"
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("WORKSPACE_OWNER_HASH", hashlib.sha256(key.encode()).hexdigest())
    monkeypatch.setenv("WORKSPACE_PC_HASH", "1" * 64)
    monkeypatch.setenv("WORKSPACE_ORIGIN", origin)
    monkeypatch.setenv("WORKSPACE_DATA", str(tmp_path))
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(desk, "LOCAL", tmp_path)
    monkeypatch.setattr(desk.runner, "DATA", tmp_path)
    headers = {"x-forwarded-proto": "https", "origin": origin, "x-desk": "1"}

    async def run():
        opts = dict(base_url=origin, transport=httpx.ASGITransport(app=gateway.create()), headers=headers)
        async with httpx.AsyncClient(**opts) as owner, httpx.AsyncClient(**opts) as guest, httpx.AsyncClient(**opts) as other:
            assert (await guest.get("/dot")).is_success
            assert (await guest.post("/dot/start", json={}, headers={"origin":"https://other.org"})).status_code == 403
            code = (await guest.post("/dot/start", json={})).json()["code"]
            assert (await owner.post("/api/login", json={"key": key})).is_success
            sync = dict(action="sync", revision=0, files={"profile.md": "# Owner\nPrivate profile",
                                                         "knowledge/topic.md": "# Topic\nPrivate topic"})
            assert (await owner.post("/api/library", json=sync)).is_success
            assert (await owner.post("/api/inventory", json={"action":"list"})).json()["projects"] == ["scratch"]
            assert (await owner.post("/dot/start", json={})).status_code == 403
            link = dict(action="link", project="scratch", notes=[], code=code, proposals=False)
            session = (await owner.post("/api/dot", json=link)).json()["id"]
            assert (await other.post("/dot/api", json={"action":"read"})).status_code == 403
            assert (await guest.post("/dot/api", json={"action":"approve"})).status_code == 403
            for path in ("dot", "inventory", "library", "jobs", "publish"):
                assert (await guest.post("/api/" + path, json={"action":"list"})).status_code == 401
            read = (await guest.post("/dot/api", json={"action":"read"})).json()
            assert not read["proposals"] and "id" not in read and read["context"] == ""
            proposal = dict(action="propose", agent="codex", prompt="Test", minutes=1)
            assert (await guest.post("/dot/api", json=proposal)).status_code == 400
            assert (await owner.post("/api/dot", json=dict(action="revoke", id=session))).is_success
            assert (await guest.post("/dot/api", json={"action":"read"})).status_code == 403
            assert (await owner.post("/api/dot", json=link)).status_code == 400
            start = await guest.post("/dot/start", json={})
            cookie = start.headers["set-cookie"].lower()
            assert all(k in cookie for k in ("httponly", "secure", "samesite=strict", f"max-age={30 * 86400 + 300}"))
            policy = dict(agent="codex", minutes=5)
            trusted = dict(link, **start.json(), proposals=True, persistent=True, auto=policy)
            state = (await owner.post("/api/dot", json=trusted)).json()
            assert state["auto"] == policy and state["persistent"]
            assert (await guest.post("/api/library", json=sync)).status_code == 401
            reply = await guest.post("/dot/api", json={"action": "read"})
            assert reply.json()["context"] == "" and "Private profile" not in reply.text and "Private topic" not in reply.text
            assert (await guest.get("/health")).json()["ready"]
            opts["transport"] = httpx.ASGITransport(app=gateway.create())
            assert (await guest.get("/health")).status_code == 503
            assert (await guest.post("/dot/api", json={"action":"read"})).status_code == 503
            async with httpx.AsyncClient(**opts, cookies=guest.cookies) as reopened:
                assert (await reopened.get("/health")).json()["ready"]
                assert (await reopened.post("/dot/start", json={})).json() == {}
                assert (await reopened.post("/dot/api", json={"action":"read"})).json()["until"] == state["until"]
                assert (await reopened.post("/api/dot", json={"action":"revoke", "id":state["id"]})).status_code == 401
                async with httpx.AsyncClient(**opts) as signed_in:
                    assert (await signed_in.post("/api/login", json={"key":key})).is_success
                    assert (await signed_in.post("/api/dot", json=dict(action="revoke", id=state["id"]))).is_success
                assert (await reopened.post("/dot/api", json={"action":"read"})).status_code == 403
    asyncio.run(run())


def test_persistent_policy_scope_budget_and_replay(tmp_path, monkeypatch):
    now = 20000 * dispatch.DAY
    monkeypatch.setattr(dot.time, "time", lambda: now)
    monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "120")
    with closing(sqlite3.connect(":memory:")) as db:
        access = dot.Access(db)
        token, code = access.start(None, db)

        def request(data, guest=token):
            return access.request(db, tmp_path, {"pc", "hub"}, data, guest)

        link = dict(action="link", project="scratch", proposals=True, notes=[], persistent=True,
                    auto=dict(agent="codex", minutes=5), **code)
        for invalid in (dict(persistent=False), dict(notes=["private"]), dict(proposals=False), dict(uncapped=1),
                        dict(uncapped=True, auto=None, persistent=False), dict(uncapped=True, auto=None, proposals=False),
                        dict(auto=dict(agent="claude", minutes=5)), dict(auto=dict(agent="codex", minutes=True))):
            with pytest.raises(ValueError):
                request(dict(link, **invalid), None)
        state = request(link, None)
        assert state["until"] == now + 30 * dispatch.DAY
        unlock = dict(action="remove_limit", id=state["id"])
        files = {"profile.md": "# Demo\nPrivate profile", "knowledge/example.md": "# Example\nTest note"}
        access.library = lambda db, payload: {"revision": 3, "files": files}
        share = dict(action="share_library", id=state["id"], revision=0, snapshot=3)
        with pytest.raises(PermissionError):
            request(share)
        for invalid in (dict(id="wrong"), dict(revision=True), dict(snapshot=2),
                        dict(snapshot=True), dict(notes=["private"])):
            with pytest.raises(ValueError):
                request(dict(share, **invalid), None)
        shared = request(share, None)
        assert shared["sharedFiles"] == sorted(files) and shared["slot"] == state["slot"]
        assert shared["remaining"] == state["remaining"] and shared["until"] == state["until"]
        assert "Private profile" not in str(request(dict(action="read")))
        read = dict(action="read_context", file="profile.md")
        assert request(read)["context"] == files["profile.md"]
        for name in ("sources.md", "../profile.md", ""):
            assert request(dict(read, file=name))["context"] == ""
        with pytest.raises(ValueError):
            request(share, None)
        row = db.execute("SELECT state FROM dot_pair").fetchone()[0]
        assert token not in row and code["code"] not in row
        access = dot.Access(db)
        state = request(dict(action="read"))
        queries = []
        db.set_trace_callback(queries.append)
        with pytest.raises(PermissionError):
            request(dict(action="read"), "0" * 72)
        db.set_trace_callback(None)
        assert all(q.startswith("SELECT ") for q in queries)
        assert list(state["routes"]) == ["codex"] and not state["context"]
        assert state["sharedFiles"] == sorted(files) and request(read)["context"] == files["profile.md"]
        job = dict(action="run", agent="codex", minutes=5, prompt="Test", slot=state["slot"])
        with pytest.raises(PermissionError):
            request(job, code["code"])
        for invalid in (dict(minutes=6), dict(minutes=True), dict(agent="gemini"), dict(project="other"),
                        dict(notes=[]), dict(target="hub"), dict(slot="0" * 32), dict(action="propose")):
            with pytest.raises(ValueError):
                request(dict(job, **invalid))
        monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "4")
        with pytest.raises(ValueError, match="budget"):
            request(job)
        assert not db.execute("SELECT 1 FROM dispatch_jobs").fetchone()
        monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "120")
        assert request(dict(job, action="confirm")) == {"not_submitted": True}
        with pytest.raises(ValueError, match="Stale request"):
            request(job)
        job["slot"] = request(dict(action="read"))["slot"]
        assert not db.execute("SELECT 1 FROM dispatch_jobs").fetchone()
        state = request(job)
        assert state["jobs"][0]["status"] == "queued" and state["remaining"] == 7
        assert "Private profile" not in str(state) and state["jobs"][0]["prompt"] == "Test"
        access = dot.Access(db)
        assert request(job) == state
        assert request(dict(job, action="confirm")) == state
        request(dict(share, revision=1, snapshot=0), None)
        assert request(read)["context"] == "" and not request(read)["sharedFiles"]
        assert request(dict(job, action="confirm", prompt="Other")) == {"not_submitted": True}
        dispatch.worker(db, "pc", dict(action="claim", agents=[], projects=[]))
        assert request(job)["submitted"] == state["submitted"]
        with pytest.raises(ValueError):
            request(dict(job, slot=state["slot"], prompt="Unavailable"))
        dispatch.worker(db, "pc", dict(action="claim", agents=["codex"], projects=["scratch"]))
        with pytest.raises(ValueError):
            request(dict(job, prompt="Changed"))
        for i in range(7):
            state = request(dict(job, prompt=str(i), slot=state["slot"]))
        legacy = json.loads(access.stored(db))
        del legacy["uncapped"]
        with db:
            db.execute("UPDATE dot_pair SET state=? WHERE slot=1", (json.dumps(legacy),))
        access = dot.Access(db)
        assert request(dict(action="read"))["remaining"] == 0
        with pytest.raises(PermissionError):
            request(unlock)
        with pytest.raises(ValueError):
            request(dict(unlock, id="stale"), None)
        with pytest.raises(ValueError, match="Daily limit"):
            request(dict(job, slot=state["slot"]))
        now += dispatch.DAY
        assert request(dict(action="read"))["remaining"] == 8
        now -= dispatch.DAY
        updated = request(unlock, None)
        assert updated["remaining"] is None and updated["id"] == unlock["id"]
        assert updated["until"] == state["until"] and updated["auto"] == state["auto"]
        access = dot.Access(db)
        state = request(dict(job, slot=state["slot"]))
        assert state["jobs"][-1]["id"] == state["submitted"]
        replay = request(job)
        assert replay["remaining"] is None and replay["submitted"] == job["slot"]
        assert len(replay["jobs"]) == 8 and all(j["id"] != job["slot"] for j in replay["jobs"])
        monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "45")
        with pytest.raises(ValueError, match="budget"):
            request(dict(job, slot=state["slot"]))
        assert db.execute("SELECT count(*) FROM dispatch_jobs").fetchone()[0] == 9
        now = state["until"] - 1
        monkeypatch.setattr(dot.time, "time", lambda: now + int(db.in_transaction))
        with pytest.raises(PermissionError):
            request(dict(action="read"))
        assert not db.execute("SELECT state FROM dot_pair").fetchone()[0]
        monkeypatch.setattr(dot.time, "time", lambda: now)
        access = dot.Access(db)
        with pytest.raises(PermissionError):
            request(dict(action="read"))
        assert not request(dict(action="read"), None)
        _, first = access.start(None, db)
        current = request(dict(link, **first), None)
        now = current["until"] - 1
        monkeypatch.setattr(dot.time, "time", lambda: now + int(db.in_transaction))
        _, second = access.start(None, db)
        current = request(dict(link, **second), None)
        now = current["until"] - 1
        with pytest.raises(ValueError):
            request(dict(link, code="invalid"), None)
        assert not db.execute("SELECT state FROM dot_pair").fetchone()[0]
        _, third = access.start(None, db)
        current = request(dict(link, **third), None)
        now = current["until"] - 1
        assert request(dict(action="revoke", id=current["id"]), None) == {}
        other, fresh = access.start(None, db)
        request(dict(link, **fresh, persistent=False, auto=None), None)
        now -= 1
        assert not request(dict(action="read"), other)["persistent"]
        with pytest.raises(PermissionError):
            request(dict(action="read"))


def test_short_approval_survives_failed_commit(tmp_path):
    with closing(sqlite3.connect(":memory:")) as db:
        access = dot.Access(db)
        token, code = access.start(None, db)
        access.request(db, tmp_path, {"pc"}, dict(action="link", **code, project="scratch", proposals=True, notes=[]))
        proposal = dict(action="propose", agent="codex", prompt="Test", minutes=1)
        state = access.request(db, tmp_path, {"pc"}, proposal, token)
        approve = dict(action="approve", id=state["submitted"])
        db.set_authorizer(lambda op, arg, *_: sqlite3.SQLITE_DENY if op == sqlite3.SQLITE_TRANSACTION
                          and arg == "COMMIT" else sqlite3.SQLITE_OK)
        with pytest.raises(sqlite3.DatabaseError):
            access.request(db, tmp_path, {"pc"}, approve)
        db.set_authorizer(None)
        db.rollback()
        assert access.request(db, tmp_path, {"pc"}, approve)["jobs"][0]["status"] == "queued"


def test_persistent_manual_review_and_rotation(tmp_path, monkeypatch):
    now = int(dot.time.time())
    monkeypatch.setattr(dot.time, "time", lambda: now)
    with closing(sqlite3.connect(":memory:")) as db:
        access = dot.Access(db, "first")
        token, code = access.start(None, db)
        link = dict(action="link", project="scratch", proposals=True, notes=[], persistent=True, uncapped=True, **code)
        access.request(db, tmp_path, {"pc"}, link)
        with pytest.raises(ValueError):
            access.request(db, tmp_path, {"pc"}, dict(action="run", agent="codex", prompt="Test", minutes=1), token)
        proposal = dict(action="propose", agent="codex", prompt="Test", minutes=1)
        state = access.request(db, tmp_path, {"pc"}, proposal, token)
        assert state["jobs"][0]["status"] == "pending"
        now += 1800
        access = dot.Access(db, "first")
        with pytest.raises(ValueError):
            access.request(db, tmp_path, {"pc"}, dict(action="approve", id=state["submitted"]))
        for _ in range(9):
            state = access.request(db, tmp_path, {"pc"}, proposal, token)
            assert state["remaining"] is None and state["jobs"][-1]["status"] == "pending"
            access.request(db, tmp_path, {"pc"}, dict(action="reject", id=state["submitted"]))
        assert len(state["jobs"]) == 8
        assert not db.execute("SELECT 1 FROM dispatch_jobs").fetchone()
        new = dot.Access(db, "second")
        assert not new.request(db, tmp_path, {"pc"}, dict(action="read"))
        fresh, code = new.start(None, db)
        new.request(db, tmp_path, {"pc"}, dict(link, **code))
        with pytest.raises(PermissionError):
            access.start(token, db)
        assert new.start(fresh, db) == (fresh, {})


@pytest.mark.parametrize("agent,target", [("codex", "pc"), ("gemini", "pc"), ("claude", "hub")])
def test_private_proposals_and_usage(tmp_path, monkeypatch, agent, target):
    db = sqlite3.connect(":memory:")
    access = dot.Access(db)
    token, pairing = access.start(None)
    def request(action, guest=None, **data):
        return access.request(db, tmp_path, {"pc", "hub"}, dict(action=action, **data), guest)

    profile = inventory.request(tmp_path, db, dict(action="propose", title="Style", body="Concise",
                                kind="profile", project="", source="Author"), set())["item"]
    link = dict(project="scratch", notes=[profile["id"]], proposals=True, **pairing)
    with pytest.raises(ValueError):
        request("link", **link)
    inventory.request(tmp_path, db, dict(action="approve", id=profile["id"], rev=1), set())
    claim = dict(action="claim", agents=[agent], projects=["scratch"])
    dispatch.worker(db, target, claim)
    dispatch.request(db, dict(action="create", id="a" * 32, project="scratch", prompt="Owner only",
                             target=target, agent=agent, minutes=5, due=0), {target})
    dispatch.request(db, dict(action="cancel", id="a" * 32), {target})
    request("link", **link)
    snapshot = request("read", token)
    assert "Concise" in snapshot["context"] and "Owner only" not in str(snapshot)
    assert snapshot["activity"][0]["status"] == "cancelled"
    proposal = dict(prompt="Summarize", agent=agent, minutes=3)
    with pytest.raises(ValueError):
        request("propose", token, project="other", **proposal)
    first = request("propose", token, **proposal)["jobs"][0]
    with monkeypatch.context() as patch:
        def unavailable(*args):
            raise OSError("Temporarily offline")
        patch.setattr(inventory, "_read", unavailable)
        with pytest.raises(inventory.Unavailable):
            request("approve", id=first["id"])
    assert request("read", token)["jobs"] == [first]
    assert first == request("propose", token, **proposal)["jobs"][0]
    assert not dispatch.worker(db, target, claim)["job"]
    request("reject", id=first["id"])
    with pytest.raises(ValueError):
        request("approve", id=first["id"])
    job = request("propose", token, **proposal)["jobs"][-1]
    assert job["id"] != first["id"] and job["status"] == "pending"
    with pytest.raises(ValueError):
        request("approve", id=job["id"], prompt="Different")
    monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "2")
    with pytest.raises(ValueError):
        request("approve", id=job["id"])
    assert not db.execute("SELECT 1 FROM dispatch_jobs WHERE id=?", (job["id"],)).fetchone()
    monkeypatch.setenv("WORKSPACE_DAILY_MINUTES", "5")
    request("approve", id=job["id"])
    with pytest.raises(ValueError):
        request("approve", id=job["id"])
    picked = dispatch.worker(db, target, claim)["job"]
    assert picked["id"] == job["id"] and picked["prompt"] == "Summarize"
    dispatch.worker(db, target, dict(action="finish", id=job["id"], lease=picked["lease"], status="done",
                                    output="Done", tokens=20, usd=0.01))
    result = request("read", token)
    assert result["budget"]["used"] == 3 and result["jobs"][-1]["tokens"] == 20
    assert result["jobs"][-1]["output"] == "Done" and "lease" not in str(result)
    inventory.request(tmp_path, db, dict(action="retire", id=profile["id"], rev=2), set())
    with pytest.raises(ValueError):
        request("read", token)
    with pytest.raises(PermissionError):
        request("read", token)
    db.close()


def test_approval_rechecks_route_before_commit(tmp_path, monkeypatch):
    with closing(sqlite3.connect(":memory:")) as db:
        access = dot.Access(db)
        token, pairing = access.start(None)
        def request(action, guest=None, **data):
            return access.request(db, tmp_path, {"pc"}, dict(action=action, **data), guest)
        request("link", project="scratch", notes=[], proposals=True, **pairing)
        job = request("propose", token, agent="codex", prompt="test", minutes=1)["jobs"][0]
        original = dispatch.request
        def changed(db, data, *args, **kwargs):
            snapshot = original(db, data, *args, **kwargs)
            if data["action"] == "list":
                dispatch.worker(db, "pc", dict(action="claim", projects=[], agents=[]))
            return snapshot
        monkeypatch.setattr(dispatch, "request", changed)
        with pytest.raises(ValueError, match="Destination unavailable"):
            request("approve", id=job["id"])
        assert not db.execute("SELECT 1 FROM dispatch_jobs").fetchone()
        assert request("read", token)["jobs"][0]["status"] == "pending"


def test_pairing_is_single_use_and_bound_to_browser(tmp_path):
    db = sqlite3.connect(":memory:")
    access = dot.Access(db)
    token, pairing = access.start(None)
    for _ in range(130):
        access.start(None)
    assert access.start(token) == (token, pairing)
    assert not access.used
    link = dict(action="link", project="scratch", notes=[], proposals=False, **pairing)
    def request(data, guest=None):
        return access.request(db, tmp_path, {"pc"}, data, guest)
    with pytest.raises(ValueError):
        request(dict(link, code=pairing["code"][:24] + "0" * 24))
    first = request(link)
    with pytest.raises(PermissionError):
        request({"action": "read"}, pairing["code"])
    request(dict(action="revoke", id=first["id"]))
    with pytest.raises(ValueError):
        request(link)
    token, pairing = access.start(token)
    second = request(dict(link, **pairing))
    with pytest.raises(ValueError):
        request(dict(action="revoke", id=first["id"]))
    assert request({"action":"read"})["id"] == second["id"]
    new = dot.Access(db)
    _, code = new.start(None, db)
    trusted = new.request(db, tmp_path, {"pc"}, dict(link, persistent=True, **code))
    new.request(db, tmp_path, {"pc"}, dict(action="revoke", id=trusted["id"]))
    with pytest.raises(PermissionError):
        request({"action":"read"}, token)
    db.close()


def test_read_only_without_workers(tmp_path):
    db = sqlite3.connect(":memory:")
    access = dot.Access(db)
    token, pairing = access.start(None)
    link = dict(action="link", project="scratch", notes=[], proposals=False, **pairing)
    with pytest.raises(ValueError):
        access.request(db, tmp_path, set(), dict(link, proposals=True))
    access.request(db, tmp_path, set(), link)
    assert access.request(db, tmp_path, set(), {"action": "read"}, token)["routes"] == {}
    db.close()


def test_activity_scope_and_proposal_limit(tmp_path, monkeypatch):
    db = sqlite3.connect(":memory:")
    access = dot.Access(db)
    token, pairing = access.start(None)
    for i in range(51):
        key = f"{i:032x}"
        dispatch.request(db, dict(action="create", id=key, project="other" if i else "scratch", prompt="Test",
                                  target="pc", agent="codex", minutes=1, due=0), {"pc"})
        dispatch.request(db, dict(action="cancel", id=key), {"pc"})
    monkeypatch.setattr(dot, "MAX_PROPOSALS", 1)
    state = access.request(db, tmp_path, {"pc"}, dict(action="link", project="scratch", notes=[], proposals=True, **pairing))
    with pytest.raises(ValueError):
        access.request(db, tmp_path, {"pc"}, dict(action="remove_limit", id=state["id"]))
    assert len(state["activity"]) == 1 and state["remaining"] == 1
    proposal = dict(action="propose", agent="codex", prompt="Test", minutes=1)
    job = access.request(db, tmp_path, {"pc"}, proposal, token)["jobs"][0]
    assert access.request(db, tmp_path, {"pc"}, dict(action="reject", id=job["id"]))["remaining"] == 0
    with pytest.raises(ValueError, match="Revoke access"):
        access.request(db, tmp_path, {"pc"}, dict(proposal, prompt="Another"), token)
    db.close()


def test_expiry_and_offline(tmp_path, monkeypatch):
    db = sqlite3.connect(":memory:")
    access = dot.Access(db)
    token, pairing = access.start(None)
    def request(action, guest=None, **data):
        return access.request(db, tmp_path, {"pc", "hub"}, dict(action=action, **data), guest)
    now = dot.time.monotonic()
    monkeypatch.setattr(dot.time, "monotonic", lambda: now + 301)
    with pytest.raises(ValueError):
        request("link", project="scratch", notes=[], proposals=True, **pairing)
    token, pairing = access.start(token)
    request("link", project="scratch", notes=[], proposals=True, **pairing)
    pc = request("propose", token, prompt="Wait for PC", agent="codex", minutes=1)["jobs"][0]
    assert request("approve", id=pc["id"])["jobs"][0]["status"] == "queued"
    job = request("propose", token, prompt="Offline", agent="claude", minutes=2)["jobs"][-1]
    with pytest.raises(ValueError):
        request("approve", id=job["id"])
    assert not dispatch.worker(db, "hub", dict(action="claim", agents=["claude"], projects=["scratch"]))["job"]
    access.active["expires"] = 0
    with pytest.raises(PermissionError):
        request("read", token)
    with pytest.raises(ValueError):
        request("approve", id=job["id"])
    assert dispatch.worker(db, "pc", dict(action="claim", agents=["codex"], projects=["scratch"]))["job"]["id"] == pc["id"]
    db.close()
