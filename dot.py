"""Short-lived, owner-paired access to one personal project."""
import secrets
import threading
import time

import dispatch
import inventory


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
        self.codes = {}
        self.active = None

    def expire(self, now):
        self.codes = {token: entry for token, entry in self.codes.items() if entry[1] > now}
        if self.active and self.active["expires"] <= now:
            self.active = None

    def start(self, token):
        with self.lock:
            now = time.monotonic()
            self.expire(now)
            if self.active and token == self.active["token"]:
                return token, {}
            if token not in self.codes:
                if len(self.codes) >= 128:
                    raise ValueError("Too many pairing requests")
                token = secrets.token_urlsafe(32)
                self.codes[token] = secrets.token_hex(8), now + 300
            return token, {"code": self.codes[token][0]}

    def request(self, db, root, enabled, data, guest=None):
        with self.lock:
            now = time.monotonic()
            self.expire(now)
            action = data["action"]
            if guest is not None:
                if guest in self.codes and action == "read":
                    return {"code": self.codes[guest][0]}
                if not self.active or guest != self.active["token"] or action not in ("read", "propose"):
                    raise PermissionError
            elif action == "revoke":
                dispatch._fields(data, {"action", "id"})
                if self.active and data["id"] == self.active["id"]:
                    self.active = None
                return {}
            elif action not in ("link", "read", "approve", "reject"):
                raise ValueError("Unsupported action")
            if not self.active and action == "read":
                return {}

            snapshot = dispatch.request(db, {"action": "list"}, enabled)
            if action == "link":
                dispatch._fields(data, {"action", "code", "project", "notes", "proposals"})
                code, project, notes = data["code"], data["project"], data["notes"]
                token = next((k for k, pair in self.codes.items() if pair[0] == code), None)
                if self.active or not token or not routes(snapshot, project) or type(data["proposals"]) is not bool:
                    raise ValueError("Invalid pairing")
                inventory.context(root, notes, project)
                del self.codes[token]
                self.active = dict(token=token, id=secrets.token_hex(16), project=project, notes=notes,
                                   expires=now + 1800, proposals=data["proposals"], requests={})
            session = self.active
            if not session:
                raise ValueError("Expired")
            project = session["project"]
            options = routes(snapshot, project)
            requests = session["requests"]
            try:
                context = inventory.context(root, session["notes"], project)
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
                existing = next((r for r in requests.values() if
                                 (r["agent"], r["minutes"], r["prompt"]) == (agent, minutes, prompt)), None)
                if not existing:
                    if len(requests) >= 8 or any(r["status"] == "pending" for r in requests.values()):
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
                    route = options.get(agent)
                    if not route or route["target"] != record["target"] or (
                            route["target"] == "hub" and not route["online"]):
                        raise ValueError("Destination unavailable")
                    if record["minutes"] + snapshot["budget"]["used"] > snapshot["budget"]["limit"]:
                        raise ValueError("Daily budget exceeded")
                    job = {k: v for k, v in record.items() if k != "status"}
                    snapshot = dispatch.request(db, dict(job, action="create", due=0), enabled)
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
                         proposals=session["proposals"], jobs=visible, until=int(time.time() + session["expires"] - now))
            if guest is None:
                state["id"] = session["id"]
            return state
