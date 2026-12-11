# 빌드: 저장소 루트에서  docker build -f web/Dockerfile -t <이미지> .
# 1단계: 화면 빌드 (Vite + React + Tailwind). 결과만 다음 단계로 복사한다
FROM node:22-slim AS frontend
WORKDIR /src/web/frontend
COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN npm ci
COPY web/frontend/ ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project --only-group web
COPY web/*.py web/samples.json ./web/
COPY --from=frontend /src/web/static/ ./web/static/
RUN useradd -r -u 10001 app
USER app
ENV PORT=8080 HOST=0.0.0.0
WORKDIR /app/web
CMD ["/app/.venv/bin/python", "web.py"]
