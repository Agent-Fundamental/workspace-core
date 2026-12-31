"""Native editor for the owner's fixed Decap content collections."""
import base64
import difflib
import hashlib
import json
import re
import secrets
import threading
import time
from datetime import date, datetime, timezone
from urllib.parse import quote

import delivery

try:
    import yaml
except ImportError:
    yaml = None

PATH = re.compile(r"content/(?:posts|albums)/[a-z0-9]+(?:-[a-z0-9]+)*\.md\Z")
MEDIA = re.compile(r"public/media/[A-Za-z0-9_./ -]+\.(?:png|jpe?g|gif|webp|avif)\Z", re.I)
PENDING = {}
LOCK = threading.Lock()
SECRET_MARKER = re.compile(r"\[(?:private|secret|confidential|internal)\]|<!--\s*(?:private|secret|confidential|internal)|\b(?:BEGIN SECRET|DO NOT PUBLISH)\b", re.I)


def _fields(path):
    if path.endswith(".json"):
        return {"name", "description", "photos"}
    return {"title", "date", "draft", "body"} | ({"kind", "summary", "pinned", "updates"} if "/posts/" in path else {"location", "cover", "photos"})


def _shape(path, data):
    if not isinstance(data, dict) or set(data) - _fields(path):
        raise ValueError("Tệp có trường ngoài cấu hình Decap. Không thể sửa an toàn bằng biểu mẫu này.")
    for key, allowed in (("photos", {"image", "caption"}), ("updates", {"date", "body"})):
        if key not in data:
            continue
        if data[key] is None:
            data[key] = []
        items = data[key]
        if not isinstance(items, list) or any(not isinstance(item, dict) or set(item) - allowed for item in items):
            raise ValueError("Tệp có trường lồng nhau ngoài cấu hình Decap. Không thể sửa an toàn bằng biểu mẫu này.")
    return data


def _path(path):
    if not isinstance(path, str) or len(path) > 150 or not (PATH.fullmatch(path) or path == "content/profile.json"):
        raise ValueError("Đường dẫn blog không hợp lệ.")
    return path


def _repo():
    if not delivery.REPO:
        raise ValueError("Configure WORKSPACE_BLOG_REPO to enable editorial reviews.")
    repo = delivery._api("GET", delivery.API)
    if repo.get("full_name") != delivery.REPO or repo.get("private") is not True or repo.get("default_branch") != "main":
        raise ValueError("Blog phải là kho riêng của chủ sở hữu, nhánh chính main.")
    return delivery._api("GET", delivery.API + "/git/ref/heads/main")["object"]["sha"]


def _tree(base):
    result = delivery._api("GET", delivery.API + "/git/trees/" + base + "?recursive=1")
    if result.get("truncated"):
        raise ValueError("Danh sách blog quá lớn. Không thể xác minh đầy đủ.")
    return {x["path"]: x for x in result["tree"] if x.get("type") == "blob" and x.get("mode") == "100644"}


def _read(path, base, tree):
    entry = tree.get(path)
    if not entry:
        return "", None
    if entry.get("size", 0) > 200000:
        raise ValueError("Tệp vượt giới hạn 200 KB.")
    result = delivery._api("GET", delivery.API + "/contents/" + quote(path) + "?ref=" + base)
    if result.get("type") != "file" or result.get("sha") != entry["sha"] or result.get("encoding") != "base64":
        raise ValueError("Tệp blog đã thay đổi hoặc không hợp lệ.")
    raw = base64.b64decode(result["content"], validate=False)
    if len(raw) > 200000:
        raise ValueError("Tệp vượt giới hạn 200 KB.")
    return raw.decode("utf-8"), entry["sha"]


def _decode(path, text):
    if not text:
        return {"name": "", "description": "", "photos": []} if path.endswith(".json") else {"title": "", "date": datetime.now(timezone.utc).isoformat(), "draft": True, "body": "", **({"kind": "Note", "summary": "", "pinned": False, "updates": []} if "/posts/" in path else {"location": "", "cover": "", "photos": []})}
    if path.endswith(".json"):
        return _shape(path, json.loads(text))
    if yaml is None:
        raise ValueError("Cần Python có PyYAML để đọc front matter Decap.")
    match = re.fullmatch(r"---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)", text)
    if not match:
        raise ValueError("Front matter Decap không hợp lệ.")
    class FrontMatter(yaml.SafeLoader):
        yaml_implicit_resolvers = {
            k: [rule for rule in rules if rule[0] != "tag:yaml.org,2002:bool"]
            for k, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
        }
    FrontMatter.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(true|false)$", re.I), list("tTfF"))
    data = yaml.load(match[1], Loader=FrontMatter)
    if not isinstance(data, dict):
        raise ValueError("Front matter phải là một đối tượng.")
    if "body" in data:
        raise ValueError("Front matter có trường body riêng. Sửa tệp gốc để giữ nguyên dữ liệu.")
    _shape(path, data)
    for key, value in data.items():
        if isinstance(value, (datetime, date)):
            data[key] = value.isoformat()
    for update in data.get("updates", []) or []:
        if isinstance(update, dict) and isinstance(update.get("date"), (datetime, date)):
            update["date"] = update["date"].isoformat()
    return {**data, "body": match[2]}


def _validate(path, data, media):
    profile = path.endswith(".json")
    post = "/posts/" in path
    _shape(path, data)
    def text(value, limit=100000):
        if not isinstance(value, str) or len(value) > limit or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffe\uffff]", value):
            raise ValueError("Nội dung không hợp lệ hoặc quá dài.")
        return value
    def timestamp(value):
        value = text(value, 80)
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[Tt ]\d\d:\d\d(?::\d\d(?:\.\d{1,9})?)?(?:[Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)?)?", value):
                raise ValueError()
            datetime.fromisoformat(value.upper().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("Ngày không hợp lệ.") from None
    def image(value):
        if not isinstance(value, str) or "public" + value not in media:
            raise ValueError("Chọn ảnh có sẵn trong public/media của blog.")
    for key in ("name", "description") if profile else ("title", "body"):
        text(data.get(key))
    if not data.get("name" if profile else "title", "").strip():
        raise ValueError("Cần tên hoặc tiêu đề.")
    if not profile:
        timestamp(data.get("date"))
        if type(data.get("draft")) is not bool:
            raise ValueError("Cần chọn trạng thái ẩn bài.")
    if post:
        if data.get("kind") not in ("Note", "Essay") or type(data.get("pinned")) is not bool:
            raise ValueError("Loại bài hoặc trạng thái ghim không hợp lệ.")
        text(data.get("summary", ""), 2000)
        updates = data.get("updates", [])
        if not isinstance(updates, list) or len(updates) > 100:
            raise ValueError("Tối đa 100 cập nhật.")
        for update in updates:
            if not isinstance(update, dict) or set(update) != {"date", "body"}:
                raise ValueError("Cập nhật cần ngày và nội dung.")
            timestamp(update["date"])
            text(update["body"])
    else:
        photos = data.get("photos", [])
        if not isinstance(photos, list) or len(photos) > (5 if profile else 200):
            raise ValueError("Số lượng ảnh vượt giới hạn.")
        for photo in photos:
            if not isinstance(photo, dict) or set(photo) - {"image", "caption"}:
                raise ValueError("Ảnh không hợp lệ.")
            image(photo.get("image"))
            text(photo.get("caption", ""), 2000)
        if not profile:
            image(data.get("cover"))
            text(data.get("location", ""), 2000)
    encoded = json.dumps(data, ensure_ascii=False)
    scan = "\n".join([value for value in data.values() if isinstance(value, str)] + [str(value) for key in ("updates", "photos") for item in data.get(key, []) for value in item.values()])
    if delivery.PRIVATE.search(scan) or delivery.KEY_TEXT.search(scan) or SECRET_MARKER.search(scan):
        raise ValueError("Hãy bỏ bí mật, đường dẫn máy cá nhân và tham chiếu hội thoại trước khi gửi.")
    if len(encoded.encode()) > 180000:
        raise ValueError("Nội dung vượt giới hạn.")
    if profile:
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return "---\n" + "\n".join(key + ": " + json.dumps(value, ensure_ascii=False) for key, value in data.items() if key != "body") + "\n---\n" + data["body"]


def _submit(item):
    if _repo() != item["base"]:
        raise ValueError("Blog đã thay đổi. Tải lại và xem lại chênh lệch.")
    content, path, base, branch = (item[k] for k in ("content", "path", "base", "branch"))
    ref = delivery._api("GET", delivery.API + "/git/ref/heads/" + branch, missing=True)
    expected = hashlib.sha1(b"blob " + str(len(content.encode())).encode() + b"\0" + content.encode()).hexdigest()
    if ref is None:
        if delivery._review(branch):
            raise ValueError("Không còn nhánh của PR. Kiểm tra trên GitHub trước khi thử lại.")
        commit = delivery._api("GET", delivery.API + "/git/commits/" + base)
        blob = delivery._api("POST", delivery.API + "/git/blobs", {"content": content, "encoding": "utf-8"})["sha"]
        if blob != expected:
            raise RuntimeError("GitHub trả về nội dung không khớp.")
        tree = delivery._api("POST", delivery.API + "/git/trees", {"base_tree": commit["tree"]["sha"], "tree": [{"path": path, "mode": "100644", "type": "blob", "sha": blob}]})["sha"]
        head = delivery._api("POST", delivery.API + "/git/commits", {"message": "Review blog " + path, "tree": tree, "parents": [base]})["sha"]
        try:
            delivery._api("POST", delivery.API + "/git/refs", {"ref": "refs/heads/" + branch, "sha": head})
            ref = {"object": {"sha": head}}
        except RuntimeError:
            ref = delivery._api("GET", delivery.API + "/git/ref/heads/" + branch, missing=True)
            if ref is None:
                raise
    head = ref["object"]["sha"]
    comparison = delivery._api("GET", delivery.API + "/compare/" + base + "..." + head)
    files = comparison.get("files", [])
    tree = _tree(head)
    if comparison.get("total_commits") != 1 or comparison.get("merge_base_commit", {}).get("sha") != base or len(files) != 1 or files[0].get("filename") != path or files[0].get("status") != ("modified" if item["sha"] else "added") or files[0].get("sha") != expected or tree.get(path, {}).get("sha") != expected:
        raise ValueError("Nhánh PR có thay đổi ngoài tệp đã duyệt.")
    item["head"] = head
    existing = delivery._review(branch, head)
    if existing:
        return existing
    try:
        delivery._api("POST", delivery.API + "/pulls", {"title": "Blog: " + item["title"][:150], "head": branch, "base": "main", "draft": True, "body": "One explicitly reviewed Decap content file. Cloudflare may create a public preview, including profile and album changes. Review before merging. No automatic merge."})
    except RuntimeError:
        existing = delivery._review(branch, head)
        if existing:
            return existing
        raise
    result = delivery._review(branch, head)
    if not result:
        raise RuntimeError("Chưa lấy được PR. Có thể thử lại bằng cùng xác nhận.")
    return result


def request(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
        raise ValueError("Yêu cầu blog không hợp lệ.")
    action = payload["action"]
    with LOCK:
        now = time.monotonic()
        for token in list(PENDING):
            if PENDING[token]["expires"] < now:
                del PENDING[token]
        if action == "confirm":
            if payload.get("confirm") is not True or not isinstance(payload.get("token"), str) or payload["token"] not in PENDING:
                raise ValueError("Xác nhận hết hạn. Xem lại chênh lệch trước khi gửi.")
            item = PENDING[payload["token"]]
            if "pr" not in item:
                item["pr"] = _submit(item)
                del PENDING[payload["token"]]
                PENDING[payload["token"]] = {k: item[k] for k in ("pr", "branch", "head", "expires")}
                completed = [key for key, value in PENDING.items() if "pr" in value]
                if len(completed) > 30:
                    del PENDING[completed[0]]
            elif delivery._review(item["branch"], item["head"]) != item["pr"]:
                raise ValueError("PR bản nháp đã thay đổi. Kiểm tra trên GitHub.")
            return {"pr": item["pr"]}
        if action not in ("list", "read", "prepare"):
            raise ValueError("Thao tác blog không được hỗ trợ.")
        base = _repo()
        tree = _tree(base)
        media = sorted(p for p in tree if MEDIA.fullmatch(p) and ".." not in p.split("/"))
        if action == "list":
            return {"base": base, "entries": [{"path": p, "sha": tree[p]["sha"]} for p in sorted(tree) if PATH.fullmatch(p) or p == "content/profile.json"], "media": [p[len("public"):] for p in media]}
        path = _path(payload.get("path"))
        if path in {x["path"] for x in delivery._api("GET", delivery.API + "/git/trees/" + base + "?recursive=1")["tree"]} and path not in tree:
            raise ValueError("Tệp phải là tệp thường với quyền 100644.")
        old, sha = _read(path, base, tree)
        if action == "read":
            data = _decode(path, old)
            return {"path": path, "base": base, "sha": sha, "data": data}
        if payload.get("base") != base or payload.get("sha") != sha:
            raise ValueError("Phiên bản blog đã thay đổi. Tải lại trước khi gửi.")
        if old:
            _decode(path, old)
        content = _validate(path, payload.get("data"), media)
        if content == old:
            raise ValueError("Chưa có thay đổi để gửi.")
        if sum("pr" not in item for item in PENDING.values()) >= 30:
            raise ValueError("Có quá nhiều bản chờ duyệt. Thử lại sau 15 phút.")
        token = secrets.token_urlsafe(32)
        identity = hashlib.sha256(json.dumps([path, base, content], ensure_ascii=False).encode()).hexdigest()
        PENDING[token] = {"path": path, "sha": sha, "base": base, "content": content, "title": payload["data"].get("title", payload["data"].get("name", "Profile")), "branch": "pk/blog-" + identity, "expires": now + 900}
        return {"token": token, "diff": "".join(difflib.unified_diff(old.splitlines(True), content.splitlines(True), fromfile=path + " (main)", tofile=path + " (PR)")), "preview": content, "warning": "Cloudflare có thể tạo bản xem trước công khai, kể cả khi PR là bản nháp. Chỉ gửi nội dung đã được phép công khai. Không tự động gộp PR."}


if __name__ == "__main__":
    assert _decode("content/profile.json", '{"photos":null}')["photos"] == []
    sample = _decode("content/posts/check.md", "")
    sample.update(title="Synthetic check", body="Safe text", updates=[{"date": "2026-01-01T00:00:00Z", "body": "Update"}])
    rendered = _validate("content/posts/check.md", sample, [])
    decoded = _decode("content/posts/check.md", rendered)
    assert decoded.pop("body") == sample["body"]
    assert decoded == {key: value for key, value in sample.items() if key != "body"}
    assert 'draft: true' in rendered
    for body in ("    opening indented code\n\n", "\n\tcode\r\n\n ", "no trailing newline", ""):
        assert _decode("content/posts/check.md", _validate("content/posts/check.md", {**sample, "body": body}, []))["body"] == body
    for path, data in (("content/profile.json", {"photos": [{"image": "/media/photo.jpg", "credit": "Unknown field"}]}), ("content/posts/check.md", {"updates": [{"date": "2026-01-01", "body": "Update", "credit": "Unknown field"}]})):
        try:
            _decode(path, json.dumps(data) if path.endswith(".json") else "---\n" + json.dumps(data) + "\n---\nBody")
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown nested field accepted")
    for unsafe in ("[private] text", "api_key=" + "x" * 16, "/Users/example/private"):
        try:
            _validate("content/posts/check.md", {**sample, "body": unsafe}, [])
        except ValueError:
            pass
        else:
            raise AssertionError("Unsafe content accepted")
    print("CMS synthetic validation checks passed.")
