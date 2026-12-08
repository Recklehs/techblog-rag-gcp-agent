# 빌드: 저장소 루트에서  docker build -f mcp_server/Dockerfile -t <이미지> .
# posts_meta.json 은 ingest/prepare_docs.py 가 만든다(빌드 전에 make prepare).
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project --only-group mcp
COPY mcp_server/ ./mcp_server/
RUN test -s mcp_server/posts_meta.json || (echo "posts_meta.json 없음: make prepare 먼저" && exit 1)
RUN useradd -r -u 10001 app
USER app
ENV PORT=8080 HOST=0.0.0.0
CMD ["/app/.venv/bin/python", "-m", "mcp_server.server"]
