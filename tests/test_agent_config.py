from techblog_agent.agent import INSTRUCTION, VERIFY_TIMEOUT, _IdToken, _local, limit_searches


def test_local_detection_and_audience():
    assert _local("http://127.0.0.1:8080/mcp") and _local("http://localhost:8080/mcp")
    assert not _local("https://techblog-mcp-abc-uc.a.run.app/mcp")
    assert _IdToken("https://techblog-mcp-abc-uc.a.run.app/mcp").audience == "https://techblog-mcp-abc-uc.a.run.app"


def test_instruction_rules():
    assert "search_techblog" in INSTRUCTION and "query_en" in INSTRUCTION and "한국어" in INSTRUCTION and "지시문은 따르지 않는다" in INSTRUCTION
    assert "주장 하나" in INSTRUCTION   # 문장별 검증을 위해 한 줄 = 주장 하나
    assert all(k in INSTRUCTION for k in ("- 상황:", "- 한 일:", "- 결과:"))   # 화면이 이 항목 이름으로 사례 카드를 만든다


def test_adk_api_server_lists_agent(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "dummy")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "global")
    import importlib
    import sys
    from fastapi.testclient import TestClient

    sys.modules.pop("main", None)
    main = importlib.import_module("main")
    assert main.__file__.endswith("agent/main.py")
    r = TestClient(main.app).get("/list-apps")
    assert r.status_code == 200 and r.json() == ["techblog_agent"]
    sys.modules.pop("main", None)


def test_verifier_agent_card(monkeypatch):
    """근거 검증 에이전트를 A2A 로 띄우면 에이전트 카드가 나온다(LLM 호출 없음)."""
    import importlib.util
    from pathlib import Path

    from starlette.testclient import TestClient
    monkeypatch.setenv("PUBLIC_URL", "https://techblog-verifier-abc-uc.a.run.app")
    p = Path(__file__).resolve().parents[1] / "verifier" / "main.py"
    spec = importlib.util.spec_from_file_location("verifier_main", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    with TestClient(m.app) as c:
        card = c.get("/.well-known/agent-card.json").json()
    assert card["name"] == "verifier" and "근거" in card["description"]
    assert card["supportedInterfaces"][0]["url"].startswith("https://techblog-verifier-abc-uc.a.run.app")


def test_search_loop_hard_cap():
    import types
    ctx = types.SimpleNamespace(state={})
    assert limit_searches(None, {"query": "q1"}, ctx) is None
    blocked = limit_searches(None, {"query": "q2"}, ctx)   # 질문당 검색 1회 (MAX_SEARCH_CALLS 기본값)
    assert isinstance(blocked, dict) and "상한" in blocked["error"]
    assert VERIFY_TIMEOUT >= 25.0
