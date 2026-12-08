"""답변 파이프라인 + 근거 검증 에이전트를 실제 A2A(HTTP, 로컬 포트)로 연결해 본다. LLM 은 가짜, 클라우드 호출 없음."""
import asyncio
import json
import socket
import threading
import time

import pytest
import uvicorn
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.agents import BaseAgent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from techblog_agent import agent as A

EVIDENCE = {"p1": {"post_id": "p1", "url": "https://ex.com/a", "title": "결제 전환", "company": "toss", "lang": "ko",
                   "text": "이중 쓰기 후 읽기를 전환했다"}}
DRAFT = ("토스가 결제 DB를 무중단으로 옮긴 사례가 있습니다.\n"
         "- 이중 쓰기 후 읽기를 전환했습니다. [toss] 결제 전환(https://ex.com/a)\n"
         "- 전환에 3개월 걸렸습니다. [toss] 결제 전환(https://ex.com/a)\n"
         "- 카카오도 같은 방식을 썼습니다. [kakao] 글(https://ex.com/zzz)")
SEEN = []


class FakeDrafter(BaseAgent):
    async def _run_async_impl(self, ctx):
        yield Event(author=self.name, invocation_id=ctx.invocation_id,
                    content=types.Content(role="model", parts=[types.Part(text=DRAFT)]),
                    actions=EventActions(state_delta={"draft": DRAFT, "evidence": EVIDENCE}))


class FakeVerifier(BaseAgent):
    async def _run_async_impl(self, ctx):
        req = json.loads(ctx.user_content.parts[0].text)
        SEEN.append(req)
        out = {"sentences": [{"id": 0, "verdict": "supported", "reason": ""},
                             {"id": 1, "verdict": "supported", "reason": ""},
                             {"id": 2, "verdict": "insufficient", "reason": "기간은 발췌에 없음"},
                             {"id": 3, "verdict": "supported", "reason": ""}], "relevance": 2}
        yield Event(author=self.name, invocation_id=ctx.invocation_id,
                    content=types.Content(role="model", parts=[types.Part(text=json.dumps(out, ensure_ascii=False))]))


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def verifier_url():
    port = _port()
    app = to_a2a(FakeVerifier(name="verifier"), host="127.0.0.1", port=port)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    while not srv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    th.join(5)


def run_pipeline(verifier_url, question="결제 DB 무중단 이전 사례"):
    remote = RemoteA2aAgent(name="verifier", agent_card=f"{verifier_url}/.well-known/agent-card.json",
                            timeout=5, context_builder=A.build_verifier_request)
    root = A.AnswerPipeline(name="techblog_agent", sub_agents=[FakeDrafter(name="drafter"), remote])

    async def go():
        svc = InMemorySessionService()
        runner = Runner(app_name="t", agent=root, session_service=svc, auto_create_session=True)
        result = None
        async for ev in runner.run_async(user_id="u", session_id="s",
                                         new_message=types.Content(role="user", parts=[types.Part(text=question)])):
            if ev.actions and ev.actions.state_delta.get("result"):
                result = ev.actions.state_delta["result"]
        return result
    return asyncio.run(go())


def test_pipeline_over_a2a(verifier_url):
    SEEN.clear()
    r = run_pipeline(verifier_url)
    # 검증기는 세션 기록이 아니라 검증 요청 JSON 하나만 받았다
    assert SEEN and SEEN[-1]["question"] == "결제 DB 무중단 이전 사례" and len(SEEN[-1]["sentences"]) == 4
    assert SEEN[-1]["evidence"][0]["url"] == "https://ex.com/a"
    assert r["verified"] and r["relevance"] == 2
    assert [s["verdict"] for s in r["sentences"]] == ["supported", "supported", "insufficient", "link_not_in_results"]
    assert "3개월" not in r["answer"] and "카카오" not in r["answer"] and "이중 쓰기" in r["answer"]
    assert r["sources"] == [{"company": "toss", "title": "결제 전환", "url": "https://ex.com/a", "lang": "ko"}]


def test_pipeline_without_verifier(monkeypatch):
    monkeypatch.setattr(A, "VERIFY_TIMEOUT", 2)
    r = run_pipeline(f"http://127.0.0.1:{_port()}")    # 아무것도 안 떠 있는 포트
    assert not r["verified"]
    assert [s["verdict"] for s in r["sentences"]] == ["unverified", "unverified", "unverified", "link_not_in_results"]
    assert "3개월" in r["answer"] and "카카오" not in r["answer"]


def test_finalize_edge_cases():
    assert A.finalize(["- 근거 없음 [x] y(https://ex.com/zzz)"], EVIDENCE, None)["answer"] == A.NOT_FOUND
    nf = A.finalize(["말뭉치에서 비슷한 사례를 찾지 못했다"], {}, None)
    assert nf["answer"] == "말뭉치에서 비슷한 사례를 찾지 못했다" and nf["sources"] == []
    assert A.parse_verdict("```json\n{\"sentences\": [], \"relevance\": 0}\n```") == {"sentences": [], "relevance": 0}
    assert A.parse_verdict("모름") is None
