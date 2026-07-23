"""Serve the built React client from FastAPI, so the terminal is one process on one origin.

The frontend (`zentinel-ai/`) is a TanStack Start app. In development it runs its own Vite
server and proxies `/api`, `/ws` and `/vendor` here (see `zentinel-ai/vite.config.ts`). That
proxy is a dev-server feature and disappears at build time, so a self-hosted deployment
needs something to put the two halves back on one origin.

Doing that here rather than with a reverse proxy is not just convenience. The session cookie
`server/auth.py` sets is host-scoped, and `/ws/quotes` is a WebSocket upgrade: a split
origin means CORS with credentials, `SameSite=None`, and a second server that knows how to
upgrade. Same origin means none of that exists to get wrong.

Run `npm run build:static` in `zentinel-ai/` to produce the directory this reads. Until then
the API still serves normally and `/` says how to build it -- a missing frontend must not
stop the backend from starting.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from server import config

# Prefixes owned by the API. Without this the catch-all below would answer an unknown
# `/api/typo` with the HTML shell and a 200, so a misspelled endpoint would look to the
# frontend like a page rather than the 404 it is.
RESERVED = ("api", "ws", "vendor", "docs", "redoc", "openapi.json")

# Hashed filenames, so the content at a given URL never changes.
IMMUTABLE = "public, max-age=31536000, immutable"


def client_dir(base_dir: Path) -> Path:
    return base_dir / config.SPA_CLIENT_DIR


def shell_path(base_dir: Path) -> Path:
    return client_dir(base_dir) / config.SPA_SHELL_NAME


def available(base_dir: Path) -> bool:
    return shell_path(base_dir).is_file()


def _is_reserved(path: str) -> bool:
    head = path.split("/", 1)[0]
    return head in RESERVED


def _resolve(root: Path, path: str) -> Path | None:
    """The file `path` names inside `root`, or None if it escapes or is not a file."""
    if not path:
        return None
    try:
        candidate = (root / path).resolve()
    except (OSError, ValueError):
        return None
    root = root.resolve()
    if candidate != root and root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def mount(app: FastAPI, base_dir: Path) -> bool:
    """Serve the built client, if one has been built. Returns whether it was mounted.

    Call after every router is registered: the catch-all matches anything left over, and
    Starlette resolves routes in registration order.
    """
    root = client_dir(base_dir)
    if not available(base_dir):
        return False

    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    shell = shell_path(base_dir)

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if _is_reserved(path):
            raise HTTPException(status_code=404, detail="Not Found")

        file = _resolve(root, path)
        if file is not None and file != shell:
            return FileResponse(file, headers={"Cache-Control": IMMUTABLE})

        # Every other path is a client route. The shell carries the asset hashes, so it
        # must never be cached -- a stale one points at bundles the next build deleted.
        return FileResponse(shell, media_type="text/html",
                            headers={"Cache-Control": "no-cache"})

    return True
