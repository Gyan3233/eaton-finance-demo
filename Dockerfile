# Single container for a hosted demo: builds the React workspace, then serves it and the API from FastAPI.
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build && rm -f dist/snapshot.json

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ .
COPY --from=ui /ui/dist /srv/static
ENV FRONTEND_DIST=/srv/static \
    DATABASE_URL=sqlite:////tmp/finance_agents.db \
    SAP_ADAPTER=mock AUTH_MODE=demo LLM_PROVIDER=mock
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
