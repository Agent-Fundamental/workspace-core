"""Personal Web, one process behind an HTTPS proxy. No desktop API or shell."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

import desk
import dispatch
import dot
import google_login

COOKIE = "__Host-workspace"
GUEST = "__Host-workspace-dot"
HEADERS = {
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin", "Strict-Transport-Security": "max-age=31536000",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src data:; "
                               "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
}
ASSETS = {**desk.ASSETS, "/login.js": ("login.js", "text/javascript"), "/login.css": ("login.css", "text/css")}
ASSETS.update({"/dot": ("dot.html", "text/html"), "/dot.js": ("dot.js", "text/javascript")})
PUBLIC = (set(desk.office.ASSETS) - {"/office"}) | {"/login.css", "/login.js", "/dot", "/dot.js"}
ACTIONS = {"/api/library", "/api/draft", "/api/save", "/api/appearance", "/api/inventory", "/api/jobs"}
BLOG = {"/api/blog", "/api/publish"}


def response(data, status=200):
    return JSONResponse(data, status_code=status, headers=HEADERS)


def office_response(asset, mime):
    headers = {**HEADERS, "Content-Security-Policy": desk.office.CSP}
    return FileResponse(desk.checked_file("web/" + asset), media_type=mime, headers=headers)


def valid(token, digest):
    return bool(digest and isinstance(token, str) and re.fullmatch(r"[\w-]{43}", token, re.ASCII)
                and secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), digest))


def disk_library():
    root = desk.runner.DATA
    try:
        if any(p.exists() or p.is_symlink() for p in (root / name for name in ("profile.md", "sources.md", "pending.md"))):
            return True
        notes = root / "knowledge"
        if notes.is_symlink():
            return True
        return notes.exists() and any(p.match("*.md") for p in notes.iterdir())
    except OSError:
        return True


def web_library(db, data):
    snapshot = data == {"action": "snapshot"}
    disk = disk_library()
    if disk and data:
        raise desk.Conflict("This Library is file-based. Use the normal Library view and update files on disk.")
    result = desk.library(db)
    result["blog"] = bool(desk.delivery.REPO and os.environ.get("GH_TOKEN"))
    if not disk and (result["profile"] or result["sources"] or result["pending"] or result["knowledge"] or disk_library()):
        raise desk.Conflict("Library changed on disk. Reload and try again.")
    if disk:
        return dict(result, revision=None, filenames=[])
    if data and not snapshot:
        if set(data) != {"action", "revision", "files"} or data["action"] != "sync":
            raise ValueError
        files = data["files"]
        if type(data["revision"]) is not int or not isinstance(files, dict) or not 2 <= len(files) <= 8:
            raise ValueError
        if "profile.md" not in files:
            raise ValueError
        files = files.copy()
        for name, raw in files.items():
            dispatch._text(name, 80)
            if name != "profile.md" and not re.fullmatch(r"knowledge/[a-z][a-z0-9-]{0,31}\.md", name):
                raise ValueError
            if not isinstance(raw, str):
                raise ValueError
            raw = dispatch._text(raw.replace("\r\n", "\n").replace("\r", "\n"), 4000)
            files[name] = raw
            note = desk.library_note(raw)
            if not raw.startswith("# ") or not note["title"].strip() or not note["body"]:
                raise ValueError
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT revision, files FROM library WHERE slot=1").fetchone()
    revision, saved = (row[0], json.loads(row[1])) if row else (0, {})
    if snapshot:
        return {"revision": revision, "files": saved}
    if data:
        if data["revision"] != revision or (saved and saved.keys() != files.keys()):
            raise desk.Conflict("Library changed. Review the current files before syncing.")
        if saved != files:
            revision += 1
            db.execute("INSERT OR REPLACE INTO library VALUES (1, ?, ?)", (revision, json.dumps(files)))
            saved = files
        if disk_library():
            raise desk.Conflict("Files appeared on disk. Review the Library before syncing.")
        db.commit()
    if saved:
        result["profile"] = saved["profile.md"]
        result["knowledge"] = [desk.library_note(saved[name]) for name in sorted(saved) if name != "profile.md"]
    return dict(result, revision=revision, filenames=sorted(saved))


def run(path, data, enabled):
    with closing(desk.connect()) as db:
        if path == "/worker":
            return dispatch.worker(db, enabled, data)
        if path == "/api/jobs":
            return dispatch.request(db, data, enabled, inventory_root=desk.LOCAL / "inventory",
                                    portrait_library=lambda: web_library(db, {"action": "snapshot"}))
        if path == "/api/library":
            return web_library(db, data)
        if path == "/api/inventory":
            targets = dispatch.request(db, {"action": "list"}, enabled)["targets"]
            projects = {p for target in enabled for p in targets[target]["projects"]} | {"scratch"}
            result = desk.inventory.request(desk.LOCAL / "inventory", db, data, projects)
            if data["action"] == "list":
                result["projects"] = sorted(projects)
            return result
        if path == "/api/appearance":
            return desk.appearance(db, data)
        if path == "/api/draft":
            return desk.load_draft(db, data)
        if path == "/api/blog":
            return desk.cms.request(data)
        return desk.change(db, path, data)


def create():
    os.umask(0o077)
    origin = os.environ.get("WORKSPACE_ORIGIN") or "https://" + os.environ.get("RAILWAY_PUBLIC_DOMAIN", "")
    if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+", origin):
        raise ValueError("Set WORKSPACE_ORIGIN to your exact HTTPS origin.")
    keys = {k: os.getenv("WORKSPACE_" + k.upper() + "_HASH") for k in ("owner", "pc", "hub")}
    keys = {k: v for k, v in keys.items() if v}
    if ("owner" not in keys or len(set(keys.values())) != len(keys)
            or any(not re.fullmatch("[a-f0-9]{64}", v) for v in keys.values())):
        raise ValueError("Configure separate key hashes with setup_keys.py.")
    google = google_login.GoogleLogin(origin)
    exchanges = asyncio.Semaphore(3)
    root = Path(os.environ.get("WORKSPACE_DATA", "/data"))
    if not root.is_absolute() or root.resolve() != root or root == Path("/") or desk.runner.ORG:
        raise ValueError("Web needs a dedicated absolute data directory.")
    if os.getenv("RAILWAY_PROJECT_ID") and os.getenv("RAILWAY_VOLUME_MOUNT_PATH") != str(root):
        raise ValueError("Mount a persistent Railway volume at WORKSPACE_DATA before starting.")
    desk.runner.DATA = root
    desk.LOCAL = root / ".desk"
    desk.LOCAL.mkdir(mode=0o700, parents=True, exist_ok=True)
    if desk.LOCAL.resolve() != desk.LOCAL or (desk.LOCAL / "drafts.sqlite3").is_symlink():
        raise ValueError("Use a private data volume without symlinks.")
    with closing(desk.connect()) as db:
        db.execute("CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, doc TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS library (slot INTEGER PRIMARY KEY, revision INTEGER, files TEXT)")
        dispatch.request(db, {"action": "list"}, set(keys) - {"owner"})
        access = dot.Access(db, json.dumps([origin, keys], sort_keys=True), library=web_library)
    sessions = {}

    def sign_in(result):
        token = secrets.token_urlsafe(32)
        while len(sessions) >= 12:
            sessions.pop(next(iter(sessions)))
        sessions[token] = time.monotonic() + 43200
        result.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict", max_age=43200)
        return result

    def ready():
        try:
            with closing(desk.connect()) as db:
                access.stored(db)
            return True
        except (dot.Replaced, sqlite3.Error, ValueError, OSError):
            return False

    def start_guest(token):
        with closing(desk.connect()) as db:
            return access.start(token, db)

    def companion(data, guest):
        with closing(desk.connect()) as db:
            return access.request(db, desk.LOCAL / "inventory", set(keys) - {"owner"}, data, guest)

    async def route(req):
        path = req.url.path
        if path == "/health" and req.method == "GET":
            ok = await run_in_threadpool(ready)
            return response({"ready": ok}, 200 if ok else 503)
        if req.headers.getlist("host") != [origin[8:]] or req.headers.getlist("x-forwarded-proto") != ["https"]:
            return response({}, 403)
        cookie = req.cookies.get(COOKIE)
        signed_in = sessions.get(cookie, 0) > time.monotonic()
        if google.client and req.method == "GET" and path == google_login.CALLBACK:
            if exchanges.locked():
                return response({}, 503)
            try:
                async with exchanges:
                    name, *flow = google.consume(req.cookies, req.query_params)
                    await run_in_threadpool(google.verify, *flow)
            except Exception:
                return Response('<meta charset="utf-8">Đăng nhập Google không thành công. <a href="/">Thử lại</a>',
                                status_code=403, media_type="text/html", headers=HEADERS)
            # A fresh same-site navigation sends the Strict owner cookie after Google's redirect.
            result = Response('<meta http-equiv="refresh" content="0;url=/"><a href="/">Workspace</a>',
                              media_type="text/html", headers=HEADERS)
            result.delete_cookie(name, secure=True, httponly=True, samesite="lax")
            return sign_in(result)
        if req.method == "GET" and path in ASSETS:
            asset, mime = ASSETS[path]
            if not signed_in and path not in PUBLIC:
                if path != "/":
                    return response({}, 401)
                asset = "login.html"
            if path in desk.office.ASSETS:
                return office_response(asset, mime)
            text = desk.read("web/" + asset)
            if asset == "index.html":
                text = text.replace('<html lang="vi">', '<html lang="vi" data-web>')
            if asset == "login.html" and google.client:
                text = text.replace('id="google" hidden', 'id="google"')
            return Response(text, media_type=mime, headers=HEADERS)
        if req.method != "POST":
            return response({}, 404)
        if req.headers.getlist("content-type") != ["application/json"]:
            return response({}, 415)
        enabled = set(keys) - {"owner"}
        if path == "/worker":
            auth = req.headers.get("authorization", "")
            target = next((k for k in enabled if auth.startswith("Bearer ") and valid(auth[7:], keys[k])), None)
            if not target or "origin" in req.headers or "cookie" in req.headers:
                return response({}, 401)
        else:
            if req.headers.getlist("origin") != [origin] or req.headers.getlist("x-desk") != ["1"]:
                return response({}, 403)
            if path in {"/dot/start", "/dot/api"} and signed_in:
                return response({}, 403)
            if path not in {"/api/login", "/dot/start", "/dot/api"} and not signed_in:
                return response({}, 401)
            if path == "/api/logout":
                sessions.pop(cookie, None)
                result = response({})
                result.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
                return result
            if path not in ACTIONS | {"/api/login", "/api/dot", "/dot/start", "/dot/api"} and not (
                    path in BLOG and desk.delivery.REPO and os.environ.get("GH_TOKEN")):
                return response({}, 404)
        try:
            limit = 6000000 if path == "/api/appearance" else 256 if path == "/api/login" else 512000
            if path.startswith("/dot/"):
                limit = 32000
            buf = bytearray()
            async with asyncio.timeout(12):
                async for part in req.stream():
                    if len(buf) + len(part) > limit:
                        return response({}, 413)
                    buf.extend(part)
            data = json.loads(buf)
            if not isinstance(data, dict):
                return response({}, 400)
            if path == "/dot/start":
                token, info = await run_in_threadpool(start_guest, req.cookies.get(GUEST))
                result = response(info)
                result.set_cookie(GUEST, token, secure=True, httponly=True, samesite="strict",
                                  max_age=dot.PAIR_LIFETIME + 300)
                return result
            if path in {"/dot/api", "/api/dot"}:
                guest = req.cookies.get(GUEST, "") if path == "/dot/api" else None
                return response(await run_in_threadpool(companion, data, guest))
            if path == "/api/login":
                if google.client and data == {"method": "google"}:
                    name, proof, url = google.begin()
                    result = response({"url": url})
                    previous = [k for k in req.cookies if re.fullmatch(google_login.COOKIE + r"[A-Za-z0-9_-]{43}", k)]
                    for stale in previous[:-5]:
                        result.delete_cookie(stale, secure=True, httponly=True, samesite="lax")
                    result.set_cookie(name, proof, secure=True, httponly=True, samesite="lax",
                                      max_age=google_login.LIFETIME)
                    return result
                if not valid(data.get("key"), keys["owner"]):
                    await asyncio.sleep(0.35)
                    return response({}, 401)
                return sign_in(response({}))
            result = await run_in_threadpool(run, path, data, target if path == "/worker" else enabled)
            return response(result)
        except dot.Replaced:
            return response({}, 503)
        except PermissionError:
            return response({}, 403)
        except desk.inventory.Unavailable:
            return response({"error": "Notes temporarily unavailable."}, 503)
        except desk.Conflict as exc:
            return response({"error": str(exc), "busy": isinstance(exc, desk.Busy)}, 409)
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return response({"error": "Kiểm tra nội dung, quyền và trạng thái hiện tại."}, 400)
        except (sqlite3.Error, TimeoutError):
            return response({"error": "Thử lại sau."}, 503)
        except Exception:
            return response({"error": "Thao tác chưa hoàn tất."}, 502)

    return Starlette(routes=[Route("/{path:path}", route, methods=["GET", "POST"])])


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create(), host="0.0.0.0", port=int(os.getenv("PORT", "8000")), proxy_headers=False,
                access_log=False, limit_concurrency=64)
