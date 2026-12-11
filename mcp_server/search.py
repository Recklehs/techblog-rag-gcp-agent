"""RAG Engine 검색 + 글 단위 묶기. MCP 서버와 eval 이 같이 쓴다.

기준선(techblog-rag evaluate.py)과 같은 방식: 상위 청크를 글로 묶고, 같은 글의 청크는 가장 앞(가장 관련 높은) 것 하나만 남긴다.
RAG Engine 응답의 contexts 는 관련도 순서로 온다고 보고 그 순서를 그대로 쓴다(score 는 벡터 거리 또는 재정렬 점수라
의미가 설정마다 달라서 정렬에 쓰지 않는다). 순서 가정은 eval 첫 실행 때 score 단조성으로 확인한다(check_order).
"""
import json
import os
import re
from functools import lru_cache
from pathlib import Path

CHUNK_K = 50          # 1단계 청크 수 (기준선 리랭커 깊이 50 과 맞춤)
EXCERPT_CHARS = 1500   # 답변 에이전트 근거 + 검증 에이전트 판정 재료 (D-G11). 512토큰 청크 끝부분 잘림 방지
EXCERPT_CHUNKS = int(os.environ.get("EXCERPT_CHUNKS", "3"))   # 글마다 발췌로 넘기는 청크 수. 사례의 상황·한 일·결과를 쓸 재료 (1 이면 예전 동작)
META_PATH = Path(os.environ.get("POSTS_META", Path(__file__).with_name("posts_meta.json")))
_PID = re.compile(r"/([0-9a-f]{16})\.txt$")


def post_id_from_uri(uri: str) -> str | None:
    """gs://bucket/docs/v1/53bb6e6b94d9d9f8.txt -> 53bb6e6b94d9d9f8"""
    m = _PID.search(uri or "")
    return m.group(1) if m else None


def group_by_post(contexts, k: int, chunks_per_post: int = 1) -> list[dict]:
    """contexts: [{source_uri, text, score}] (관련도 순). 상위 k 글. chunk = 글의 첫(가장 관련 높은) 청크,
    chunks = 같은 글의 청크를 관련도 순으로 최대 chunks_per_post 개(추가 검색 없이 받은 contexts 안에서만)."""
    out, by_pid = [], {}
    for c in contexts:
        pid = post_id_from_uri(c["source_uri"])
        if pid is None:
            continue
        if pid in by_pid:
            if len(by_pid[pid]["chunks"]) < chunks_per_post:
                by_pid[pid]["chunks"].append(c["text"])
        elif len(out) < k:
            by_pid[pid] = {"post_id": pid, "chunk": c["text"], "chunks": [c["text"]], "score": c.get("score")}
            out.append(by_pid[pid])
    return out


def check_order(contexts) -> str:
    """score 가 순서대로 증가/감소하는지. 'asc'(거리), 'desc'(유사도/재정렬), 'mixed'(순서 가정 재검토)."""
    s = [c.get("score") for c in contexts if c.get("score") is not None]
    if len(s) < 2:
        return "n/a"
    if all(a <= b for a, b in zip(s, s[1:])):
        return "asc"
    if all(a >= b for a, b in zip(s, s[1:])):
        return "desc"
    return "mixed"


@lru_cache(maxsize=1)
def posts_meta() -> dict:
    return json.loads(META_PATH.read_text(encoding="utf-8"))


def retrieve_contexts(query: str, chunk_k: int = CHUNK_K, rerank: bool = False) -> list[dict]:
    """RAG Engine retrieval_query. 환경변수 RAG_CORPUS, PROJECT_ID, REGION 필요."""
    import agentplatform
    from agentplatform import rag
    _init_once(agentplatform)
    ranking = None
    if rerank:
        ranking = rag.Ranking(rank_service=rag.RankService(
            model_name=os.environ.get("RANKER_MODEL", "semantic-ranker-default@latest")))
    resp = rag.retrieval_query(
        text=query,
        rag_resources=[rag.RagResource(rag_corpus=os.environ["RAG_CORPUS"])],
        rag_retrieval_config=rag.RagRetrievalConfig(top_k=chunk_k, ranking=ranking),
    )
    return [{"source_uri": c.source_uri, "text": c.text, "score": c.score} for c in resp.contexts.contexts]


_inited = False


def _init_once(agentplatform):
    global _inited
    if not _inited:
        agentplatform.init(project=os.environ["PROJECT_ID"], location=os.environ.get("REGION", "us-central1"))
        _inited = True


def search_posts(query: str, top_k: int = 5, rerank: bool | None = None, chunk_k: int = CHUNK_K) -> list[dict]:
    """질문 -> 상위 top_k 글 [{post_id, company, title, url, lang, excerpt}]. excerpt 는 청크 최대 EXCERPT_CHUNKS 개를 " [...] " 로 이은 것."""
    if rerank is None:
        rerank = os.environ.get("RERANK", "0") == "1"
    meta = posts_meta()
    out = []
    for p in group_by_post(retrieve_contexts(query, chunk_k=chunk_k, rerank=rerank), k=top_k, chunks_per_post=EXCERPT_CHUNKS):
        m = meta.get(p["post_id"], {})
        out.append({"post_id": p["post_id"], "company": m.get("company", ""), "title": m.get("title", ""),
                    "url": m.get("url", ""), "lang": m.get("lang", ""),
                    "excerpt": " [...] ".join(" ".join(c.split())[:EXCERPT_CHARS] for c in p["chunks"])})
    return out
