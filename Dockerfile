FROM node:20-slim AS frontend
WORKDIR /app/zentinel-ai
COPY zentinel-ai/package.json zentinel-ai/package-lock.json zentinel-ai/.npmrc ./
RUN npm ci
COPY zentinel-ai/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=frontend /app/zentinel-ai/dist/client ./zentinel-ai/dist/client
EXPOSE 8000
CMD ["sh", "-c", "uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
