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
        return {"answer": f"답: {q} [toss] 글(https://ex.com/a)", "verified": True, "relevance": 2,
                "sentences": [{"text": f"답: {q}", "verdict": "supported", "reason": "", "kept": True}],
                "sources": [{"company": "toss", "title": "글", "url": "https://ex.com/a", "lang": "ko"}]}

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
    assert client.post("/api/chat", json={"question": "x" * 501}, headers=H("alice")).status_code == 422
    assert client.post("/api/chat", json={"question": "   "}, headers=H("alice")).status_code == 422


def test_public_samples_without_login(client):
    r = client.get("/api/samples")
    assert r.status_code == 200
    samples = r.json()["samples"]
    assert len(samples) >= 2 and all(s["verified"] and s["sentences"] for s in samples)
    assert client.get("/api/me", headers=H("alice")).json()["remaining"] == 2  # 횟수 소모 없음


def test_decide_and_reset():
    assert quota.decide(0, 0, 20, 300).ok and quota.decide(0, 0, 20, 300).remaining == 19
    assert quota.decide(20, 0, 20, 300).reason == "user"
    assert quota.decide(5, 300, 20, 300).reason == "global"
    t = datetime(2026, 12, 8, 23, 59, 0, tzinfo=quota.TZ)
    assert quota.seconds_to_reset(t) == 61 and quota.today(t) == "2026-12-08"


def test_agent_failure_is_502_and_refunds_quota(client, monkeypatch):
    async def boom(q, uid):
        raise RuntimeError("down")
    monkeypatch.setattr(web, "run_agent", boom)
    r = client.post("/api/chat", json={"question": "a"}, headers=H("alice"))
    assert r.status_code == 502 and "차감되지 않았으니" in r.json()["detail"]
    assert client.get("/api/me", headers=H("alice")).json()["remaining"] == 2


def test_chat_returns_verification(client):
    r = client.post("/api/chat", json={"question": "a"}, headers=H("alice")).json()
    assert r["verified"] is True and r["sentences"][0]["verdict"] == "supported"


def test_pick_result_from_adk_event_json():
    from google.adk.events import Event, EventActions
    evs = [Event(author="drafter", actions=EventActions(state_delta={"draft": "x"})),
           Event(author="techblog_agent", actions=EventActions(state_delta={"result": {"answer": "a"}}))]
    for dump in ({"by_alias": True}, {"by_alias": False}):
        js = [e.model_dump(mode="json", exclude_none=True, **dump) for e in evs]
        assert web.pick_result(js) == {"answer": "a"}
    assert web.pick_result([]) is None


def test_run_agent_calls_adk_api_and_deletes_session(monkeypatch):
    import asyncio

    import httpx
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path))
        if req.method == "POST":
            import json as _j
            b = _j.loads(req.content)
            assert b["app_name"] == "techblog_agent" and b["new_message"]["parts"][0]["text"] == "q"
            return httpx.Response(200, json=[{"actions": {"stateDelta": {"result": {"answer": "ok"}}}}])
        return httpx.Response(200, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    assert asyncio.run(web.run_agent("q", "42")) == {"answer": "ok"}
    assert calls[0] == ("POST", "/run") and calls[1][0] == "DELETE" and calls[1][1].startswith("/apps/techblog_agent/users/u42/sessions/")


def test_answer_eval_scoring(tmp_path):
    from eval import answer_eval as E
    res = {"verified": True, "relevance": 2, "sources": [{"url": "https://ex.com/a"}],
           "sentences": [{"text": "요약", "verdict": "supported", "kept": True},
                         {"text": "- a (https://ex.com/a)", "verdict": "supported", "kept": True},
                         {"text": "- b (https://ex.com/a)", "verdict": "insufficient", "kept": False},
                         {"text": "- c (https://ex.com/z)", "verdict": "link_not_in_results", "kept": False}]}
    s = E.score(res, "https://ex.com/a")
    assert s["supported"] == 1 / 3 and s["insufficient"] == 1 / 4 and s["link_error"] == 1 / 3 and s["gold_cited"]
    assert s["final_supported"] == 1.0 and s["final_bad"] == 0.0 and s["dropped_rate"] == 0.5
    s2 = E.score({**res, "verified": False}, None)
    assert s2["supported"] is None and s2["final_supported"] is None and s2["gold_cited"] is None
    summ = E.summarize([s, s2])
    assert summ["검증 실패"] == 1 and summ["근거 일치율"] == round(1 / 3, 3) and summ["최종 근거 일치율(검증 후)"] == 1.0
    audit_file = tmp_path / "audit.jsonl"
    assert E.write_blind_audit({"0": {"q": "질문", "result": res}}, [0], audit_file) == 4
    assert "verdict" not in audit_file.read_text(encoding="utf-8").splitlines()[0] or "human_or_cross_verdict" in audit_file.read_text(encoding="utf-8")
    assert E.sample(list(range(116)), 20) == E.sample(list(range(116)), 20) and len(set(E.sample(list(range(116)), 20))) == 20
