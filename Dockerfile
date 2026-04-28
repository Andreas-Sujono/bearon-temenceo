FROM python:3.12-slim

WORKDIR /app

# System deps for asyncpg and general use
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    ca-certificates \
    gnupg \
    && rm -rf /var/lib/apt/lists/*

# Node 20 — needed so nanobot can spawn the official Notion MCP server
# (`@notionhq/notion-mcp-server`) over stdio. Pre-installing the package
# globally avoids a per-invocation `npx` fetch and keeps startup deterministic.
RUN curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g @notionhq/notion-mcp-server \
    && npm cache clean --force

# Install Python deps first (better layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source
COPY src/ ./src/
COPY scripts/ ./scripts/
COPY skills/ ./skills/
COPY alembic.ini .
COPY alembic/ ./alembic/

# config.yaml is mounted at runtime via volume

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

# On startup: run migrations, generate agent dirs from config, then start coordinator.
CMD ["sh", "-c", "alembic upgrade head && python -m scripts.setup && python -m src.main"]
