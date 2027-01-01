"""Local writing desk, supervised CLI sessions and reviewed blog changes."""
import fcntl
import base64
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import json
import os
from contextlib import closing, ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import delivery
import cms
import runner
import inventory
import office
import hub

LOCAL = runner.LOCAL
ADDRESS = ("127.0.0.1", 0)
busy = set()
guard = threading.Lock()
ASSETS = {"/remote.js": ("remote.js", "text/javascript"), "/remote.css": ("remote.css", "text/css"),
          "/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/fleet.js": ("fleet.js", "text/javascript"),
          "/inventory.js": ("inventory.js", "text/javascript"), "/inventory.css": ("inventory.css", "text/css"),
          "/hub.js": ("hub.js", "text/javascript"), "/hub.css": ("hub.css", "text/css"),
          "/blog.js": ("blog.js", "text/javascript"), "/blog.css": ("blog.css", "text/css")}

ASSETS.update(office.ASSETS)


def checked_file(path, base=ROOT):
    target = base / path
    if target.resolve() != target or not target.is_file():
        raise ValueError("Không đọc được tài liệu bên trong kho.")
    return target


def read(path, base=ROOT):
    return checked_file(path, base).read_text(encoding="utf-8")


def library_note(markdown):
    title, _, body = markdown.partition("\n")
    return {"title": title.lstrip("# "), "body": body.strip()}


def library(db):
    data = {name: read(name + ".md", runner.DATA) if (runner.DATA / (name + ".md")).exists() else ""
            for name in ("profile", "pending", "sources")}
    data["blog"] = bool(delivery.REPO)
    url = os.environ.get("WORKSPACE_BLOG_URL", "")
    data["blogUrl"] = url.rstrip("/") if re.fullmatch(r"https://[a-zA-Z0-9.-]+/?", url) else ""
    data["knowledge"] = []
    for path in sorted((runner.DATA / "knowledge").glob("*.md")):
        data["knowledge"].append(library_note(read(path.relative_to(runner.DATA), runner.DATA)))
    fields = ("id", "title", "rev", "updated", "pr")
    drafts = [{k: doc.get(k) for k in fields} for (raw,) in db.execute("SELECT doc FROM drafts")
              for doc in (json.loads(raw),)]
    data["drafts"] = sorted(drafts, key=lambda item: item["updated"], reverse=True)
    return data


def load_draft(db, payload):
    key = payload.get("id") if isinstance(payload, dict) else None
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Mã bản nháp không hợp lệ.")
    row = db.execute("SELECT doc FROM drafts WHERE id = ?", (key,)).fetchone()
    return {"draft": json.loads(row[0]) if row else None}


class Conflict(Exception):
    pass


class Busy(Conflict):
    pass


def change(db, route, payload):
    if not isinstance(payload, dict):
        raise ValueError("Dữ liệu không hợp lệ.")
    key, rev = payload.get("id"), payload.get("rev")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key) or type(rev) is not int:
        raise ValueError("Mã bài hoặc phiên bản không hợp lệ.")
    with guard:
        if key in busy:
            raise Busy("Bài này đang được xử lý trong tab khác. Giữ bản đang viết và thử lại.")
        busy.add(key)
    try:
        return update(db, route, payload, key, rev)
    finally:
        with guard:
            busy.remove(key)


def update(db, route, payload, key, rev):
    row = db.execute("SELECT doc FROM drafts WHERE id = ?", (key,)).fetchone()
    current = json.loads(row[0]) if row else None
    if rev != (current["rev"] if current else 0):
        raise Conflict("Bản trên máy đã thay đổi. Tải bản đang viết về trước khi mở lại để đối chiếu.")
    if route == "/api/save":
        if set(payload) != {"id", "rev", "slug", "title", "body", "summary", "kind"}:
            raise ValueError("Chỉ lưu các trường của bài viết.")
        draft = dict(payload, rev=rev + 1, updated=datetime.now(timezone.utc).isoformat(), pr="")
        delivery.validate(draft, exporting=False)
    elif route == "/api/publish" and current and set(payload) == {"id", "rev", "confirm"} and payload["confirm"] is True:
        draft = current
        draft["pr"] = delivery.publish(draft)
    else:
        raise ValueError("Cần lưu và xác nhận chính xác phiên bản sắp gửi.")
    db.execute("INSERT OR REPLACE INTO drafts VALUES (?, ?)", (key, json.dumps(draft)))
    db.commit()
    return draft


def connect():
    return sqlite3.connect(runner.modes.local(LOCAL / "drafts.sqlite3"), timeout=3)


def appearance(db, payload):
    db.execute("CREATE TABLE IF NOT EXISTS appearance (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
    if payload == {}:
        return dict(db.execute("SELECT name, value FROM appearance"))
    if not isinstance(payload, dict) or set(payload) != {"name", "value"}:
        raise ValueError("Tùy chọn không hợp lệ.")
    name, value = payload["name"], payload["value"]
    if not isinstance(value, str) or not isinstance(name, str):
        raise ValueError("Tùy chọn không hợp lệ.")
    if name in ("avatar", "wallpaper"):
        if value:
            prefix, _, encoded = value.partition(",")
            if len(encoded) > (850000 if name == "avatar" else 5800000):
                raise ValueError("Ảnh quá lớn. Chọn ảnh nhỏ hơn.")
            try:
                raw = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise ValueError("Ảnh không hợp lệ.") from None
            if not ((prefix == "data:image/webp;base64" and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP")
                    or (prefix == "data:image/png;base64" and raw.startswith(b"\x89PNG\r\n\x1a\n"))):
                raise ValueError("Ảnh không hợp lệ.")
    elif value not in {"lang": ("vi", "en"), "layout": ("list", "board"),
                       "strength": tuple(map(str, range(10, 101, 5)))}.get(name, ()):
        raise ValueError("Tùy chọn không hợp lệ.")
    if value:
        db.execute("INSERT OR REPLACE INTO appearance VALUES (?, ?)", (name, value))
    else:
        db.execute("DELETE FROM appearance WHERE name = ?", (name,))
    db.commit()
    return {}


class DeskServer(ThreadingHTTPServer):
    def __init__(self, *args):
        super().__init__(*args)
        self.slots = threading.BoundedSemaphore(24)
        self.session = secrets.token_urlsafe(32)
        self.cipher = AESGCM(base64.urlsafe_b64decode(self.session + "="))
        self.seen = set()

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(8)
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        def stop_reading():
            try:
                self.request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.deadline = threading.Timer(12, stop_reading)
        self.deadline.start()
        try:
            super().handle()
        finally:
            self.deadline.cancel()

    def log_message(self, *args):
        pass

    def reply(self, status, body, mime="application/json"):
        if mime == "application/json":
            body = json.dumps(body, ensure_ascii=False)
        data = body.encode("utf-8")
        if hasattr(self, "response_context"):
            iv = secrets.token_bytes(12)
            data = iv + self.server.cipher.encrypt(iv, data, self.response_context + str(status).encode())
            mime = "application/octet-stream"
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", office.CSP if self.path in office.ASSETS else "default-src 'none'; script-src 'self'; style-src 'self'; img-src data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def request_data(self):
        host = "%s:%s" % self.server.server_address
        if self.headers.get("Host") != host:
            return self.reply(403, {"error": "Sai địa chỉ."})
        if self.path in office.ASSETS and runner.ORG:
            return self.reply(404, {"error": "Không tìm thấy."})
        if self.command == "GET" and self.path in ASSETS:
            path, mime = ASSETS[self.path]
            return self.reply(200, read("web/" + path), mime)
        if self.command != "POST" or self.path not in ("/api/hub", "/api/inventory", "/api/library", "/api/draft", "/api/save", "/api/publish", "/api/blog", "/api/fleet", "/api/appearance"):
            return self.reply(404, {"error": "Không tìm thấy."})
        if (self.headers.get("Origin") != "http://" + host or self.headers.get("X-Desk") != "1"
                or self.headers.get_content_type() != "application/octet-stream" or "Transfer-Encoding" in self.headers):
            return self.reply(403, {"error": "Yêu cầu không hợp lệ."})
        size = int(self.headers.get("Content-Length", "0"))
        if not 28 < size <= (6000000 if self.path == "/api/appearance" else 512000):
            return self.reply(413, {"error": "Kiểm tra dung lượng bài viết."})
        data = self.rfile.read(size)
        self.deadline.cancel()
        iv, message = data[:12], data[12:]
        try:
            plain = self.server.cipher.decrypt(iv, message, self.path.encode())
        except (InvalidTag, ValueError):
            return self.reply(403, {"error": "Phiên không hợp lệ."})
        with guard:
            if iv in self.server.seen:
                return self.reply(409, {"error": "Trùng yêu cầu."})
            self.server.seen.add(iv)
        self.response_context = b"reply" + iv
        payload = json.loads(plain.decode("utf-8"))
        if runner.ORG:
            if self.path == "/api/library":
                return self.reply(200, {"org": runner.ORG, "drafts": []})
            if self.path not in ("/api/fleet", "/api/appearance", "/api/inventory"):
                return self.reply(403, {"error": "Tính năng cá nhân đã tắt."})
        if self.path == "/api/blog":
            return self.reply(200, cms.request(payload))
        if self.path == "/api/fleet":
            return self.reply(200, runner.request(payload))
        with closing(connect()) as db:
            if self.path == "/api/hub":
                return self.reply(200, hub.request(db, payload, getattr(self.server, "phone", None)))
            if self.path == "/api/inventory":
                return self.reply(200, inventory.request(LOCAL / "inventory", db, payload, set(runner.projects())))
            if self.path == "/api/appearance":
                return self.reply(200, appearance(db, payload))
            if self.path == "/api/draft":
                return self.reply(200, load_draft(db, payload))
            result = library(db) if self.path == "/api/library" else change(db, self.path, payload)
            self.reply(200, result)

    def handle_request(self):
        try:
            self.request_data()
        except Conflict as exc:
            self.reply(409, {"error": str(exc), "busy": isinstance(exc, Busy)})
        except (json.JSONDecodeError, UnicodeError, RecursionError, OverflowError):
            self.reply(400, {"error": "Không đọc được dữ liệu gửi lên."})
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})
        except sqlite3.OperationalError:
            self.reply(503, {"error": "Kho đang bận hoặc chưa ghi được. Giữ tab này và thử lại."})
        except (ConnectionError, TimeoutError):
            return
        except Exception:
            self.reply(502, {"error": "Thao tác chưa hoàn tất. Kiểm tra GitHub CLI và thử lại đúng bản đã lưu."})

    do_GET = do_POST = handle_request


class PhoneHandler(Handler):
    def request_data(self):
        remote = self.server.phone
        if (runner.ORG or self.headers.get_all("Host") != [remote.host]
                or self.headers.get_all("Tailscale-User-Login") != [remote.login]):
            return self.reply(403, {})
        if self.command == "GET" and self.path in ("/", "/phone.js", "/phone.css"):
            path, mime = {"/": ("phone.html", "text/html"), "/phone.js": ("phone.js", "text/javascript"),
                          "/phone.css": ("phone.css", "text/css")}[self.path]
            return self.reply(200, read("web/" + path), mime)
        if (self.command != "POST" or self.path != "/control" or "Transfer-Encoding" in self.headers
                or self.headers.get_all("Origin") != ["https://" + remote.host]
                or self.headers.get_content_type() != "application/json"):
            return self.reply(403, {})
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 1024:
            return self.reply(413, {})
        result = remote.control(json.loads(self.rfile.read(size)))
        self.reply(200 if result else 403, result or {})


def main():
    global LOCAL
    os.umask(0o077)
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=str)
    args = parser.parse_args()
    if args.work == "":
        parser.error("Thiếu tên công ty.")
    if not args.work:
        if not runner.DATA.is_absolute() or runner.DATA.resolve() != runner.DATA:
            parser.error("WORKSPACE_DATA must be an absolute directory without symlinks.")
        runner.DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    runner.configure(args.work or "")
    LOCAL = runner.LOCAL
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.default_int_handler)
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    if LOCAL.is_symlink():
        sys.exit("Thư mục .desk phải nằm trên máy này.")
    launch = LOCAL / "open.html"
    with (runner.PROFILE / "starting").open("a") as starting, (LOCAL / "lock").open("a") as lock, \
            (runner.PROFILE / "owner").open("a") as owner:
        fcntl.flock(starting, fcntl.LOCK_EX)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            subprocess.run(["open", str(launch)], check=True)
            return
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Hồ sơ đang chạy từ thư mục khác. Dừng phiên đó trước.")
        launch.unlink(missing_ok=True)
        with closing(connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, doc TEXT NOT NULL)")
        with DeskServer(ADDRESS, Handler) as server, ExitStack() as stack:
            if not runner.ORG and runner.SETTINGS["enabled"] and runner.SETTINGS.get("phone"):
                server.phone = hub.Phone(runner.SETTINGS["phone"])
                mobile = stack.enter_context(DeskServer(ADDRESS, PhoneHandler))
                mobile.phone = server.phone
                mobile.phone.listener = mobile.socket
                threading.Thread(target=mobile.serve_forever, daemon=True).start()
                stack.callback(mobile.shutdown)
                stack.callback(server.phone.stop_proxy)
            url = "http://%s:%s/" % server.server_address
            launch.write_text('<meta http-equiv="refresh" content="0;url=' + url + '#' + server.session + '">')
            fcntl.flock(starting, fcntl.LOCK_UN)
            try:
                subprocess.run(["open", str(launch)], check=True)
                print("Bàn làm việc đang chạy trên máy này. Nhấn Ctrl+C để dừng.", flush=True)
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                runner.shutdown()
                launch.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
