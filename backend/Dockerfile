# Stage 1: Build React SPA
FROM node:20-alpine AS frontend-build

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ .
RUN npm run build

# Stage 2: Python FastAPI + Telethon listener + built SPA
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies for psycopg2/cryptography build fallbacks
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend source
COPY backend/ .

# Copy built frontend into FastAPI static directory (AD-13, E04-REQ-12)
COPY --from=frontend-build /frontend/dist ./static

# Persistent directory for Telethon session file (AD-3, E04-REQ-15)
RUN mkdir -p /app/data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

# Single Uvicorn worker required by AD-3 / E04-REQ-14 (one stateful Telethon listener)
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
