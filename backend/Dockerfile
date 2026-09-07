FROM python:3.13.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN groupadd --system --gid 10001 adops \
    && useradd --system --uid 10001 --gid adops --home-dir /nonexistent adops

COPY pyproject.toml README.md ./
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN python -m pip install --no-cache-dir .

USER adops
EXPOSE 8000
CMD ["uvicorn", "ad_ops.entrypoints.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

