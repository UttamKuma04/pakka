FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1

RUN useradd --create-home agent
WORKDIR /app
RUN chown agent:agent /app
USER agent

# Dependencies first, so code changes don't reinstall them.
COPY --chown=agent:agent pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"
RUN python -m livekit.agents download-files

COPY --chown=agent:agent agent.py ./
CMD ["python", "agent.py", "start"]
