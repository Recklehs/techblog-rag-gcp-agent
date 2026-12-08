"""근거 검증 에이전트를 A2A 서버로 띄운다 (ADK to_a2a, D-G11).
에이전트 카드: GET /.well-known/agent-card.json, JSON-RPC: POST /
PUBLIC_URL (Cloud Run 서비스 주소) 이 있으면 카드에 그 주소를 쓴다. 인증은 Cloud Run IAM(비공개, 답변 에이전트만 invoker).
로컬  cd verifier && uv run python main.py   (http://127.0.0.1:8090)
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import uvicorn
from google.adk.a2a.utils.agent_to_a2a import to_a2a

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verifier_agent.agent import root_agent  # noqa: E402

PORT = int(os.environ.get("PORT", "8090"))
_pub = urlparse(os.environ.get("PUBLIC_URL", f"http://127.0.0.1:{PORT}"))
app = to_a2a(root_agent, host=_pub.hostname, port=_pub.port or (443 if _pub.scheme == "https" else 80),
             protocol=_pub.scheme)

if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=PORT)
