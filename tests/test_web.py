"""웹 서버: 인증·횟수 제한·출처 추출. 가짜 토큰 검증·가짜 에이전트, 클라우드 호출 없음."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import quota
import web

USERS = {"alice": {"sub": "1", "email": "alice@example.com", "email_verified": True},
         "unverified": {"sub": "2", "email": "u@example.com", "email_verified": False}}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("OAUTH_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)

    def verify(tok):
        if tok not in USERS:
            raise ValueError("bad")
        return USERS[tok]

    async def fake_run(q, uid):
        return f"답: {q} [toss] 글(https://ex.com/a)", [{"company": "toss", "title": "글", "url": "https://ex.com/a", "lang": "ko"}]

    monkeypatch.setattr(web, "verify_google_token", verify)
    monkeypatch.setattr(web, "_quota", quota.MemoryQuota(user_limit=2, all_limit=3))
    monkeypatch.setattr(web, "run_agent", fake_run)
    return TestClient(web.app)


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_index_injects_client_id(client):
    r = client.get("/")
    assert r.status_code == 200 and "cid.apps.googleusercontent.com" in r.text and "__OAUTH" not in r.text


def test_auth_required(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=H("nope")).status_code == 401
    assert client.get("/api/me", headers=H("unverified")).status_code == 401
    assert client.post("/api/chat", json={"question": "x"}).status_code == 401
    # ADK 기본 경로는 없다
    assert client.get("/list-apps").status_code == 404 and client.get("/docs").status_code == 404


def test_allowed_emails(client, monkeypatch):
    monkeypatch.setenv("ALLOWED_EMAILS", "bob@example.com")
    assert client.get("/api/me", headers=H("alice")).status_code == 403
    monkeypatch.setenv("ALLOWED_EMAILS", "Alice@example.com, bob@example.com")
    assert client.get("/api/me", headers=H("alice")).status_code == 200


def test_chat_and_user_limit(client):
    assert client.get("/api/me", headers=H("alice")).json()["remaining"] == 2
    r = client.post("/api/chat", json={"question": "  카프카  "}, headers=H("alice"))
    assert r.status_code == 200
    assert r.json()["answer"].startswith("답: 카프카") and r.json()["remaining"] == 1
    assert r.json()["sources"][0]["url"] == "https://ex.com/a"
    assert client.post("/api/chat", json={"question": "b"}, headers=H("alice")).json()["remaining"] == 0
    r = client.post("/api/chat", json={"question": "c"}, headers=H("alice"))
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0 and "다 썼습니다" in r.json()["detail"]


def test_global_limit(client):
    st = web._quota
    st.all_limit = 1
    assert client.post("/api/chat", json={"question": "a"}, headers=H("alice")).status_code == 200
    USERS["carol"] = {"sub": "3", "email": "c@example.com", "email_verified": True}
    r = client.post("/api/chat", json={"question": "a"}, headers=H("carol"))
    assert r.status_code == 429 and "전체" in r.json()["detail"]


def test_question_validation(client):
    assert client.post("/api/chat", json={"question": ""}, headers=H("alice")).status_code == 422
    assert client.post("/api/chat", json={"question": "x" * 1001}, headers=H("alice")).status_code == 422
    assert client.post("/api/chat", json={"question": "   "}, headers=H("alice")).status_code == 422


def test_decide_and_reset():
    assert quota.decide(0, 0, 20, 300).ok and quota.decide(0, 0, 20, 300).remaining == 19
    assert quota.decide(20, 0, 20, 300).reason == "user"
    assert quota.decide(5, 300, 20, 300).reason == "global"
    t = datetime(2026, 12, 8, 23, 59, 0, tzinfo=quota.TZ)
    assert quota.seconds_to_reset(t) == 61 and quota.today(t) == "2026-12-08"


def test_find_and_cite_posts():
    resp = {"content": [{"type": "text", "text": '[{"post_id":"p1","url":"https://ex.com/a","title":"A","company":"x"},'
                                                 '{"post_id":"p2","url":"https://ex.com/b","title":"B","company":"y"}]'}]}
    posts = web.find_posts(resp)
    assert [p["post_id"] for p in posts] == ["p1", "p2"]
    cited = web.cited_sources("먼저 https://ex.com/b 그리고 https://ex.com/a", posts + posts)
    assert [c["url"] for c in cited] == ["https://ex.com/b", "https://ex.com/a"]
    assert web.cited_sources("링크 없음", posts) == []


def test_run_agent_collects_answer_and_cleans_session(monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS

    from google.adk.sessions import InMemorySessionService

    tool_out = {"content": [{"type": "text", "text": '[{"post_id":"p1","url":"https://ex.com/a","title":"A","company":"x","lang":"ko"}]'}]}
    events = [NS(get_function_responses=lambda: [NS(response=tool_out)], is_final_response=lambda: False, content=None),
              NS(get_function_responses=lambda: [], is_final_response=lambda: True,
                 content=NS(parts=[NS(text="[x] A(https://ex.com/a) 참고")]))]
    svc = InMemorySessionService()

    class FakeRunner:
        session_service = svc

        async def run_async(self, **kw):
            assert (await svc.get_session(app_name=web.APP_NAME, user_id=kw["user_id"], session_id=kw["session_id"]))
            for e in events:
                yield e

    monkeypatch.setattr(web, "_runner", FakeRunner())
    answer, sources = asyncio.run(web.run_agent("q", "u1"))
    assert answer.startswith("[x] A") and sources == [{"company": "x", "title": "A", "url": "https://ex.com/a", "lang": "ko"}]
    left = asyncio.run(svc.list_sessions(app_name=web.APP_NAME, user_id="u1"))
    assert left.sessions == []   # 답한 뒤 세션을 지운다
