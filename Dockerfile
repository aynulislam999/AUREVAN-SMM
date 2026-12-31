FROM python:3.13-slim
WORKDIR /srv
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY admin ./admin_static
COPY web ./web
RUN useradd --system appuser
USER appuser
# Migrations run automatically at start-up.
CMD ["sh", "-c", "uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
