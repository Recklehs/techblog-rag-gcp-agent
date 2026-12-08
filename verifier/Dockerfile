# 빌드: 저장소 루트에서  docker build -f verifier/Dockerfile -t <이미지> .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project --only-group agent
COPY verifier/ ./verifier/
RUN useradd -r -u 10001 app
USER app
ENV PORT=8080 HOST=0.0.0.0 GOOGLE_GENAI_USE_VERTEXAI=TRUE
CMD ["/app/.venv/bin/python", "verifier/main.py"]
