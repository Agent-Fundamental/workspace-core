"""Short-lived, owner-paired access to one personal project."""
import hmac
import re
import secrets
import threading
import time

import dispatch
import inventory

MAX_PROPOSALS = 8


def routes(snapshot, project):
    options = {}
    for target, machine in snapshot["targets"].items():
        if machine["enabled"] and project in machine["projects"]:
            for agent in machine["agents"]:
                if agent in dispatch.AGENTS[target]:
                    options[agent] = dict(target=target, online=machine["online"])
    return options


class Access:
    def __init__(self):
        self.lock = threading.Lock()
        self.key = secrets.token_bytes(32)
        self.used = {}
        self.active = None

    def expire(self, now):
        self.used = {code: expiry for code, expiry in self.used.items() if expiry > now}
        if self.active and self.active["expires"] <= now:
            self.active = None

    def signed(self, value):
        return value + hmac.digest(self.key, value.encode("ascii"), "sha256").hex()[:24]

    def valid(self, code, now):
        return (isinstance(code, str) and re.fullmatch("[0-9a-f]{48}", code)
                and code not in self.used and int(code[:8], 16) > now
                and secrets.compare_digest(self.signed(code[:24]), code))

    def pending(self, token, now):
        return (token and re.fullmatch("[0-9a-f]{72}", token) and self.valid(token[:48], now)
                and secrets.compare_digest(self.signed(token[:48]), token))

    def start(self, token):
        with self.lock:
            now = time.monotonic()
            self.expire(now)
            if self.active and token == self.active["token"]:
                return token, {}
            if not self.pending(token, now):
                code = self.signed(f"{int(now) + 300:08x}" + secrets.token_hex(8))
                token = self.signed(code)
            return token, {"code": token[:48]}

    def request(self, db, root, enabled, data, guest=None):
        with self.lock:
            now = time.monotonic()
            self.expire(now)
            action = data["action"]
            if guest is not None:
                if action == "read" and self.pending(guest, now):
                    return {"code": guest[:48]}
                if not self.active or guest != self.active["token"] or action not in ("read", "propose"):
                    raise PermissionError
            elif action == "revoke":
                dispatch._fields(data, {"action", "id"})
                if self.active and data["id"] != self.active["id"]:
                    raise ValueError("Pairing changed")
                self.active = None
                return {}
            elif action not in ("link", "read", "approve", "reject"):
                raise ValueError("Unsupported action")
            if not self.active and action == "read":
                return {}

            if not self.active and action != "link":
                raise ValueError("Expired")
            project = self.active["project"] if self.active else data["project"]
            snapshot = dispatch.request(db, {"action": "list"}, enabled, project=project)
            if action == "link":
                dispatch._fields(data, {"action", "code", "project", "notes", "proposals"})
                code, project, notes = data["code"], data["project"], data["notes"]
                known = project == "scratch" or any(project in t["projects"] for t in snapshot["targets"].values())
                if (self.active or not self.valid(code, now) or not known or type(data["proposals"]) is not bool
                        or (data["proposals"] and not routes(snapshot, project))):
                    raise ValueError("Invalid pairing")
                context = inventory.context(root, notes, project)
                self.used[code] = int(code[:8], 16)
                self.active = dict(token=self.signed(code), id=secrets.token_hex(16), project=project, notes=notes,
                                   expires=now + 1800, proposals=data["proposals"], requests={})
            session = self.active
            options = routes(snapshot, project)
            requests = session["requests"]
            if action != "link":
                try:
                    context = inventory.context(root, session["notes"], project)
                except inventory.Unavailable:
                    raise
                except ValueError:
                    self.active = None
                    raise
            if action == "propose":
                dispatch._fields(data, {"action", "agent", "prompt", "minutes"})
                agent, minutes = data["agent"], data["minutes"]
                prompt = dispatch._text(data["prompt"], 4000).strip()
                if not session["proposals"] or agent not in options or not prompt or not (
                        type(minutes) is int and 1 <= minutes <= 60):
                    raise ValueError("Invalid proposal")
                target = options[agent]["target"]
                existing = next((r for r in requests.values() if r["status"] == "pending" and
                                 (r["agent"], r["minutes"], r["prompt"]) == (agent, minutes, prompt)), None)
                if not existing:
                    if len(requests) >= MAX_PROPOSALS:
                        raise ValueError("Revoke access and pair again to request more jobs")
                    if any(r["status"] == "pending" for r in requests.values()):
                        raise ValueError("Review the pending proposal first")
                    key = secrets.token_hex(16)
                    requests[key] = dict(id=key, agent=agent, target=target, minutes=minutes,
                                         prompt=prompt, project=project, status="pending")
            elif action in ("approve", "reject"):
                dispatch._fields(data, {"action", "id"})
                record = requests[data["id"]]
                if record["status"] != "pending":
                    raise ValueError("Already reviewed")
                if action == "approve":
                    agent = record["agent"]
                    job = {k: v for k, v in record.items() if k != "status"}
                    with dispatch._transaction(db):
                        snapshot = dispatch.request(db, dict(job, action="create", due=0), enabled, project=project)
                        options = routes(snapshot, project)
                        route = options.get(agent)
                        if not route or route["target"] != record["target"] or (
                                route["target"] == "hub" and not route["online"]):
                            raise ValueError("Destination unavailable")
                        if record["minutes"] + snapshot["budget"]["used"] > snapshot["budget"]["limit"]:
                            raise ValueError("Daily budget exceeded")
                    record["status"] = "approved"
                else:
                    record["status"] = "rejected"

            visible = []
            for record in requests.values():
                if record["status"] == "approved":
                    visible.append(dispatch.lookup(db, record["id"]))
                else:
                    visible.append(record)
            activity = [{k: j[k] for k in ("target", "agent", "status", "minutes", "tokens", "usd", "updated")}
                        for j in snapshot["jobs"] if j["project"] == project and j["id"] not in requests]
            state = dict(project=project, context=context, routes=options, budget=snapshot["budget"], activity=activity,
                         remaining=MAX_PROPOSALS - len(requests) if session["proposals"] else 0,
                         proposals=session["proposals"], jobs=visible, until=int(time.time() + session["expires"] - now))
            if guest is None:
                state["id"] = session["id"]
            return state
