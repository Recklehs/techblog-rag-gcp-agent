"""MCP 서버를 로컬에서 띄우고(검색은 가짜), ADK 의 McpToolset 으로 도구 목록·호출이 되는지. 클라우드 호출 없음."""
import asyncio
import json
import socket
import threading
import time

import pytest
import uvicorn

from mcp_server import server

FAKE = [{"post_id": "a" * 16, "company": "toss", "title": "결제 시스템 무중단 전환", "url": "https://example.com/a",
         "lang": "ko", "excerpt": "발췌"}]
FAKE_EN = [{"post_id": "b" * 16, "company": "github", "title": "Zero-downtime payment migration", "url": "https://example.com/b",
            "lang": "en", "excerpt": "excerpt"}]


@pytest.fixture()
def mcp_url(monkeypatch):
    calls = []

    def fake_search(q, top_k=5):
        calls.append((q, top_k))
        return FAKE_EN[:top_k] if q.isascii() else FAKE[:top_k]
    monkeypatch.setattr(server, "search_posts", fake_search)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(server.app(), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    while not srv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp", calls
    srv.should_exit = True
    th.join(5)


def test_adk_toolset_lists_and_calls_search(mcp_url):
    url, calls = mcp_url
    from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
    from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

    async def go():
        ts = McpToolset(connection_params=StreamableHTTPConnectionParams(url=url), tool_filter=["search_techblog"])
        try:
            tools = await ts.get_tools()
            assert [t.name for t in tools] == ["search_techblog"]
            res = await tools[0].run_async(args={"query": "  결제 무중단 전환  ", "query_en": "zero-downtime payment migration", "top_k": 99}, tool_context=None)
            return res
        finally:
            await ts.close()

    res = asyncio.run(go())
    assert calls == [("결제 무중단 전환", 5), ("zero-downtime payment migration", 5)]   # 공백 제거, top_k 상한 5 (모델이 99 를 줘도), 언어별로 한 번씩
    text = json.dumps(res, ensure_ascii=False, default=str)
    assert "결제 시스템 무중단 전환" in text and "https://example.com/a" in text and "https://example.com/b" in text


def test_merge_interleaves_and_dedupes():
    p = lambda *ids: [{"post_id": i} for i in ids]
    assert [x["post_id"] for x in server.merge([p("k1", "k2", "k3", "k4"), p("e1", "k1", "e2")], 5)] == ["k1", "e1", "k2", "k3", "e2"]
    assert server.merge([], 5) == [] and len(server.merge([p("a", "b")], 5)) == 2


def test_empty_query_returns_nothing(monkeypatch):
    monkeypatch.setattr(server, "search_posts", lambda *a, **k: pytest.fail("검색하면 안 됨"))
    assert server.search_techblog("   ") == [] and server.search_techblog("", "  ") == []
