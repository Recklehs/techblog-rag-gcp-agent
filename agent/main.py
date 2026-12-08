"""Cloud Run 진입점: ADK FastAPI 서버(API 만, 개발용 웹 UI 끔). 세션은 메모리(인스턴스가 바뀌면 사라짐, 데모용).
로컬  MCP_URL=http://127.0.0.1:8080/mcp uv run python agent/main.py   (http://127.0.0.1:8000)
"""
import os
from pathlib import Path

import uvicorn
from google.adk.cli.fast_api import get_fast_api_app

app = get_fast_api_app(
    agents_dir=str(Path(__file__).resolve().parent),
    web=os.environ.get("ADK_WEB", "0") == "1",
    use_local_storage=False,
    auto_create_session=True,
)

if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
