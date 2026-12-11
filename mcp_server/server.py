"""MCP 서버: search_techblog 도구 하나. streamable HTTP (경로 /mcp), Cloud Run 에서 PORT 로 듣는다.

인증은 Cloud Run IAM 이 맡는다(--no-allow-unauthenticated, 에이전트 서비스 계정만 invoker). 앱 안에서는 따로 검사하지 않는다.
상태 없는(stateless) JSON 응답 모드: Cloud Run 인스턴스가 여러 개여도 세션이 깨지지 않게.
mcp 2.x 에서 FastMCP 는 MCPServer 로 이름이 바뀌었다(mcp.server.mcpserver).

로컬 실행  PROJECT_ID=... RAG_CORPUS=... uv run python -m mcp_server.server   (http://127.0.0.1:8080/mcp)
"""
import os

from mcp.server.mcpserver import MCPServer

from mcp_server.search import search_posts

MAX_TOP_K = 3   # 답이 사례를 최대 3개만 쓴다. 더 넘기면 초안·검증 모델 입력 비용만 는다(실측 2026-12-11). 모델이 크게 줘도 여기서 자른다

mcp = MCPServer(
    name="techblog-search",
    instructions="국내외 기업 기술 블로그 9,384개 글(한국어·영어)에서 질문과 비슷한 문제를 다룬 글을 찾는다.",
)


@mcp.tool(
    name="search_techblog",
    description=(
        "기업 기술 블로그 글 검색. query 는 한국어나 영어 자연어 질문(교차 언어 검색 가능). "
        "결과: 관련도 순 글 목록(최대 3편) [{post_id, company, title, url, lang, excerpt}]. excerpt 는 그 글에서 질문과 가장 맞는 부분 발췌(여러 부분이면 [...] 로 구분)."
    ),
)
def search_techblog(query: str, top_k: int = MAX_TOP_K) -> list[dict]:
    query = query.strip()
    if not query:
        return []
    return search_posts(query[:2000], top_k=max(1, min(int(top_k), MAX_TOP_K)))


def app():
    # host 를 127.0.0.1 로 주면 DNS 재바인딩 보호가 켜져 localhost 외 Host(*.run.app)를 막는다. Cloud Run 앞단이 IAM 으로 막으므로 끈다.
    return mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")))
