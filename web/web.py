"""공개용 웹 서버 (D-G10, D-G11): 채팅 화면 + Google 로그인 + 사용자별 횟수 제한 → 답변 에이전트 서비스 호출.

GET  /            채팅 화면 (static/index.html, OAuth 클라이언트 ID 를 넣어 서빙)
GET  /assets/*    화면 JS·CSS (frontend/ 를 빌드한 결과: make web-build)
GET  /api/samples 비로그인 미리보기 예시 (클라우드·쿼터 소모 없음)
GET  /api/me      로그인 확인 + 오늘 남은 횟수 (+ 답변 에이전트 백그라운드 warm-up)
POST /api/chat    {"question": "..."} -> {"answer", "sentences": [{text, verdict, reason, kept}], "sources", "verified", "remaining"}
GET  /healthz

인증: 브라우저가 Google Identity Services 로 받은 ID 토큰을 Authorization: Bearer 로 보낸다.
  google-auth 의 verify_oauth2_token 으로 서명·만료·발급자·aud(=OAUTH_CLIENT_ID) 를 확인한다. ALLOWED_EMAILS 가 있으면 그 계정만.
에이전트는 별도 Cloud Run(agent/, 비공개 ADK API 서버)이고, 이 서버의 서비스 계정 ID 토큰으로 /run 을 부른다.
  질문 하나마다 새 세션을 쓰고 답한 뒤 지운다(인스턴스가 여러 개여도 세션이 어긋나지 않는다).
로컬  cd web && QUOTA_BACKEND=memory OAUTH_CLIENT_ID=<id> AGENT_URL=http://127.0.0.1:8000 uv run python web.py  (http://127.0.0.1:8081)
"""
import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import quota as quota_mod

AGENT_URL = os.environ.get("AGENT_URL", "http://127.0.0.1:8000").rstrip("/")
AGENT_APP = "techblog_agent"
AGENT_TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "140"))
TOKEN_TTL = 45 * 60
MAX_QUESTION = int(os.environ.get("MAX_QUESTION", "500"))
WARMUP_COOLDOWN = 300.0
_last_warmup = 0.0
STATIC = Path(__file__).resolve().parent / "static"    # frontend/ 빌드 결과 (git 에 없음)
SAMPLES = Path(__file__).resolve().parent / "samples.json"


def load_samples() -> list[dict]:
    return json.loads(SAMPLES.read_text(encoding="utf-8")) if SAMPLES.exists() else []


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


class _IdToken:
    """답변 에이전트(Cloud Run, 비공개) 호출용 ID 토큰. 로컬 주소면 쓰지 않는다."""

    def __init__(self, url: str):
        p = urlparse(url)
        self.audience, self._token, self._exp = f"{p.scheme}://{p.netloc}", None, 0.0

    def headers(self) -> dict[str, str]:
        if urlparse(self.audience).hostname in ("127.0.0.1", "localhost", "::1"):
            return {}
        if os.environ.get("ID_TOKEN"):   # 로컬에서 배포된 에이전트를 부를 때: ID_TOKEN=$(gcloud auth print-identity-token)
            return {"Authorization": f"Bearer {os.environ['ID_TOKEN']}"}
        if time.time() > self._exp:
            import google.auth.transport.requests
            import google.oauth2.id_token
            self._token = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), self.audience)
            self._exp = time.time() + TOKEN_TTL
        return {"Authorization": f"Bearer {self._token}"}


_agent_token = _IdToken(AGENT_URL)


def pick_result(events: list[dict]) -> dict | None:
    """ADK /run 응답(이벤트 목록)에서 마지막 state_delta["result"] 를 찾는다. 키 이름은 camelCase·snake_case 둘 다."""
    for ev in reversed(events):
        acts = ev.get("actions") or {}
        delta = acts.get("stateDelta") or acts.get("state_delta") or {}
        if delta.get("result"):
            return delta["result"]
    return None


async def run_agent(question: str, user_id: str) -> dict:
    """답변 에이전트 서비스의 ADK API(/run)를 부른다. 질문마다 새 세션을 쓰고 끝나면 지운다."""
    sid = uuid.uuid4().hex
    uid = f"u{user_id}"
    body = {"app_name": AGENT_APP, "user_id": uid, "session_id": sid,
            "new_message": {"role": "user", "parts": [{"text": question}]}}
    async with httpx.AsyncClient(base_url=AGENT_URL, timeout=AGENT_TIMEOUT, headers=_agent_token.headers()) as c:
        try:
            r = await c.post("/run", json=body)
            r.raise_for_status()
            result = pick_result(r.json())
        finally:
            try:
                await c.delete(f"/apps/{AGENT_APP}/users/{uid}/sessions/{sid}")
            except httpx.HTTPError:
                pass
    if not result:
        raise RuntimeError("답변 에이전트 응답에 result 가 없다")
    return result


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/assets", StaticFiles(directory=STATIC / "assets", check_dir=False), name="assets")
_quota = None    # 첫 요청 때 만든다(테스트는 미리 넣는다)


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


async def warmup_agent() -> None:
    """사용자가 로그인해 질문을 입력하는 동안 비공개 agent 컨테이너를 미리 깨운다."""
    global _last_warmup
    now = time.time()
    if now - _last_warmup < WARMUP_COOLDOWN or urlparse(AGENT_URL).hostname in ("127.0.0.1", "localhost", "::1"):
        return
    _last_warmup = now
    try:
        async with httpx.AsyncClient(base_url=AGENT_URL, timeout=10.0, headers=_agent_token.headers()) as c:
            await c.get("/list-apps")
    except Exception:
        pass


@app.get("/api/samples")
def samples():
    return {"samples": load_samples()}


@app.get("/api/me")
async def me(user: dict = Depends(current_user)):
    asyncio.create_task(warmup_agent())
    return {"email": user.get("email"), "remaining": get_quota().peek(user["sub"])}


@app.post("/api/chat")
async def chat(body: Ask, user: dict = Depends(current_user)):
    q = body.question.strip()
    if not q:
        raise HTTPException(422, "질문이 비어 있습니다")
    quota = get_quota()
    r = quota.take(user["sub"])
    if not r.ok:
        who = "오늘 질문 횟수를 다 썼습니다" if r.reason == "user" else "오늘 서비스 전체 질문 한도에 도달했습니다"
        return JSONResponse({"detail": f"{who}. 약 {r.retry_after // 3600 + 1}시간 뒤(자정)에 초기화됩니다",
                             "retry_after": r.retry_after}, status_code=429,
                            headers={"Retry-After": str(r.retry_after)})
    try:
        res = await run_agent(q, user["sub"])
    except Exception:
        try:
            quota.release(user["sub"])
        except Exception:
            pass
        raise HTTPException(502, "답변 에이전트가 응답하지 않았습니다. 횟수는 차감되지 않았으니 잠시 뒤 다시 시도해 주세요")
    return {**{k: res.get(k) for k in ("answer", "sentences", "sources", "verified", "relevance")},
            "remaining": r.remaining}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8081")))
