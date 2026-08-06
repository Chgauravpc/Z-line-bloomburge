# O4/B6. Two-stage build: the frontend stage produces zentinel-ai/dist/client, which the
# runtime stage's uvicorn process serves itself (server/spa.py) -- one process, one origin,
# same reasoning spa.py's own docstring gives for why this repo doesn't split frontend/backend
# across two servers. See docs/RUNBOOK.md §9 for the supported deploy shape this image follows.
#
# Both base images pinned by digest (not just tag), verified against Docker Hub's registry API
# at the time this was written -- a tag can move to a different image; a digest cannot.
# Re-pin deliberately (not automatically) when a base image needs an update; Dependabot is
# configured for pip/npm/actions but not container base images (see .github/dependabot.yml)
# so this is a manual, occasional task, not something that silently drifts.

# ---- Stage 1: build the React client ---------------------------------------------------
FROM node:22-slim@sha256:f32b81066cde10a75dbac96646099533316d94bac4150c55da1636e1f0ffdc46 AS frontend
WORKDIR /build/zentinel-ai

# Vite's build gets OOM-killed on a small build instance without this cap.
ENV NODE_OPTIONS="--max-old-space-size=384"

# package-lock.json only (not bun.lock -- CI and run-dev.sh both require npm; a stray
# `bun install` here would resolve a different dependency tree, see docs/RUNBOOK.md and
# DEPLOYABILITY.md's B6 note). Copied alone first so this layer only invalidates when a
# dependency actually changes, not on every source edit.
# .npmrc carries `legacy-peer-deps=true`; without it `npm ci` here resolves a different
# dependency tree than CI and run-dev.sh do. It holds no credentials (checked).
COPY zentinel-ai/package.json zentinel-ai/package-lock.json zentinel-ai/.npmrc ./
RUN npm ci --no-audit --no-fund

COPY zentinel-ai/ ./
RUN npm run build

# ---- Stage 2: the runtime image ---------------------------------------------------------
FROM python:3.13-slim@sha256:6771159cd4fa5d9bba1258caf0b82e6b73458c694d178ad97c5e925c2d0e1a91 AS runtime
WORKDIR /app

# curl only, for the HEALTHCHECK below -- nothing server/ imports needs a compiler or any
# other system package here. Layer cache cleared in the same RUN so the apt lists don't ship
# in the image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# static/vendor/ is mounted UNGUARDED by server/main.py (unlike the SPA mount, which checks
# and degrades) -- a missing directory raises at import and the app never starts, so it must
# ship in the image. docs/ must ship too, or the copilot's doc-retrieval corpus is empty.
COPY server/ ./server/
COPY static/ ./static/
COPY docs/ ./docs/
COPY --from=frontend /build/zentinel-ai/dist/client ./zentinel-ai/dist/client

# Run as a non-root user -- found missing on review, not in the first pass. `--system` so it
# has no login shell and no password; chown AFTER every COPY above so the app's own files are
# actually owned by the user that will read (and, for the five SQLite files under the default
# ZLCG_DATA_DIR="", write) them, rather than being unreadable/unwritable root-owned files a
# non-root process can't touch.
RUN groupadd --system zlcg && useradd --system --gid zlcg --home-dir /app --no-create-home zlcg \
    && chown -R zlcg:zlcg /app
USER zlcg

# REL1: baked in as a build arg, not read from the environment at runtime -- a caller cannot
# accidentally override what build produced this image, and /api/healthz (O3) surfaces it so
# "what is running?" is one HTTP request instead of a guess.
ARG GIT_SHA=unknown
# PORT is what Render/Heroku-style hosts inject; 8000 stays the default everywhere else.
ENV PORT=8000 \
    ZLCG_GIT_SHA=${GIT_SHA} \
    ZLCG_ENV=production \
    PYTHONUNBUFFERED=1 \
    ZLCG_FORWARDED_ALLOW_IPS=127.0.0.1

EXPOSE 8000

# Liveness only (O3's own reasoning: gating this on an upstream would convert a data outage
# into a restart loop) -- start-period gives the cold sweep (~216s, see config.py's own
# comment on QUOTES_TIMEOUT_SEC) room without failing the check while it's still warming up.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -sf "http://127.0.0.1:${PORT}/api/healthz" || exit 1

# GRACEFUL SHUTDOWN TIMING -- measured, not guessed, and worth reading before setting a
# `docker stop -t` / Kubernetes `terminationGracePeriodSeconds` for this image. Found by
# actually sending SIGTERM to a running container (`docker stop`), not by inspection:
# server/main.py's lifespan shutdown cancels every background loop and drains WebSockets
# quickly (confirmed: uvicorn's own "Application shutdown complete" log line appears within
# ~1-2s of "Shutting down"), but a sweep loop that was mid-flight when SIGTERM arrived can
# keep retrying/backing off in the background (FETCH_MAX_RETRIES x RATE_LIMIT_COOLDOWN_SEC's
# multiplier, server/config.py) for up to several minutes before the PROCESS itself actually
# exits -- measured at ~180s (3 minutes) in one real run against a network-degraded
# environment. The default executor is daemon-threaded (see main.py's
# _DaemonThreadPoolExecutor) specifically so this bounds at that retry/backoff ceiling rather
# than hanging indefinitely, but it is NOT instant. A stop timeout shorter than this (Docker's
# own default is 10s) means every real restart/rolling deploy SIGKILLs the process instead of
# letting it exit cleanly -- not a correctness problem (nothing here is a multi-step
# transaction a kill would corrupt; server/db.py's get_db() commits/rolls back per call), but
# a lost opportunity for a clean exit. Set your orchestrator's grace period to several minutes
# (docker-compose.yml sets `stop_grace_period: 240s` as a starting point) rather than a
# default sized for a typical stateless web service.

# --workers 1 is not a placeholder (O1: the quote cache and modeling stores are still
# process-local).
#
# ZLCG_FORWARDED_ALLOW_IPS (default 127.0.0.1, matching the bare-uvicorn recipe in
# docs/RUNBOOK.md §9) is what an operator sets to the REAL reverse-proxy address for a given
# deployment -- found missing on review: the earlier version of this Dockerfile left
# --forwarded-allow-ips out of the image entirely with a comment saying it "must be the
# reverse proxy's actual address," but gave no way to actually set it short of editing this
# file and rebuilding. Shell form (not exec-array) so the env var expands; `exec` still
# replaces the shell with uvicorn as PID 1, so SIGTERM/SIGINT reach uvicorn directly rather
# than being swallowed by an intermediate shell process.
CMD exec python -m uvicorn server.main:app \
    --host 0.0.0.0 --port "${PORT}" --workers 1 \
    --proxy-headers --forwarded-allow-ips="${ZLCG_FORWARDED_ALLOW_IPS}" \
    --ws-max-size 65536
