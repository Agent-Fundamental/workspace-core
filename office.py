"""Static, opaque-origin Office preview. Never handles document bytes."""
ASSETS = {
    "/office": ("office/index.html", "text/html"),
    "/office/app.js": ("office/app.js", "text/javascript"),
    "/office/office-engine.embed.js": ("office/office-engine.embed.js", "text/javascript"),
}
CSP = ("sandbox allow-scripts; default-src 'none'; script-src 'self'; "
       "style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; "
       "connect-src 'none'; worker-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'none'")
