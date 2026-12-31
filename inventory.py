"""Tenant-local inventory backed by one Markdown file per item."""

import fcntl
import json
import os
import re
import sqlite3
import stat
import sys
from contextlib import contextmanager, suppress
from datetime import date, datetime, timedelta, timezone
import delivery
from pathlib import Path
from uuid import uuid4


_INVALID = "Dữ liệu không hợp lệ."
_UNAVAILABLE = "Không thể truy cập kho ghi chú."
_CONFLICT = "Mục đã thay đổi."
_ID = re.compile(r"[0-9a-f]{32}")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_NEXT = {
    "approve": ("pending", "approved"),
    "reject": ("pending", "rejected"),
    "retire": ("approved", "retired"),
}


class Unavailable(ValueError):
    pass


def _require(condition):
    if not condition:
        raise ValueError(_INVALID)


@contextmanager
def _directory(root):
    path = Path(root).absolute()
    _require(path.name and ".." not in path.parts)
    # macOS supplies temporary paths through these system-owned aliases.
    if sys.platform == "darwin" and path.parts[1] in {"tmp", "var"}:
        path = Path("/private", *path.parts[1:])
    fd = os.open(path.anchor, _DIR)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, _DIR, dir_fd=fd)
            except FileNotFoundError:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=fd)
                child = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        _require(os.fstat(fd).st_uid == os.geteuid())
        fcntl.flock(fd, fcntl.LOCK_EX)
        if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
            os.fchmod(fd, 0o700)
        yield fd
    finally:
        os.close(fd)


def _id(value):
    _require(isinstance(value, str) and _ID.fullmatch(value))
    return value


def _fields(item):
    for key, limit in (("title", 100), ("source", 200), ("body", 2000)):
        value = item[key]
        _require(isinstance(value, str) and len(value) <= limit)
    _require(all(item[key].strip() for key in ("title", "body", "source")))
    _require(not delivery.PRIVATE.search("\n".join(item[key] for key in ("title", "body", "source"))))
    _require(date.fromisoformat(item["review"]) is not None)
    _require(item["kind"] in ("profile", "decision", "note", "handoff", "tool-guide", "skill", "memory"))
    _require(isinstance(item["project"], str))


def _read(fd, ident):
    name = _id(ident) + ".md"
    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(handle, "r", encoding="utf-8", newline="") as stream:
        info = os.fstat(handle)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        item = json.loads(stream.readline())
        _require(isinstance(item, dict) and stream.readline() == "\n")
        _require(set(item) == {"id", "title", "kind", "source", "project",
                               "updated", "status", "rev", "review"})
        item["body"] = stream.read(2001)
    _fields(item)
    _require(item["id"] == ident and type(item["rev"]) is int and item["rev"] > 0)
    _require(isinstance(item["updated"], str))
    _require(item["status"] in ("pending", "approved", "rejected", "retired"))
    return item


def _write(fd, item):
    item["updated"] = datetime.now(timezone.utc).isoformat()
    metadata = {key: value for key, value in item.items() if key != "body"}
    temp = "." + uuid4().hex + ".tmp"
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(json.dumps(metadata, ensure_ascii=False) + "\n\n" + item["body"])
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, item["id"] + ".md", src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temp, dir_fd=fd)


def _list(fd, db, query):
    _require(isinstance(query, str) and len(query) <= 160)
    items = [_read(fd, name[:-3]) for name in os.listdir(fd)
             if name.endswith(".md") and _ID.fullmatch(name[:-3])]
    db.execute("SAVEPOINT inventory_rebuild")
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.personal_inventory_fts "
                   "USING fts5(id UNINDEXED, title, body, kind, source, project, status)")
        db.execute("DELETE FROM temp.personal_inventory_fts")
        db.executemany("INSERT INTO temp.personal_inventory_fts VALUES "
                       "(:id, :title, :body, :kind, :source, :project, :status)", items)
        if query.strip():
            terms = re.findall(r"[^\W_]+", query, re.UNICODE)
            match = " AND ".join(f'"{term}"*' for term in terms)
            rows = db.execute("SELECT id FROM temp.personal_inventory_fts "
                              "WHERE personal_inventory_fts MATCH ?", (match,)) if terms else ()
            found = {row[0] for row in rows}
            items = [item for item in items if item["id"] in found]
    except BaseException:
        db.execute("ROLLBACK TO inventory_rebuild")
        raise
    finally:
        db.execute("RELEASE inventory_rebuild")
    return {"items": sorted(items, key=lambda item: item["updated"], reverse=True)}


@contextmanager
def _errors():
    try:
        yield
    except ValueError as exc:
        if str(exc) in (_INVALID, _CONFLICT, "Ý này đã có trong kho.", "Đã có mục cùng tên. Rà lại hoặc ngừng dùng bản cũ trước."):
            raise
        raise ValueError(_INVALID) from None
    except (TypeError, KeyError, RecursionError):
        raise ValueError(_INVALID) from None
    except FileNotFoundError:
        raise ValueError(_INVALID) from None
    except (OSError, sqlite3.Error):
        raise Unavailable(_UNAVAILABLE) from None


def request(root: Path, db: sqlite3.Connection, payload: dict, projects: set[str]):
    with _errors(), _directory(root) as fd:
        _require(isinstance(payload, dict))
        action = payload["action"]
        if action == "list":
            return _list(fd, db, payload.get("q", ""))
        if action == "propose":
            item = {key: payload[key] for key in ("title", "body", "kind", "source", "project")}
            item["review"] = payload.get("review") or (date.today() + timedelta(days=90)).isoformat()
            _fields(item)
            _require(not delivery.KEY_TEXT.search("\n".join(item[key] for key in ("title", "body", "source"))))
            _require(date.fromisoformat(item["review"]) > date.today())
            _require(item["project"] == "" or item["project"] in projects)
            item.update(id=uuid4().hex, status="pending", rev=1)
        else:
            _require(action in _NEXT and type(payload["rev"]) is int)
            item = _read(fd, payload["id"])
            if payload["rev"] != item["rev"]:
                raise ValueError(_CONFLICT)
            previous, following = _NEXT[action]
            _require(item["status"] == previous)
            item.update(status=following, rev=item["rev"] + 1)
        if action in ("propose", "approve"):
            for name in os.listdir(fd):
                if not _ID.fullmatch(name.removesuffix(".md")) or not name.endswith(".md") or name == item["id"] + ".md":
                    continue
                other = _read(fd, name[:-3])
                if other["project"] and item["project"] and other["project"] != item["project"]:
                    continue
                if other["status"] in ("pending", "approved") and other["body"].strip().casefold() == item["body"].strip().casefold():
                    raise ValueError("Ý này đã có trong kho.")
                if (action == "approve" and other["status"] == "approved"
                        and other["title"].strip().casefold() == item["title"].strip().casefold()):
                    raise ValueError("Đã có mục cùng tên. Rà lại hoặc ngừng dùng bản cũ trước.")
        _write(fd, item)
        return {"item": item}


def context(root: Path, ids: list[str], project: str) -> str:
    with _errors():
        _require(isinstance(project, str) and isinstance(ids, list) and len(ids) <= 3)
        _require(len({_id(ident) for ident in ids}) == len(ids))
        if not ids:
            return ""
        with _directory(root) as fd:
            items = [_read(fd, ident) for ident in ids]
        _require(all(item["status"] == "approved" and date.fromisoformat(item["review"]) > date.today()
                     and item["project"] in ("", project)
                     for item in items))
        _require(sum(len(item["body"]) for item in items) <= 4000)
        text = "\n\n".join(f'{item["title"]}\n{item["body"]}' for item in items)
        _require(not delivery.KEY_TEXT.search(text))
        return text
