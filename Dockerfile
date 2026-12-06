FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev
COPY alembic.ini scoring.yml ./
COPY migrations ./migrations
CMD ["sh", "-c", "uv run --no-dev alembic upgrade head && uv run --no-dev lead-pipeline run"]
