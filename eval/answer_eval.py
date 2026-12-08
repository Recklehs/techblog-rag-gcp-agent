"""답변 품질 평가 (D-G11): 평가 질문 116개 중 고정 시드로 20개를 골라 답변 에이전트를 돌리고,
운영과 같은 근거 검증 에이전트(A2A)의 문장별 판정으로 점수를 낸다. 검색 평가(run_eval)와 별개.

부르는 곳: 답변 에이전트 서비스의 ADK API (/run). 운영 화면과 같은 경로(web.run_agent)를 그대로 쓴다.
  AGENT_URL=https://techblog-agent-....run.app (비공개면 로컬 ADC 로 ID 토큰을 받는다) 또는 로컬 http://127.0.0.1:8000
지표 (질문별 값을 평균):
  근거 일치율      링크를 단 문장 중 supported 비율
  근거 없는 문장   전체 문장 중 insufficient 비율
  링크 오류율      링크를 단 문장 중 link_not_in_results 비율 (코드가 직접 확인)
  적합도           검증 에이전트의 relevance 0~2
  정답 글 인용률   질문을 만든 글(post_id)이 최종 답의 출처에 있는 비율
  검증 실패        검증 에이전트가 응답하지 않은 질문 수
출력: eval/out/answer_eval.json (질문마다 저장, 이어하기), eval/out/answer_eval.md
사용법  uv run python -m eval.answer_eval [--n 20] [--yes]   (--yes 없으면 예상 비용만)
"""
import argparse
import asyncio
import json
import random
import re
import sys
from pathlib import Path
from statistics import mean

from eval.run_eval import load_questions

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "eval" / "out" / "answer_eval.json"
SEED = 20261208
URL_RE = re.compile(r"https?://")


def sample(Q: list[dict], n: int) -> list[int]:
    return sorted(random.Random(SEED).sample(range(len(Q)), n))


def score(res: dict, gold_url: str | None) -> dict:
    rows = res.get("sentences") or []
    claims = [r for r in rows if URL_RE.search(r["text"])]
    frac = lambda xs, v: (sum(r["verdict"] == v for r in xs) / len(xs)) if xs else None
    return {"verified": bool(res.get("verified")),
            "supported": frac(claims, "supported") if res.get("verified") else None,
            "insufficient": frac(rows, "insufficient") if res.get("verified") else None,
            "link_error": frac(claims, "link_not_in_results"),
            "relevance": res.get("relevance"),
            "gold_cited": any(s.get("url") == gold_url for s in res.get("sources") or []) if gold_url else None,
            "n_sentences": len(rows), "n_claims": len(claims)}


def summarize(scores: list[dict]) -> dict:
    avg = lambda k: (lambda xs: round(mean(xs), 3) if xs else None)([s[k] for s in scores if s[k] is not None])
    return {"n": len(scores), "근거 일치율": avg("supported"), "근거 없는 문장": avg("insufficient"),
            "링크 오류율": avg("link_error"), "적합도(0~2)": avg("relevance"), "정답 글 인용률": avg("gold_cited"),
            "검증 실패": sum(not s["verified"] for s in scores)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    Q = load_questions()
    idx = sample(Q, a.n)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = json.loads(OUT.read_text()) if OUT.exists() else {}
    todo = [i for i in idx if str(i) not in done]
    from ingest.cost import confirm, estimate_answer_eval
    confirm(estimate_answer_eval([Q[i]["q"] for i in todo]), a.yes)

    sys.path.insert(0, str(ROOT / "web"))
    from web import run_agent   # 운영 화면과 같은 호출 (AGENT_URL, ID 토큰, 세션 정리)
    for i in todo:
        try:
            res = asyncio.run(run_agent(Q[i]["q"], f"eval{i}"))
        except Exception as e:
            print(f"#{i} 실패: {e!r}")
            continue
        gold = Q[i].get("url") or (json.loads((ROOT / "mcp_server" / "posts_meta.json").read_text())
                                   .get(Q[i]["post_id"], {}).get("url"))
        done[str(i)] = {"q": Q[i]["q"], "result": res, "score": score(res, gold)}
        OUT.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"#{i} {done[str(i)]['score']}")
    summ = summarize([done[str(i)]["score"] for i in idx if str(i) in done])
    md = ["# 답변 품질 평가 (근거 검증 에이전트 판정)", "", f"질문 {summ['n']}개 (116개 중 시드 {SEED} 표본)", "",
          "| 지표 | 값 |", "|---|---|", *[f"| {k} | {v} |" for k, v in summ.items() if k != "n"]]
    (OUT.parent / "answer_eval.md").write_text("\n".join(md) + "\n")
    print(json.dumps(summ, ensure_ascii=False))


if __name__ == "__main__":
    main()
