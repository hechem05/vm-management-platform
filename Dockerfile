# One Dockerfile, two images. docker-compose.yml picks one with "target".

# ---- Backend: Python API ----
FROM python:3.12-slim AS backend
WORKDIR /app
ENV PYTHONUNBUFFERED=1
# Dependencies first, so Docker reuses this layer when only the code changes.
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/main.py .
# Run without root privileges.
USER nobody
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]

# ---- Frontend: nginx serves the page and forwards /api to the backend ----
FROM nginx:1.27-alpine AS frontend
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY frontend/index.html frontend/style.css frontend/app.js /usr/share/nginx/html/
EXPOSE 80
