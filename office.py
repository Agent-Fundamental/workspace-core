"""Static, opaque-origin Office preview. Never handles document bytes."""
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent / "web" / "office"
HASHES = (DIRECTORY / "script-hashes.txt").read_text() if (DIRECTORY / "script-hashes.txt").is_file() else "'none'"
ASSETS = {
    "/office": ("office/preview.html" if (DIRECTORY / "preview.html").is_file() else "office/unavailable.html", "text/html"),
    "/office/LICENSE": ("office/LICENSE", "text/plain"),
    "/office/THIRD_PARTY_LICENSES.txt": ("office/THIRD_PARTY_LICENSES.txt", "text/plain"),
}
CSP = ("sandbox allow-scripts; default-src 'none'; script-src " + HASHES + "; "
       "style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; "
       "connect-src 'none'; worker-src 'none'; frame-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'none'")
# Intersect hash approval with inline-only execution, blocking even SRI-tagged external scripts.
CSP += ", script-src 'unsafe-inline'"
