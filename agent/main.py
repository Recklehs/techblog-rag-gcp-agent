"""답변 에이전트 Cloud Run 진입점: ADK 기본 API 서버(/run 등). 비공개(IAM, web 서비스 계정만 호출).
세션은 메모리: web 이 질문마다 새 세션을 쓰고 답한 뒤 지운다.
ADK_WEB=1 이면 ADK 개발 웹 UI 도 켠다(로컬 전용).
로컬  cd agent && MCP_URL=http://127.0.0.1:8080/mcp VERIFIER_URL=http://127.0.0.1:8090 uv run python main.py  (http://127.0.0.1:8000)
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
