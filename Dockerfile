# Worker image (always-on host). The dashboard is deployed separately on Vercel.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml alembic.ini ./
COPY src ./src
COPY migrations ./migrations
RUN pip install ".[worker]"

# Apply migrations, then run the worker. The host restarts the container if it exits.
CMD ["sh", "-c", "anchorline migrate && exec anchorline worker"]
