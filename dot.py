"""Owner-paired access to one personal project."""
from copy import deepcopy
import hashlib
import hmac
import json
import re
import secrets
import threading
import time

import dispatch
import inventory

MAX_PROPOSALS = 8
VISIBLE_JOBS = 8
PAIR_LIFETIME = 30 * dispatch.DAY


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def enqueue(db, record, enabled, automatic=False):
    job = {k: record[k] for k in ("id", "agent", "target", "prompt", "project", "minutes")}
    snapshot = dispatch.request(db, dict(job, action="create", due=0), enabled, project=job["project"])
    route = routes(snapshot, job["project"]).get(job["agent"])
    if not route or route["target"] != job["target"] or (route["target"] == "hub" and not route["online"]):
        raise ValueError("Destination unavailable")
    minutes = job["minutes"]
    if automatic:
        minutes = db.execute("SELECT SUM(minutes) FROM dispatch_jobs WHERE status='queued' AND due<?",
                             ((record["created"] // dispatch.DAY + 1) * dispatch.DAY,)).fetchone()[0]
    if minutes + snapshot["budget"]["used"] > snapshot["budget"]["limit"]:
        raise ValueError("Daily budget exceeded")
    record["status"] = "approved"


def routes(snapshot, project):
    options = {}
    for target, machine in snapshot["targets"].items():
        if machine["enabled"] and project in machine["projects"]:
            for agent in machine["agents"]:
                if agent in dispatch.AGENTS[target]:
                    options[agent] = dict(target=target, online=machine["online"])
    return options


class Replaced(PermissionError):
    pass


class Access:
    def __init__(self, db, binding="", library=None):
        self.library = library
        self.lock = threading.Lock()
        self.key = secrets.token_bytes(32)
        self.instance = secrets.token_hex(16)
        self.used = {}
        self.active = None
        with dispatch._transaction(db):
            db.execute("CREATE TABLE IF NOT EXISTS dot_pair (slot INTEGER PRIMARY KEY, binding TEXT, instance TEXT, state TEXT)")
            db.execute("""INSERT INTO dot_pair VALUES (1, ?, ?, NULL) ON CONFLICT(slot) DO UPDATE
                          SET instance=excluded.instance, binding=excluded.binding,
                              state=CASE WHEN binding=excluded.binding THEN state END""", (digest(binding), self.instance))

    def stored(self, db):
        row = db.execute("SELECT state FROM dot_pair WHERE slot=1 AND instance=?", (self.instance,)).fetchone()
        if row is None:
            raise Replaced
        return row[0]

    def session(self, db, now):
        self.used = {code: expiry for code, expiry in self.used.items() if expiry > now}
        if self.active and self.active["expires"] <= now:
            self.active = None
        if db is not None:
            saved = self.stored(db)
            if saved:
                state = json.loads(saved)
                if time.time() < state["until"]:
                    return state
                nested = db.in_transaction
                db.execute("UPDATE dot_pair SET state=NULL WHERE slot=1 AND instance=? AND state=?",
                           (self.instance, saved))
                if not nested:
                    db.commit()
        return self.active

    @staticmethod
    def matches(session, token):
        return bool(session and token and re.fullmatch("[0-9a-f]{72}", token)
                    and secrets.compare_digest(session["digest"], digest(token)))

    def signed(self, value):
        return value + hmac.digest(self.key, value.encode("ascii"), "sha256").hex()[:24]

    def valid(self, code, now):
        return (isinstance(code, str) and re.fullmatch("[0-9a-f]{48}", code)
                and code not in self.used and int(code[:8], 16) > now
                and secrets.compare_digest(self.signed(code[:24]), code))

    def pending(self, token, now):
        return (token and re.fullmatch("[0-9a-f]{72}", token) and self.valid(token[:48], now)
                and secrets.compare_digest(self.signed(token[:48]), token))

    def start(self, token, db=None):
        with self.lock:
            now = time.monotonic()
            if self.matches(self.session(db, now), token):
                return token, {}
            if not self.pending(token, now):
                code = self.signed(f"{int(now) + 300:08x}" + secrets.token_hex(8))
                token = self.signed(code)
            return token, {"code": token[:48]}

    def request(self, db, root, enabled, data, guest=None):
        with self.lock:
            now = time.monotonic()
            current = self.session(db, now)
            if guest is not None:
                if data["action"] == "read" and self.pending(guest, now):
                    return {"code": guest[:48]}
                if data["action"] not in ("read", "read_context", "propose", "run", "confirm") or not self.matches(current, guest):
                    raise PermissionError
            result = self._request(db, root, enabled, data, guest, current is not None)
            if result is not None:
                return result
            if guest is not None:
                raise PermissionError
            return self._request(db, root, enabled, data, guest, False)

    def _request(self, db, root, enabled, data, guest, was_active):
        with dispatch._transaction(db) as timestamp:
            now = time.monotonic()
            session = self.session(db, now)
            if was_active and not session:
                return None  # Commit expiry separately before validating any owner action.
            if session is self.active and session:
                session = deepcopy(session)
            action = data["action"]
            if guest is not None:
                if not self.matches(session, guest):
                    raise PermissionError
            elif action == "revoke":
                dispatch._fields(data, {"action", "id"})
                if session and data["id"] != session["id"]:
                    raise ValueError("Pairing changed")
                db.execute("UPDATE dot_pair SET state=NULL WHERE slot=1")
                self.active = None
                return {}
            elif action not in ("link", "read", "approve", "reject", "remove_limit", "share_library"):
                raise ValueError("Unsupported action")
            if not session and action == "read":
                return {}

            if not session and action != "link":
                raise ValueError("Expired")
            project = session["project"] if session else data["project"]
            snapshot = dispatch.request(db, {"action": "list"}, enabled, project=project)
            if action == "link":
                dispatch._fields(data, {"action", "code", "project", "notes", "proposals", "persistent", "auto", "uncapped"})
                code, project, notes = data["code"], data["project"], data["notes"]
                persistent, auto = data.get("persistent", False), data.get("auto")
                uncapped = data.get("uncapped", False)
                known = project == "scratch" or any(project in t["projects"] for t in snapshot["targets"].values())
                if (session or not self.valid(code, now) or not known or type(data["proposals"]) is not bool
                        or type(persistent) is not bool or (persistent and notes)
                        or type(uncapped) is not bool or (uncapped and not (persistent and data["proposals"]))
                        or (data["proposals"] and not routes(snapshot, project))):
                    raise ValueError("Invalid pairing")
                if auto is not None:
                    dispatch._fields(auto, {"agent", "minutes"})
                    if (not persistent or not data["proposals"] or type(auto["minutes"]) is not int
                            or not 1 <= auto["minutes"] <= 10
                            or routes(snapshot, project).get(auto["agent"], {}).get("target") != "pc"):
                        raise ValueError("Invalid automatic approval")
                context = inventory.context(root, notes, project)
                session = dict(digest=digest(self.signed(code)), id=secrets.token_hex(16), project=project, notes=notes,
                               persistent=persistent, until=timestamp + (PAIR_LIFETIME if persistent else 1800),
                               expires=now + 1800, proposals=data["proposals"], auto=auto, requests={},
                               next=secrets.token_hex(16), day=timestamp // dispatch.DAY, used=0, uncapped=uncapped)
            elif action == "remove_limit":
                dispatch._fields(data, {"action", "id"})
                if not session["persistent"] or not session["proposals"] or data["id"] != session["id"]:
                    raise ValueError("Check pairing and permissions")
                session["uncapped"] = True
            elif action == "share_library":
                dispatch._fields(data, {"action", "id", "revision", "snapshot"})
                revision, version = data["revision"], data["snapshot"]
                if (not session["persistent"] or data["id"] != session["id"]
                        or type(revision) is not int or revision != session.get("shareRev", 0)
                        or type(version) is not int or version < 0):
                    raise ValueError("Check pairing and sharing version")
                files = {}
                if version:
                    current = self.library(db, {"action": "snapshot"})
                    if current["revision"] != version or not current["files"]:
                        raise ValueError("Review the current Library before sharing")
                    files = current["files"]
                session.update(shareRev=revision + 1, sharedFiles=files, sharedVersion=version)
            options = routes(snapshot, project)
            auto = session["auto"]
            if auto:
                options = {k: v for k, v in options.items() if k == auto["agent"] and v["target"] == "pc"}
            requests = session["requests"]
            limited = not session.get("uncapped", False)
            if limited and session["persistent"] and session["day"] != timestamp // dispatch.DAY:
                session.update(day=timestamp // dispatch.DAY, used=0)
            if session["persistent"] and not auto:
                for record in requests.values():
                    if record["status"] == "pending" and timestamp >= record["created"] + 1800:
                        record["status"] = "expired"
            if action != "link":
                try:
                    context = inventory.context(root, session["notes"], project)
                except inventory.Unavailable:
                    raise
                except ValueError:
                    self.active = None
                    raise
            result_id = None
            if action in ("propose", "run", "confirm"):
                if (action != "propose") != bool(auto):
                    raise ValueError("Wrong approval mode")
                fields = {"action", "agent", "prompt", "minutes"}
                dispatch._fields(data, fields | {"slot"} if auto else fields)
                agent, minutes = data["agent"], data["minutes"]
                prompt = dispatch._text(data["prompt"], 4000).strip()
                if not session["proposals"] or not prompt or not (
                        type(minutes) is int and 1 <= minutes <= (auto["minutes"] if auto else 60)):
                    raise ValueError("Invalid proposal")
                existing = next((r for r in requests.values() if r["status"] == "pending" and
                                 (r["agent"], r["minutes"], r["prompt"]) == (agent, minutes, prompt)), None)
                if action == "confirm" and data["slot"] not in requests:
                    if data["slot"] == session["next"]:
                        # Retire the slot before a delayed submission can claim it.
                        session["next"] = secrets.token_hex(16)
                        db.execute("UPDATE dot_pair SET state=? WHERE slot=1", (json.dumps(session),))
                    return {"not_submitted": True}
                if auto and data["slot"] != session["next"]:
                    if data["slot"] not in requests:
                        raise ValueError("Stale request")
                    existing = dispatch.lookup(db, data["slot"])
                    if (existing["agent"], existing["minutes"], existing["prompt"]) != (agent, minutes, prompt):
                        if action == "confirm":
                            return {"not_submitted": True}
                        raise ValueError("Stale request")
                if not existing:
                    if agent not in options:
                        raise ValueError("Destination unavailable")
                    target = options[agent]["target"]
                    if limited and session["used"] >= MAX_PROPOSALS:
                        raise ValueError("Daily limit reached" if session["persistent"] else
                                         "Revoke access and pair again to request more jobs")
                    if any(r["status"] == "pending" for r in requests.values()):
                        raise ValueError("Review the pending proposal first")
                    key = session["next"]
                    requests[key] = dict(id=key, agent=agent, target=target, minutes=minutes,
                                         prompt=prompt, project=project, status="pending", created=timestamp)
                    if auto:
                        enqueue(db, requests[key], enabled, automatic=True)
                        requests[key] = dict(id=key, status="approved")
                    elif len(requests) > VISIBLE_JOBS:
                        del requests[next(iter(requests))]
                    session["next"] = secrets.token_hex(16)
                    if limited:
                        session["used"] += 1
                    result_id = key
                else:
                    result_id = existing["id"]
            elif action in ("approve", "reject"):
                dispatch._fields(data, {"action", "id"})
                record = requests[data["id"]]
                if record["status"] != "pending":
                    raise ValueError("Already reviewed")
                if action == "approve":
                    enqueue(db, record, enabled)
                else:
                    record["status"] = "rejected"

            if action not in ("read", "read_context", "confirm") and session["persistent"]:
                db.execute("UPDATE dot_pair SET state=? WHERE slot=1", (json.dumps(session),))
            elif action == "link":
                db.execute("UPDATE dot_pair SET state=NULL WHERE slot=1")
            visible = []
            for key in list(requests)[-VISIBLE_JOBS:]:
                record = requests[key]
                if record["status"] == "approved":
                    visible.append(dispatch.lookup(db, record["id"]))
                else:
                    visible.append(record)
            activity = [{k: j[k] for k in ("target", "agent", "status", "minutes", "tokens", "usd", "updated")}
                        for j in snapshot["jobs"] if j["project"] == project and j["id"] not in requests
                        and (not auto or (j["agent"] == auto["agent"] and j["target"] == "pc"))]
            remaining = MAX_PROPOSALS - session["used"] if limited else None
            state = dict(project=project, context=context, routes=options, budget=snapshot["budget"], activity=activity,
                         remaining=remaining if session["proposals"] else 0,
                         proposals=session["proposals"], jobs=visible, until=session["until"],
                         persistent=session["persistent"], auto=auto)
            if result_id:
                state["submitted"] = result_id
            if auto:
                state["grant"] = digest(session["id"])[:32]
                state["slot"] = session["next"]
                state["now"] = timestamp
            if session["persistent"]:
                files = session.get("sharedFiles", {})
                state["sharedFiles"] = sorted(files)
                if guest is None:
                    state.update(shareRev=session.get("shareRev", 0), sharedVersion=session.get("sharedVersion", 0))
                elif files:
                    state["shareTag"] = digest(session["id"] + str(session["shareRev"]))[:32]
                    if action == "read_context":
                        dispatch._fields(data, {"action", "file"})
                        name = data.get("file", "")
                        if not isinstance(name, str):
                            raise ValueError("Invalid file")
                        state["context"] = files.get(name, "")
            if guest is None:
                state["id"] = session["id"]
        if action == "link":
            self.used[code] = int(code[:8], 16)
        if not session["persistent"]:
            self.active = session
        return state
