"""MCP 서버: search_techblog 도구 하나. streamable HTTP (경로 /mcp), Cloud Run 에서 PORT 로 듣는다.

인증은 Cloud Run IAM 이 맡는다(--no-allow-unauthenticated, 에이전트 서비스 계정만 invoker). 앱 안에서는 따로 검사하지 않는다.
상태 없는(stateless) JSON 응답 모드: Cloud Run 인스턴스가 여러 개여도 세션이 깨지지 않게.
mcp 2.x 에서 FastMCP 는 MCPServer 로 이름이 바뀌었다(mcp.server.mcpserver).

로컬 실행  PROJECT_ID=... RAG_CORPUS=... uv run python -m mcp_server.server   (http://127.0.0.1:8080/mcp)
"""
import os

from mcp.server.mcpserver import MCPServer

from mcp_server.search import search_posts

MAX_TOP_K = 5   # 모델이 크게 줘도 여기서 자른다. 3편으로 줄이면 사례가 3→2개로 줄고 비용은 15%만 줄었다(실측 2026-12-11)

mcp = MCPServer(
    name="techblog-search",
    instructions="국내외 기업 기술 블로그 9,384개 글(한국어·영어)에서 질문과 비슷한 문제를 다룬 글을 찾는다.",
)


@mcp.tool(
    name="search_techblog",
    description=(
        "기업 기술 블로그 글 검색. query 는 한국어 검색어, query_en 은 같은 내용을 영어로 쓴 검색어. "
        "글의 73%가 영어라서 둘 다 줘야 영어 글이 함께 나온다. 두 검색 결과를 합쳐 돌려준다. "
        "결과: 관련도 순 글 목록(최대 5편) [{post_id, company, title, url, lang, excerpt}]. excerpt 는 그 글에서 질문과 가장 맞는 부분 발췌(여러 부분이면 [...] 로 구분)."
    ),
)
def search_techblog(query: str, query_en: str = "", top_k: int = MAX_TOP_K) -> list[dict]:
    k = max(1, min(int(top_k), MAX_TOP_K))
    qs = list(dict.fromkeys(q.strip()[:2000] for q in (query, query_en) if q.strip()))   # 빈 것·같은 것은 한 번만
    return merge([search_posts(q, top_k=k) for q in qs], k)


def merge(results: list[list[dict]], k: int) -> list[dict]:
    """검색어별 결과를 순위대로 번갈아 뽑아 상위 k 글(같은 글은 한 번). 한국어 질문만으로는 영어 글이 안 올라와서(실측 2026-12-11) 언어별로 따로 찾고 합친다.
    ponytail: 단순 번갈아 뽑기라 한쪽 언어 결과가 질문과 안 맞아도 자리를 차지한다. 문제가 되면 합친 뒤 재정렬 한 번."""
    out, seen = [], set()
    for rank in range(k):
        for r in results:
            if rank < len(r) and r[rank]["post_id"] not in seen and len(out) < k:
                seen.add(r[rank]["post_id"])
                out.append(r[rank])
    return out


def app():
    # host 를 127.0.0.1 로 주면 DNS 재바인딩 보호가 켜져 localhost 외 Host(*.run.app)를 막는다. Cloud Run 앞단이 IAM 으로 막으므로 끈다.
    return mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")))
