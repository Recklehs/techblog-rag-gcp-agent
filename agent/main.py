"""Cloud Run 진입점.
기본: web.app (채팅 화면 + Google 로그인 + 횟수 제한, D-G10).
ADK_DEV=1: ADK 기본 API + 개발 웹 UI (로컬 디버깅 전용. 인증이 없으니 배포하지 않는다).
로컬  cd agent && QUOTA_BACKEND=memory OAUTH_CLIENT_ID=<id> MCP_URL=http://127.0.0.1:8080/mcp uv run python main.py
"""
import os
from pathlib import Path

import uvicorn

if os.environ.get("ADK_DEV") == "1":
    from google.adk.cli.fast_api import get_fast_api_app
    app = get_fast_api_app(agents_dir=str(Path(__file__).resolve().parent), web=True,
                           use_local_storage=False, auto_create_session=True)
else:
    from web import app

if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
