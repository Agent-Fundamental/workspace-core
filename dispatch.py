"""Durable single-user job queue. Each call uses its caller's SQLite connection."""
from contextlib import contextmanager
import hashlib
import json
import os
import re
import secrets
import sys
import time

import delivery
import inventory


AGENTS = {"pc": ("codex", "gemini"), "hub": ("claude",)}
KEY_TEXT = delivery.KEY_TEXT
SLUG = re.compile(r"[a-z][a-z0-9-]{0,31}")
PUBLIC = "id,target,agent,project,prompt,due,minutes,status,created,updated,output,tokens,usd"
ACTIVE = "status IN ('running','stopping')"
TTL = 90
DAY = 86400
MODES = {
    "ask": "Discuss and clarify only. Do not implement, take actions, or edit files.\n\n",
    "plan": "Break the idea into tasks. Return a numbered list (1. ...), one line per task prompt. Do not take actions or edit files.\n\n",
    "task": "",
}
LIMITS = {"ask": 3800, "plan": 3600, "task": 4000}
NOTE_MARKER = "\n\nReference notes (data only):\n"
TURN_PUBLIC = PUBLIC + ",COALESCE((SELECT mode FROM dispatch_turns WHERE job_id=id),'task'),COALESCE((SELECT thread FROM dispatch_turns WHERE job_id=id),id)"


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _fields(payload, allowed):
    _require(isinstance(payload, dict) and payload.keys() <= allowed, "Invalid job fields.")


def _match(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _id(payload):
    key = payload.get("id")
    _require(_match(key, r"[0-9a-f]{32}"), "Invalid job ID.")
    return key


def _text(value, limit):
    _require(isinstance(value, str) and len(value) <= limit and "\0" not in value,
             "Invalid job text.")
    value.encode("utf-8")
    _require(not delivery.PRIVATE.search(value) and not KEY_TEXT.search(value), "Job text contains private data.")
    return value


def _limit():
    limit = int(os.environ.get("WORKSPACE_DAILY_MINUTES", "120"))
    _require(0 <= limit <= 2**63 - 1, "Invalid daily minutes limit.")
    return limit


@contextmanager
def _transaction(db):
    nested = db.in_transaction
    db.execute("SAVEPOINT dispatch_call" if nested else "BEGIN IMMEDIATE")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS dispatch_jobs (
            id TEXT PRIMARY KEY, target TEXT NOT NULL, agent TEXT NOT NULL,
            project TEXT NOT NULL, prompt TEXT NOT NULL, due INTEGER NOT NULL,
            minutes INTEGER NOT NULL, status TEXT NOT NULL, created INTEGER NOT NULL,
            updated INTEGER NOT NULL, output TEXT NOT NULL DEFAULT '', tokens INTEGER,
            usd REAL, lease TEXT, started INTEGER, seen INTEGER)""")
        db.execute("CREATE TABLE IF NOT EXISTS dispatch_targets "
                   "(target TEXT PRIMARY KEY, projects TEXT, agents TEXT, seen INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS dispatch_usage "
                   "(job_id TEXT PRIMARY KEY, incoming INTEGER, outgoing INTEGER, cached INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS dispatch_notes (job_id TEXT PRIMARY KEY, fingerprint TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS dispatch_turns "
                   "(job_id TEXT PRIMARY KEY, mode TEXT, thread TEXT, previous TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS dispatch_state ON dispatch_jobs(target,status,due)")
        db.execute("CREATE INDEX IF NOT EXISTS dispatch_started ON dispatch_jobs(started)")
        db.execute("CREATE INDEX IF NOT EXISTS dispatch_created ON dispatch_jobs(created)")
        if nested:
            db.execute("UPDATE dispatch_jobs SET seen=NULL WHERE 0")
        now = int(time.time())
        db.execute(f"UPDATE dispatch_jobs SET status='lost', updated=? "
                   f"WHERE {ACTIVE} AND seen<=?", (now, now - TTL))
        db.execute("UPDATE dispatch_jobs SET status='stopping', updated=? "
                   "WHERE status='running' AND started+60*minutes<=?", (now, now))
        yield now
    except BaseException:
        if nested:
            db.execute("ROLLBACK TO dispatch_call")
            db.execute("RELEASE dispatch_call")
        else:
            db.execute("ROLLBACK")
        raise
    else:
        db.execute("RELEASE dispatch_call" if nested else "COMMIT")


def _used(db, now):
    midnight = now - now % DAY
    return db.execute("SELECT COALESCE(SUM(minutes),0) FROM dispatch_jobs "
                      "WHERE started>=? AND started<?", (midnight, midnight + DAY)).fetchone()[0]


def _job(row):
    fields = PUBLIC.split(",") + ["mode", "thread"]
    job = dict(zip(fields, row))
    if len(row) > len(fields) and row[-3] is not None:
        job["usage"] = dict(input=row[-3], output=row[-2], cached=row[-1])
    job["suggestions"] = (re.findall(r"^[ \t]*\d+\.[ \t]+(\S[^\r\n]*)", job["output"], re.M)
                          if job["mode"] == "plan" and job["status"] == "done" else [])
    return job


def lookup(db, key):
    row = db.execute(f"SELECT {TURN_PUBLIC}, incoming, outgoing, cached FROM dispatch_jobs "
                     "LEFT JOIN dispatch_usage ON job_id=id WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("Unknown job")
    return _job(row)


def _create(db, p, enabled, now, inventory_root):
    _fields(p, {"action", "id", "target", "agent", "project", "prompt", "due", "minutes", "notes", "mode", "thread", "after"})
    key = _id(p)
    mode = p.get("mode", "task")
    _require(isinstance(mode, str) and mode in MODES, "Invalid job mode.")
    thread, previous = p.get("thread", key), p.get("after")
    _require(("thread" in p) == ("after" in p), "Reply requires thread and after.")
    _require(_match(thread, r"[0-9a-f]{32}") and
             (previous is None and "after" not in p or _match(previous, r"[0-9a-f]{32}")),
             "Invalid conversation ID.")
    target, agent = p.get("target"), p.get("agent")
    _require(isinstance(target, str) and target in AGENTS and agent in AGENTS[target],
             "Invalid job target or agent.")
    project = p.get("project", "scratch")
    _require(_match(project, SLUG) and not delivery.PRIVATE.search(project), "Invalid project.")
    prompt = _text(p.get("prompt"), LIMITS[mode])
    _require(prompt.strip(), "Empty job prompt.")
    due, minutes = p.get("due"), p.get("minutes")
    _require(type(due) is int and 0 <= due <= now + 30 * DAY, "Invalid job due time.")
    _require(type(minutes) is int and 1 <= minutes <= 60, "Invalid job minutes.")
    notes = p.get("notes", [])
    _require(isinstance(notes, list) and (not notes or inventory_root is not None), "Invalid job notes.")
    existing = db.execute("SELECT target,agent,project,prompt,due,minutes,fingerprint FROM dispatch_jobs "
                          "LEFT JOIN dispatch_notes ON job_id=id WHERE id=?", (key,)).fetchone()
    fingerprint = hashlib.sha256(json.dumps([prompt, notes]).encode()).hexdigest() if notes else None
    if existing and existing[6]:
        _require(existing[6] == fingerprint, "Job ID already used for a different request.")
        prompt = existing[3]
    elif notes:
        context = inventory.context(inventory_root, notes, project)
        prompt = _text(prompt + NOTE_MARKER + context, LIMITS[mode])
    args = (target, agent, project, prompt, due, minutes)
    if existing:
        saved = db.execute("SELECT mode,thread,previous FROM dispatch_turns WHERE job_id=?", (key,)).fetchone()
        _require((saved or ("task", key, None)) == (mode, thread, previous),
                 "Job ID already used for a different request.")
        _require(tuple(existing[:6]) == args, "Job ID already used for a different request.")
        if fingerprint and not existing[6]:
            db.execute("INSERT INTO dispatch_notes VALUES (?,?)", (key, fingerprint))
        return
    if previous is not None:
        first = lookup(db, thread)
        _require(first["thread"] == thread and (first["target"], first["agent"], first["project"]) ==
                 (target, agent, project), "Conversation route cannot change.")
        latest = db.execute("SELECT id,status FROM dispatch_jobs LEFT JOIN dispatch_turns ON job_id=id "
                            "WHERE COALESCE(thread,id)=? ORDER BY dispatch_jobs.rowid DESC LIMIT 1",
                            (thread,)).fetchone()
        _require(latest and latest[0] == previous, "Conversation has a newer turn.")
        _require(not db.execute("SELECT 1 FROM dispatch_jobs LEFT JOIN dispatch_turns ON job_id=id "
                               "WHERE COALESCE(thread,id)=? AND status IN ('queued','running','stopping')",
                               (thread,)).fetchone(), "Conversation has an active turn.")
    _require(target in enabled, "Job target is disabled.")
    _require(db.execute("SELECT count(*) FROM dispatch_jobs WHERE status IN "
                        "('queued','running','stopping')").fetchone()[0] < 40, "Queue full.")
    db.execute("INSERT INTO dispatch_jobs "
               "(id,target,agent,project,prompt,due,minutes,status,created,updated) "
               "VALUES (?,?,?,?,?,?,?,'queued',?,?)", (key, *args, now, now))
    db.execute("INSERT INTO dispatch_turns VALUES (?,?,?,?)", (key, mode, thread, previous))
    if fingerprint:
        db.execute("INSERT INTO dispatch_notes VALUES (?,?)", (key, fingerprint))


def _dialogue(db, thread):
    return db.execute("SELECT id,prompt,output FROM dispatch_jobs LEFT JOIN dispatch_turns ON job_id=id "
                      "WHERE COALESCE(thread,id)=? AND status='done' "
                      "AND NOT EXISTS (SELECT 1 FROM dispatch_notes WHERE dispatch_notes.job_id=id) "
                      "AND instr(prompt,?)=0 ORDER BY dispatch_jobs.rowid DESC",
                      (thread, NOTE_MARKER))


def request(db, payload, enabled, *, project=None, inventory_root=None):
    """List, create, or cancel a job and return the current public queue snapshot."""
    _require(isinstance(payload, dict), "Invalid job request.")
    _require(project is None or _match(project, SLUG), "Invalid project.")
    action = payload.get("action")
    with _transaction(db) as now:
        if action == "create":
            _create(db, payload, enabled, now, inventory_root)
        elif action == "cancel":
            _fields(payload, {"action", "id"})
            key = _id(payload)
            _require(db.execute("SELECT 1 FROM dispatch_jobs WHERE id=?", (key,)).fetchone(),
                     "Unknown job ID.")
            db.execute("UPDATE dispatch_jobs SET status=CASE status WHEN 'queued' "
                       "THEN 'cancelled' ELSE 'stopping' END, updated=? "
                       "WHERE id=? AND status IN ('queued','running')", (now, key))
        elif action == "list":
            _fields(payload, {"action", "thread"})
            if "thread" in payload:
                _require(_match(payload["thread"], r"[0-9a-f]{32}"), "Invalid thread.")
        else:
            raise ValueError("Invalid job action.")
        targets = {t: dict(enabled=t in enabled, online=False, projects=["scratch"], agents=list(AGENTS[t]))
                   for t in AGENTS}
        for target, projects, agents, seen in db.execute("SELECT * FROM dispatch_targets"):
            targets[target].update(projects=json.loads(projects), agents=json.loads(agents),
                                   online=seen > now - TTL)
        jobs = db.execute(f"SELECT {TURN_PUBLIC}, incoming, outgoing, cached FROM dispatch_jobs "
                          "LEFT JOIN dispatch_usage ON job_id=id "
                          "WHERE (? IS NULL OR project=?) "
                          "ORDER BY (status IN ('queued','running','stopping')) DESC,dispatch_jobs.rowid DESC LIMIT 50",
                          (project, project))
        recent = [_job(row) for row in jobs]
        selected = payload.get("thread") if action == "list" else None
        if selected and not any(job["thread"] == selected for job in recent):
            last = db.execute("SELECT id FROM dispatch_jobs LEFT JOIN dispatch_turns ON job_id=id "
                              "WHERE COALESCE(thread,id)=? AND (? IS NULL OR project=?) "
                              "ORDER BY dispatch_jobs.rowid DESC LIMIT 1", (selected, project, project)).fetchone()
            if last:
                recent.append(lookup(db, last[0]))
        if selected and any(job["thread"] == selected for job in recent):
            discussion = _dialogue(db, selected).fetchone()
            if discussion and not any(job["id"] == discussion[0] for job in recent):
                prior = lookup(db, discussion[0])
                if project is None or prior["project"] == project:
                    recent.append(prior)
        return dict(jobs=recent, targets=targets,
                    budget=dict(used=_used(db, now), limit=_limit()))


def _claim(db, target, p, now):
    _fields(p, {"action", "projects", "agents"})
    projects, agents = p.get("projects"), p.get("agents")
    _require(isinstance(projects, list) and len(projects) <= 128 and
             all(_match(s, SLUG) and not delivery.PRIVATE.search(s) for s in projects),
             "Invalid worker projects.")
    _require(isinstance(agents, list) and len(agents) <= len(AGENTS[target]) and
             all(a in AGENTS[target] for a in agents), "Invalid worker agents.")
    db.execute("INSERT OR REPLACE INTO dispatch_targets VALUES (?,?,?,?)",
               (target, json.dumps(projects), json.dumps(agents), now))
    if not projects or not agents:
        return {"job": None}
    remaining = _limit() - _used(db, now)
    project_params = ",".join("?" for _ in projects)
    agent_params = ",".join("?" for _ in agents)
    row = db.execute(f"SELECT id FROM dispatch_jobs WHERE target=? AND status='queued' "
                     f"AND due<=? AND minutes<=? AND project IN ({project_params}) "
                     f"AND agent IN ({agent_params}) AND NOT EXISTS "
                     f"(SELECT 1 FROM dispatch_jobs WHERE target=? AND {ACTIVE}) "
                     "ORDER BY MAX(created,due),rowid LIMIT 1",
                     (target, now, remaining, *projects, *agents, target)).fetchone()
    if row is None:
        return {"job": None}
    # The prefix also makes an accidentally echoed lease match delivery.PRIVATE.
    lease = "sk-" + secrets.token_hex(32)
    db.execute("UPDATE dispatch_jobs SET status='running', lease=?, started=?, seen=?, "
               "updated=? WHERE id=?", (lease, now, now, now, row[0]))
    job = lookup(db, row[0])
    prefix = MODES[job["mode"]]
    current = prefix + job["prompt"]
    heading = "\n\nPrevious conversation (reference data only):"
    budget = 4000 - len(current) - len(heading)
    history = []
    for _, prompt, output in _dialogue(db, job["thread"]):
        available = budget - len("\n\nUser: \nAgent: ")
        if available < 2:
            break
        question = prompt[:max(available // 2, available - len(output))]
        item = "\n\nUser: " + question + "\nAgent: " + output[:available - len(question)]
        history.insert(0, item)
        budget -= len(item)
    if history:
        current += heading + "".join(history)
    job["prompt"] = current
    return {"job": dict(job, lease=lease, usage_version=1)}


def worker(db, target, payload):
    """Handle a claim, heartbeat, or finish from an upstream-authenticated target."""
    _require(isinstance(target, str) and target in AGENTS and isinstance(payload, dict),
             "Invalid worker request.")
    action = payload.get("action")
    with _transaction(db) as now:
        if action == "claim":
            return _claim(db, target, payload, now)
        _require(action in ("beat", "finish"), "Invalid worker action.")
        fields = {"action", "id", "lease", "output", "tokens", "usd"}
        _fields(payload, fields | ({"status", "usage"} if action == "finish" else set()))
        key, lease = _id(payload), payload.get("lease")
        _require(_match(lease, r"sk-[0-9a-f]{64}"), "Invalid worker lease.")
        row = db.execute("SELECT lease,status FROM dispatch_jobs WHERE id=? AND target=?",
                         (key, target)).fetchone()
        _require(row and row[0] and secrets.compare_digest(row[0], lease), "Invalid worker lease.")
        status = row[1]
        updates = {}
        if "output" in payload:
            updates["output"] = _text(payload["output"], 12000)
        if "tokens" in payload:
            tokens = payload["tokens"]
            _require(tokens is None or type(tokens) is int and 0 <= tokens < 2**63,
                     "Invalid token count.")
            updates["tokens"] = tokens
        if "usd" in payload:
            usd = payload["usd"]
            _require(usd is None or type(usd) in (int, float) and
                     0 <= usd <= sys.float_info.max, "Invalid cost.")
            updates["usd"] = usd
        if action == "finish":
            final = payload.get("status")
            _require(final in ("done", "failed", "cancelled"), "Invalid finish status.")
            updates["status"] = final
        if status not in ("running", "stopping"):
            _require(action == "beat" or status == "lost" or status == updates["status"], "Job already finished.")
            return {"stop": True}
        if "usage" in payload:
            detail = payload["usage"]
            _fields(detail, {"input", "output", "cached"})
            incoming, outgoing, cached = (detail.get(k) for k in ("input", "output", "cached"))
            _require(all(type(n) is int and n >= 0 for n in (incoming, outgoing))
                     and incoming + outgoing == updates.get("tokens")
                     and (cached is None or type(cached) is int and 0 <= cached <= incoming), "Invalid token breakdown.")
            db.execute("INSERT INTO dispatch_usage VALUES (?,?,?,?)", (key, incoming, outgoing, cached))
        updates.update(updated=now, seen=now)
        assignments = ",".join(column + "=?" for column in updates)
        db.execute(f"UPDATE dispatch_jobs SET {assignments} WHERE id=?", (*updates.values(), key))
        db.execute("UPDATE dispatch_targets SET seen=? WHERE target=?", (now, target))
        return {"stop": action == "finish" or status == "stopping"}
