"""Private links to authenticated CC Hub sessions. The browser opens Hub directly."""
import json
import re
import secrets
import subprocess
import sys
import threading
import time

import runner

HOME = "https://cc.khoindq.com/#/"
SESSION = re.compile(re.escape(HOME) + r"s/[A-Za-z0-9_]{1,128}")


def elapsed():
    # macOS CLOCK_MONOTONIC includes sleep, unlike Python's mach_absolute_time.
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def qr(url):
    try:
        import segno
    except ImportError:
        return ""
    return segno.make_qr(url).png_data_uri(scale=7)


# Both processes keep the port reserved if Workspace or the supervisor exits unexpectedly.
SERVE = """
import select, signal, subprocess, sys
proxy = subprocess.Popen(["tailscale", "serve", "--https=8443", sys.argv[1]],
                         stdin=subprocess.DEVNULL, pass_fds=(int(sys.argv[2]),))
while proxy.poll() is None:
    if select.select([sys.stdin], [], [], 0.1)[0]:
        proxy.send_signal(signal.SIGINT)
        try:
            proxy.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proxy.kill()
            proxy.wait()
        break
"""


class Phone:
    """One personal run, one paired tab. No desktop session or prompts on this endpoint."""
    def __init__(self, config):
        host, login = config["host"], config["login"]
        if (runner.ORG or not re.fullmatch(r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net", host)
                or not re.fullmatch(r"[!-~]{1,254}", login)):
            raise ValueError("Kiểm tra tên máy và tài khoản Tailscale cá nhân.")
        self.host = host + ":8443"
        self.login = login
        self.setup = threading.RLock()
        self.proxy = None
        self.clear()

    def serving(self):
        return self.proxy is not None and self.proxy.poll() is None

    def serve(self):
        target = "http://127.0.0.1:" + str(self.listener.getsockname()[1])
        started = not self.serving()
        if started:
            self.stop_proxy()
            fd = self.listener.fileno()
            self.proxy = subprocess.Popen([sys.executable, "-ISB", "-c", SERVE, target, str(fd)],
                                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          pass_fds=(fd,), start_new_session=True)
        deadline = time.monotonic() + 4
        try:
            while self.serving():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    status = subprocess.run(["tailscale", "serve", "status", "--json"], timeout=min(1, remaining),
                                            capture_output=True, check=True)
                except subprocess.TimeoutExpired:
                    continue
                config = json.loads(status.stdout) or {}
                routes = config.get("Foreground", {}).values()
                matches = [r["Web"][self.host] for r in routes if self.host in r.get("Web", {})]
                handlers = matches[0].get("Handlers", {}) if matches else {}
                if (self.host in config.get("Web", {}) or len(matches) > 1 or set(handlers) - {"/"}
                        or any(entry.get("AllowFunnel", {}).get(self.host) for entry in (config, *routes))):
                    self.stop_proxy()
                    break
                if handlers.get("/", {}).get("Proxy", "").rstrip("/") == target and self.serving():
                    return
                time.sleep(0.2)
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
            pass
        if started:
            self.stop_proxy()
        raise ValueError("Chưa xác nhận được Tailscale Serve. Kiểm tra CLI, HTTPS, tên máy và cổng 8443.")

    def stop_proxy(self):
        with self.setup:
            with runner.LOCK:
                self.clear()
            if self.proxy:
                self.proxy.stdin.close()
                self.proxy.wait()
                self.proxy = None

    def clear(self):
        self.key = self.proc = self.pin = self.token = None
        self.expires = 0

    def active(self):
        return (not runner.ORG and elapsed() < self.expires and self.key in runner.ACTIVE
                and runner.ACTIVE[self.key][1] is self.proc and self.proc.poll() is None and self.serving())

    def desktop(self, key, action, run=None):
        if runner.ORG or not key:
            raise ValueError("Cần một phiên cá nhân.")
        with self.setup:
            with runner.LOCK:
                job = runner.read(key)
                target = runner.ACTIVE.get(key)
                current = (target is not None and bool(run) and job.get("run_id") == run
                           and target[1].poll() is None)
                if action == "revoke":
                    if not current or key != self.key or self.proc is not target[1]:
                        raise ValueError("Phiên đã đổi. Mở lại phiên đang chạy.")
                    self.clear()
                running = current and not runner.closing and job["status"] in ("running", "paused")
                if action != "pair":
                    return dict(qr="", active=current and self.active() and key == self.key, running=running)
                if not running:
                    raise ValueError("Mở lại phiên đang chạy hoặc tạm dừng.")
            pin = secrets.token_urlsafe(32)
            image = qr("https://" + self.host + "/#" + pin)
            if not image:
                raise ValueError("Cần cài segno để ghép đôi.")
            previous = self.proxy
            self.serve()
            with runner.LOCK:
                if (not runner.closing and runner.ACTIVE.get(key) is target and job.get("run_id") == run
                        and job["status"] in ("running", "paused") and target[1].poll() is None and self.serving()):
                    self.key, self.proc = key, target[1]
                    self.pin, self.token = pin, None
                    self.expires = elapsed() + 120
                    return dict(qr=image, active=True, running=True)
            if self.proxy is not previous:
                self.stop_proxy()
            raise ValueError("Phiên đã kết thúc.")

    def control(self, data):
        with runner.LOCK:
            if not self.active() or not isinstance(data, dict):
                return None
            action, token = data.get("action"), data.get("token")
            expected = self.pin if action == "pair" else self.token
            if not expected or not isinstance(token, str) or not token.isascii() or not secrets.compare_digest(expected, token):
                return None
            result = {}
            if action == "pair":
                self.pin = None
                self.token = result["token"] = secrets.token_urlsafe(32)
                self.expires = elapsed() + 1800
            elif action in ("pause", "resume", "stop"):
                runner.control(self.key, action)
            elif action == "disconnect":
                self.clear()
                return {"status": "closed"}
            elif action != "view":
                return None
            job = runner.ACTIVE[self.key][0]
            return dict(result, status=job["status"], agent=job["agent"], project=job["project"])


def request(db, data, phone=None):
    if not runner.ORG and phone and isinstance(data, dict) and data.get("action") in ("phone", "pair", "revoke"):
        return phone.desktop(data.get("id"), data["action"], data.get("run"))
    if runner.ORG or not isinstance(data, dict) or data.get("action") not in ("get", "link"):
        raise ValueError("CC Hub chỉ dùng cho công việc cá nhân.")
    key = data.get("id")
    if key == "" and data["action"] == "get":
        return {"url": HOME, "qr": qr(HOME)}
    with runner.LOCK:
        runner.read(key)
    db.execute("CREATE TABLE IF NOT EXISTS hub_links (task TEXT PRIMARY KEY, url TEXT NOT NULL)")
    if data["action"] == "link":
        url = data.get("url")
        if url == "":
            db.execute("DELETE FROM hub_links WHERE task = ?", (key,))
        elif isinstance(url, str) and SESSION.fullmatch(url):
            db.execute("INSERT OR REPLACE INTO hub_links VALUES (?, ?)", (key, url))
        else:
            raise ValueError("Cần liên kết phiên riêng của CC Hub.")
        db.commit()
    row = db.execute("SELECT url FROM hub_links WHERE task = ?", (key,)).fetchone()
    url = row[0] if row and SESSION.fullmatch(row[0]) else ""
    return {"url": url, "qr": qr(url) if url else "", "phone": phone is not None}
