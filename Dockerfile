# Stage 1: build the Python environment including the C++ kernel (scikit-build-core + CMake).
FROM python:3.12-slim AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential cmake ninja-build \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY kernel ./kernel
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# Stage 2: runtime image with only the finished environment (no compiler).
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 TZ=Europe/Berlin PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY src/kb/storage/migrations ./src/kb/storage/migrations
CMD ["kb", "worker"]
