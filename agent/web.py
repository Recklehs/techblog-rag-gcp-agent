"""공개용 웹 서버 (D-G10): 채팅 화면 + Google 로그인 + 사용자별 횟수 제한 + ADK 에이전트 실행.

GET  /           채팅 화면 (static/index.html, OAuth 클라이언트 ID 를 넣어 서빙)
GET  /api/me     로그인 확인 + 오늘 남은 횟수
POST /api/chat   {"question": "..."} -> {"answer", "sources": [...], "remaining"}
GET  /healthz

인증: 브라우저가 Google Identity Services 로 받은 ID 토큰을 Authorization: Bearer 로 보낸다.
  google-auth 의 verify_oauth2_token 으로 서명·만료·발급자·aud(=OAUTH_CLIENT_ID) 를 확인한다. ALLOWED_EMAILS 가 있으면 그 계정만.
ADK 가 기본으로 여는 API·개발 UI 경로는 이 앱에 없다. 대화는 질문 하나마다 새 세션(메모리)이고 답한 뒤 지운다:
  인스턴스가 여러 개여도 세션이 어긋나지 않는다.
"""
import json
import os
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

import quota as quota_mod

APP_NAME = "techblog"
MAX_QUESTION = 1000
STATIC = Path(__file__).resolve().parent / "static"


def verify_google_token(token: str) -> dict:
    from google.auth.transport import requests as gr
    from google.oauth2 import id_token
    client_id = os.environ.get("OAUTH_CLIENT_ID", "")
    if not client_id:
        raise ValueError("OAUTH_CLIENT_ID 없음")
    return id_token.verify_oauth2_token(token, gr.Request(), client_id)


def allowed_emails() -> set[str]:
    return {e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()}


def current_user(authorization: str = Header(default="")) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "로그인이 필요합니다")
    try:
        claims = verify_google_token(authorization[7:])
    except Exception:
        raise HTTPException(401, "로그인이 만료됐거나 올바르지 않습니다. 다시 로그인해 주세요")
    if not claims.get("email_verified"):
        raise HTTPException(401, "확인된 이메일 계정만 쓸 수 있습니다")
    allow = allowed_emails()
    if allow and claims.get("email", "").lower() not in allow:
        raise HTTPException(403, "허용된 계정이 아닙니다")
    return claims


def find_posts(obj) -> list[dict]:
    """도구 응답(형식이 MCP·ADK 버전마다 조금씩 다름)에서 post_id·url 이 있는 dict 를 모두 찾는다."""
    out = []
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return out
    if isinstance(obj, dict):
        if "post_id" in obj and "url" in obj:
            return [obj]
        for v in obj.values():
            out += find_posts(v)
    elif isinstance(obj, list):
        for v in obj:
            out += find_posts(v)
    return out


def cited_sources(answer: str, posts: list[dict]) -> list[dict]:
    """답에 URL 이 실제로 나온 글만, 처음 나온 순서대로."""
    seen, out = set(), []
    for p in sorted(posts, key=lambda p: answer.find(p["url"]) if p["url"] in answer else len(answer)):
        if p["url"] in answer and p["post_id"] not in seen:
            seen.add(p["post_id"])
            out.append({k: p.get(k) for k in ("company", "title", "url", "lang")})
    return out


async def run_agent(question: str, user_id: str) -> tuple[str, list[dict]]:
    from google.genai import types
    global _runner
    if _runner is None:
        _runner = make_runner()
    runner = _runner
    sid = uuid.uuid4().hex
    await runner.session_service.create_session(app_name=APP_NAME, user_id=user_id, session_id=sid)
    answer, posts = "", []
    try:
        msg = types.Content(role="user", parts=[types.Part(text=question)])
        async for ev in runner.run_async(user_id=user_id, session_id=sid, new_message=msg):
            for fr in ev.get_function_responses() or []:
                posts += find_posts(fr.response)
            if ev.is_final_response() and ev.content and ev.content.parts:
                answer = "".join(p.text or "" for p in ev.content.parts)
    finally:
        await runner.session_service.delete_session(app_name=APP_NAME, user_id=user_id, session_id=sid)
    return answer, cited_sources(answer, posts)


def make_runner():
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from techblog_agent.agent import root_agent
    return Runner(app_name=APP_NAME, agent=root_agent, session_service=InMemorySessionService())


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_quota = None    # 첫 요청 때 만든다(테스트는 미리 넣는다)
_runner = None


def get_quota():
    global _quota
    if _quota is None:
        _quota = quota_mod.from_env()
    return _quota


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    return html.replace("__OAUTH_CLIENT_ID__", os.environ.get("OAUTH_CLIENT_ID", ""))


@app.get("/api/me")
def me(user: dict = Depends(current_user)):
    return {"email": user.get("email"), "remaining": get_quota().peek(user["sub"])}


@app.post("/api/chat")
async def chat(body: Ask, user: dict = Depends(current_user)):
    q = body.question.strip()
    if not q:
        raise HTTPException(422, "질문이 비어 있습니다")
    r = get_quota().take(user["sub"])
    if not r.ok:
        who = "오늘 질문 횟수를 다 썼습니다" if r.reason == "user" else "오늘 서비스 전체 질문 한도에 도달했습니다"
        return JSONResponse({"detail": f"{who}. 약 {r.retry_after // 3600 + 1}시간 뒤(자정)에 초기화됩니다",
                             "retry_after": r.retry_after}, status_code=429,
                            headers={"Retry-After": str(r.retry_after)})
    answer, sources = await run_agent(q, user["sub"])
    return {"answer": answer, "sources": sources, "remaining": r.remaining}
