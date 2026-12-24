# One image for every process of the app. compose.yaml chooses the command.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1

WORKDIR /app

# The packages first: this slow layer is reused until uv.lock changes
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# The code finds migrations/, seed/ and data-pack/ next to src/. uv installs the project
# in editable mode, so src/ is used where it is and that stays true.
COPY migrations ./migrations
COPY seed ./seed
COPY data-pack/orders.csv ./data-pack/orders.csv
COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --no-create-home app
USER app

ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
CMD ["python", "-m", "support_agent.worker"]
