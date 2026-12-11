"""RAG Engine 으로 평가 질문 116개를 검색한다 (클라우드 호출, 질문당 1~2회 retrieval).

설정 두 개 (D-G06):
  rag            : 상위 50청크 -> 글 단위로 묶어 상위 10
  rag|rank       : 같은 50청크를 Vertex 랭킹 API(semantic-ranker-default@latest)로 다시 정렬 -> 글 단위 상위 10
출력: eval/out/runs_ragengine.json  (기존 experiments/2026-11-29_doc2query/runs.json 과 같은 형식
      {"configs": {...}, "runs": {name: {q_index: {"posts": [...10], "best": {post_id: 가장 잘 맞는 청크}}}}})
      이미 있는 질문은 건너뛴다(중간에 끊겨도 다시 실행하면 이어서).
      score 순서 확인(check_order) 결과도 같이 남긴다: 'mixed' 가 나오면 search.py 의 순서 가정을 다시 본다.

사용법  uv run python -m eval.run_eval [--configs rag rag|rank] [--limit 3] [--yes]   (--yes 없으면 예상 비용만)
"""
import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

from mcp_server.search import CHUNK_K, check_order, group_by_post, retrieve_contexts

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("TECHBLOG_DATA", ROOT.parent / "data"))
OUT = ROOT / "eval" / "out" / "runs_ragengine.json"
CONFIGS = {"rag": {"rerank": False}, "rag|rank": {"rerank": True}}


def load_questions():
    return [json.loads(l) for l in (DATA / "eval_questions_v4.jsonl").open() if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="+", default=list(CONFIGS), choices=list(CONFIGS))
    ap.add_argument("--limit", type=int, default=None, help="앞에서 N 문항만 (시험용)")
    ap.add_argument("--yes", action="store_true", help="예상 비용을 보고 실행 (없으면 예상치만 출력)")
    a = ap.parse_args()
    Q = load_questions()[: a.limit]
    assert a.limit or len(Q) == 116, len(Q)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    res = json.loads(OUT.read_text()) if OUT.exists() else {"configs": {}, "runs": {}, "order": {}}
    from ingest.cost import confirm, estimate_eval
    confirm(estimate_eval({n: ([q["q"] for i, q in enumerate(Q) if str(i) not in res["runs"].get(n, {})], CONFIGS[n])
                           for n in a.configs}), a.yes)   # 남은 질문만 센다. --yes 없으면 여기서 끝
    for name in a.configs:
        res["configs"][name] = {**CONFIGS[name], "chunk_k": CHUNK_K, "corpus": os.environ.get("RAG_CORPUS"),
                                "ranker": os.environ.get("RANKER_MODEL", "semantic-ranker-default@latest") if CONFIGS[name]["rerank"] else None}
        run, order = res["runs"].setdefault(name, {}), Counter(res["order"].get(name, {}))
        t = time.time()
        for i, q in enumerate(Q):
            if str(i) in run:
                continue
            for attempt in range(1, 5):
                try:
                    ctx = retrieve_contexts(q["q"], chunk_k=CHUNK_K, rerank=CONFIGS[name]["rerank"])
                    break
                except Exception as e:
                    if attempt == 4:
                        raise
                    wait = 5 * attempt
                    print(f"[{name}] #{i} 시도 {attempt}/4 오류({type(e).__name__}), {wait}초 뒤 재시도", flush=True)
                    time.sleep(wait)
            order[check_order(ctx)] += 1
            posts = group_by_post(ctx, k=10)
            run[str(i)] = {"posts": [p["post_id"] for p in posts],
                           "best": {p["post_id"]: p["chunk"] for p in posts}, "n_chunks": len(ctx)}
            res["order"][name] = dict(order)
            OUT.write_text(json.dumps(res, ensure_ascii=False))   # 질문마다 저장(이어하기)
        print(f"{name}: {len(run)}문항, score 순서 {dict(order)}, {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
