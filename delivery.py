"""Export one reviewed article to the owner's existing blog editorial workflow."""
import hashlib
import json
import re
import os
import subprocess
from datetime import datetime, timezone
from urllib.parse import urlencode


REPO = os.environ.get("WORKSPACE_BLOG_REPO", "")
if REPO and not re.fullmatch(r"[a-zA-Z0-9][\w-]*/[a-zA-Z0-9][\w.-]*", REPO):
    raise ValueError("Invalid blog repository.")
API = "repos/" + REPO
URL = "https://github.com/" + REPO + "/pull/"
FIELDS = {"id", "rev", "slug", "title", "summary", "body", "kind", "pr", "updated"}
KEY_TEXT = re.compile(r"(?<![\w-])[\w-]{43}(?![\w-])", re.ASCII)
PRIVATE = re.compile(
    r"-----BEGIN[\w ]*PRIVATE KEY(?: BLOCK)?-----|(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[\w-]{16,}"
    r"|https?://[^\s/]+:[^\s/@]+@|\bBearer\s+[\w.+/-]{12,}"
    r"|(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret|authorization|cookie)"
    r"[\"']?\s*[:=]\s*[\"']?[^\s\"'$<>{}]{6,}"
    r"|https?://(?:chatgpt\.com/c/|chat\.openai\.com/|claude\.ai/chat/)"
    r"|(?:/Users/|/home/|[A-Z]:\\Users\\|~/\.(?:claude|codex)/)"
    r"|(?:rollout-[\w.-]+\.jsonl|transcript\.jsonl|history\.db)"
    r"|\"role\"\s*:\s*\"(?:user|assistant|system)\"",
    re.I,
)


def validate(draft, *, exporting=True):
    if not isinstance(draft, dict) or set(draft) - FIELDS or FIELDS - {"pr"} - set(draft):
        raise ValueError("Unsupported article fields.")
    if not isinstance(draft["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", draft["id"]):
        raise ValueError("Invalid article ID.")
    if type(draft["rev"]) is not int or not 0 <= draft["rev"] <= 1_000_000:
        raise ValueError("Invalid article revision.")
    if not isinstance(draft["slug"], str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", draft["slug"]) or len(draft["slug"]) > 80:
        raise ValueError("Use a lowercase article slug with hyphens.")
    for key, limit in (("title", 200), ("summary", 2000), ("body", 100000)):
        value = draft[key]
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError("Invalid article text.")
        value.encode("utf-8")
        if re.search(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffe\uffff]", value):
            raise ValueError("Unsupported control character in article metadata.")
    if not draft["title"].strip() or not draft["body"].strip() or "\n" in draft["title"] or "\r" in draft["title"]:
        raise ValueError("An article needs a title and body.")
    if draft["kind"] not in ("Note", "Essay"):
        raise ValueError("Choose Note or Essay.")
    if not isinstance(draft.get("pr", ""), str) or (draft.get("pr") and not re.fullmatch(re.escape(URL) + r"[1-9][0-9]*", draft["pr"])):
        raise ValueError("Invalid review URL.")
    try:
        date = datetime.fromisoformat(draft["updated"].replace("Z", "+00:00"))
        if date.tzinfo is None:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid article date.") from None
    text = "\n".join(draft[key] for key in ("title", "summary", "body"))
    if exporting and (PRIVATE.search(draft["slug"]) or PRIVATE.search(text) or KEY_TEXT.search(text)):
        raise ValueError("Remove private conversation references, local paths or credentials before exporting.")
    return date.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def manuscript(draft, *, public=False):
    """Return Decap Markdown. Hidden by default, public only on explicit export."""
    date = validate(draft)
    if type(public) is not bool:
        raise ValueError("Invalid publication choice.")
    values = {"title": draft["title"], "date": date, "kind": draft["kind"],
              "summary": draft["summary"], "draft": not public, "pinned": False}
    header = "\n".join(key + ": " + json.dumps(value, ensure_ascii=False) for key, value in values.items())
    return "---\n" + header + "\n---\n\n" + draft["body"] + ("" if draft["body"].endswith("\n") else "\n")


def _api(method, endpoint, data=None, *, missing=False):
    command = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint, "-H", "Accept: application/vnd.github+json"]
    payload = None
    if data is not None:
        command += ["--input", "-"]
        payload = json.dumps(data, ensure_ascii=False)
    try:
        result = subprocess.run(command, input=payload, text=True, capture_output=True, timeout=45, check=False)
        response = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise RuntimeError("GitHub could not complete this request. Check CLI login and retry.") from None
    if result.returncode:
        if missing and isinstance(response, dict) and str(response.get("status")) == "404":
            return None
        raise RuntimeError("GitHub rejected this request. Check permissions and retry.")
    return response


def _review(branch, expected_head=None):
    params = urlencode({"head": REPO.split("/")[0] + ":" + branch, "base": "main", "state": "all", "per_page": 100})
    reviews = _api("GET", API + "/pulls?" + params)
    for review in reviews:
        if review.get("head", {}).get("ref") != branch or review.get("head", {}).get("repo", {}).get("full_name") != REPO:
            continue
        if review.get("state") != "open":
            raise ValueError("This article revision already has a closed review. Save a new revision.")
        if review.get("draft") is not True:
            raise ValueError("PR này đã chuyển sang chờ review. Kiểm tra trên GitHub.")
        if expected_head and review["head"].get("sha") != expected_head:
            raise ValueError("The PR changed during review. Check GitHub before retrying.")
        url = review.get("html_url", "")
        if not re.fullmatch(re.escape(URL) + r"[1-9][0-9]*", url):
            raise RuntimeError("GitHub returned an unexpected review URL.")
        return url
    return None


def publish(draft):
    """Create a draft PR for one approved article, never merge or update main."""
    if not REPO:
        raise ValueError("Configure WORKSPACE_BLOG_REPO to enable editorial reviews.")
    content = manuscript(draft, public=True)
    if draft["rev"] < 1:
        raise ValueError("Save this article before creating its review.")
    repo = _api("GET", API)
    if repo.get("full_name") != REPO or repo.get("private") is not True or repo.get("default_branch") != "main":
        raise ValueError("Blog must remain the owner's private repository with main as default.")
    branch = "pk/" + draft["id"] + "-r" + str(draft["rev"])
    path = "content/posts/" + draft["slug"] + ".md"
    message = "Add reviewed article " + draft["id"] + " revision " + str(draft["rev"])
    encoded = content.encode("utf-8")
    expected = hashlib.sha1(b"blob " + str(len(encoded)).encode() + b"\0" + encoded).hexdigest()
    base = _api("GET", API + "/git/ref/heads/main")["object"]["sha"]
    if _api("GET", API + "/contents/" + path + "?ref=" + base, missing=True) is not None:
        raise ValueError("A published article already uses this slug. Choose another slug.")
    ref = _api("GET", API + "/git/ref/heads/" + branch, missing=True)
    if ref is None:
        if _review(branch):
            raise ValueError("The review branch is missing. Check the existing PR before retrying.")
        if draft.get("pr"):
            raise ValueError("The saved review is no longer available. Check GitHub before retrying.")
        tree = _api("GET", API + "/git/commits/" + base)["tree"]["sha"]
        blob = _api("POST", API + "/git/blobs", {"content": content, "encoding": "utf-8"})["sha"]
        if blob != expected:
            raise RuntimeError("GitHub returned an unexpected article blob.")
        tree = _api("POST", API + "/git/trees", {"base_tree": tree, "tree": [{"path": path, "mode": "100644", "type": "blob", "sha": blob}]})["sha"]
        commit = _api("POST", API + "/git/commits", {"message": message, "tree": tree, "parents": [base]})["sha"]
        try:
            _api("POST", API + "/git/refs", {"ref": "refs/heads/" + branch, "sha": commit})
        except RuntimeError:
            if _api("GET", API + "/git/ref/heads/" + branch, missing=True) is None:
                raise
        ref = _api("GET", API + "/git/ref/heads/" + branch)
    commit = _api("GET", API + "/git/commits/" + ref["object"]["sha"])
    parents = commit.get("parents", [])
    if commit.get("message") != message or len(parents) != 1:
        raise ValueError("The article branch changed. Save a new revision before retrying.")
    comparison = _api("GET", API + "/compare/main..." + ref["object"]["sha"])
    if comparison.get("merge_base_commit", {}).get("sha") != parents[0]["sha"]:
        raise ValueError("The article branch is no longer based on main. Save a new revision.")
    files = comparison.get("files", [])
    if comparison.get("total_commits") != 1 or len(files) != 1 or files[0].get("filename") != path or files[0].get("status") != "added" or files[0].get("sha") != expected:
        raise ValueError("The article branch contains unexpected changes. Save a new revision.")
    tree = _api("GET", API + "/git/trees/" + commit["tree"]["sha"] + "?recursive=1")
    entry = next((item for item in tree["tree"] if item["path"] == path), {})
    if not entry and tree.get("truncated"):
        entry = commit["tree"]
        for name in path.split("/"):
            if not entry.get("sha"):
                break
            subtree = _api("GET", API + "/git/trees/" + entry["sha"])
            entry = next((item for item in subtree["tree"] if item["path"] == name), {})
    if entry.get("mode") != "100644" or entry.get("sha") != expected or entry.get("type") != "blob":
        raise ValueError("The article must be a regular Markdown file.")
    existing = _review(branch, ref["object"]["sha"])
    if existing:
        return existing
    if draft.get("pr"):
        raise ValueError("The saved review does not match this article revision.")
    body = ("This draft PR contains one article explicitly approved for export from the private writing workspace.\n\n"
            "Only the article is included. No portrait, source history or personal knowledge is attached.\n\n"
            "A public deployment preview may be generated from this branch. The article has draft: false and becomes eligible for the public site and RSS after a person merges to main and the deployment succeeds.\n\n"
            "Review the complete article and its publication date before merging. This workflow never merges automatically.")
    try:
        _api("POST", API + "/pulls", {"title": "Article: " + draft["title"], "head": branch, "base": "main", "body": body, "draft": True})
    except RuntimeError:
        existing = _review(branch, ref["object"]["sha"])
        if existing:
            return existing
        raise
    result = _review(branch, ref["object"]["sha"])
    if not result:
        raise RuntimeError("GitHub has not returned the article review. Retry safely.")
    return result
