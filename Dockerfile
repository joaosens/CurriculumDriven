FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libatomic1 \
    ca-certificates \
    fonts-liberation \
    fonts-dejavu-core \
    fontconfig \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic
COPY assets ./assets

RUN pip install --upgrade pip && \
    pip install . && \
    playwright install chromium --with-deps && \
    rm -rf /var/lib/apt/lists/*

RUN mkdir -p /app/output/pdfs

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn curriculum_driven.main:app --host 0.0.0.0 --port ${PORT:-${API_PORT:-8000}}"]
