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

# package-lock.json only (not bun.lock -- CI and run-dev.sh both require npm; a stray
# `bun install` here would resolve a different dependency tree, see docs/RUNBOOK.md and
# DEPLOYABILITY.md's B6 note). Copied alone first so this layer only invalidates when a
# dependency actually changes, not on every source edit.
COPY zentinel-ai/package.json zentinel-ai/package-lock.json ./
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

# REL1: baked in as a build arg, not read from the environment at runtime -- a caller cannot
# accidentally override what build produced this image, and /api/healthz (O3) surfaces it so
# "what is running?" is one HTTP request instead of a guess.
ARG GIT_SHA=unknown
ENV ZLCG_GIT_SHA=${GIT_SHA} \
    ZLCG_ENV=production \
    PYTHONUNBUFFERED=1

EXPOSE 8000

# Liveness only (O3's own reasoning: gating this on an upstream would convert a data outage
# into a restart loop) -- start-period gives the cold sweep (~216s, see config.py's own
# comment on QUOTES_TIMEOUT_SEC) room without failing the check while it's still warming up.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -sf http://127.0.0.1:8000/api/healthz || exit 1

# --workers 1 is not a placeholder (O1: the quote cache and modeling stores are still
# process-local). --proxy-headers plus --forwarded-allow-ips is intentionally NOT baked in
# here -- it must be the reverse proxy's actual address, a per-deployment decision documented
# in docs/RUNBOOK.md §9, not a default this image can safely assume.
CMD ["python", "-m", "uvicorn", "server.main:app", \
     "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
