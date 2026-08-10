FROM node:25-slim@sha256:81db02c4b671288a03915da9534dbd54f96d0e7c24d80ccc54f5b36b2e684370 AS frontend
WORKDIR /build/zentinel-ai

ENV NODE_OPTIONS="--max-old-space-size=384"

COPY zentinel-ai/package.json zentinel-ai/package-lock.json zentinel-ai/.npmrc ./
RUN npm ci --no-audit --no-fund

COPY zentinel-ai/ ./
RUN npm run build

FROM python:3.13-slim@sha256:6771159cd4fa5d9bba1258caf0b82e6b73458c694d178ad97c5e925c2d0e1a91 AS runtime
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY server/ ./server/
COPY static/ ./static/
COPY docs/ ./docs/
COPY --from=frontend /build/zentinel-ai/dist/client ./zentinel-ai/dist/client

RUN groupadd --system zlcg && useradd --system --gid zlcg --home-dir /app --no-create-home zlcg \
    && chown -R zlcg:zlcg /app
USER zlcg

ARG GIT_SHA=unknown
ENV PORT=8000 \
    ZLCG_GIT_SHA=${GIT_SHA} \
    ZLCG_ENV=production \
    PYTHONUNBUFFERED=1 \
    ZLCG_FORWARDED_ALLOW_IPS=127.0.0.1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -sf "http://127.0.0.1:${PORT}/api/healthz" || exit 1

CMD exec python -m uvicorn server.main:app \
    --host 0.0.0.0 --port "${PORT}" --workers 1 \
    --proxy-headers --forwarded-allow-ips="${ZLCG_FORWARDED_ALLOW_IPS}" \
    --ws-max-size 65536
    