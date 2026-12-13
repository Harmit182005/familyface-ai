# FamilyFace AI — one image with the web app and the API (works on x86 and ARM, e.g. Oracle Ampere)

# ---- 1. build the React frontend
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- 2. Python API + face recognition
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FAMILYFACE_DATA_DIR=/data MALLOC_ARENA_MAX=2
RUN apt-get update \
 && apt-get install -y --no-install-recommends libglib2.0-0 curl sqlite3 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/models ./models
COPY backend/set_admin.py backend/relocate_photos.py ./
COPY --from=web /web/dist /app/frontend/dist
RUN useradd --uid 1000 --create-home familyface && mkdir -p /data && chown familyface /data
USER familyface
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fs http://localhost:8000/api/viewer/status || exit 1
# --proxy-headers: Caddy passes the visitor's real address, so login lockouts apply per visitor, not to everyone
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
