FROM node:20-slim AS frontend
WORKDIR /app/zentinel-ai

# 1. Configurações para reduzir consumo de memória do Node/Vite/npm
ENV NODE_OPTIONS="--max-old-space-size=384"
ENV GENERATE_SOURCEMAP=false

COPY zentinel-ai/package.json zentinel-ai/package-lock.json zentinel-ai/.npmrc ./

# 2. Usa --no-audit e --prefer-offline para economizar RAM no npm
RUN npm ci --no-audit --prefer-offline

COPY zentinel-ai/ ./

# 3. Executa o build dentro do limite estipulado
RUN npm run build

FROM python:3.13-slim
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=frontend /app/zentinel-ai/dist/client ./zentinel-ai/dist/client

EXPOSE 8000
CMD ["sh", "-c", "uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]