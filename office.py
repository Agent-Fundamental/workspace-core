"""Static, opaque-origin Office preview. Never handles document bytes."""
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent / "web" / "office"
ASSETS = {
    "/office": ("office/preview.html" if (DIRECTORY / "preview.html").is_file() else "office/unavailable.html", "text/html"),
    "/office/LICENSE": ("office/LICENSE", "text/plain"),
    "/office/THIRD_PARTY_LICENSES.txt": ("office/THIRD_PARTY_LICENSES.txt", "text/plain"),
}
CSP = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
       "style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; "
       "connect-src 'none'; worker-src 'none'; frame-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'none'")
# The generated page adds its hash policy; this header blocks all external scripts.
