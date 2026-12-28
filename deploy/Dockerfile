FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-cache
COPY backend/ ./
COPY deploy/healthcheck.py /srv/healthcheck.py
# A new volume takes the owner of this folder.
RUN useradd --system app && install -d -o app data
USER app
ENV PATH=/srv/backend/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
HEALTHCHECK --interval=30s --timeout=10s --start-period=15m CMD ["python", "/srv/healthcheck.py"]
CMD ["python", "-m", "app.deploy_server"]
