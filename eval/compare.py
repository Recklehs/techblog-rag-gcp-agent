"""비교표 (로컬, 클라우드 호출 없음). RAG Engine 검색 결과를 기존 기준선과 같은 등급·같은 계산으로 채점한다.

기준선 (experiments/2026-11-29_doc2query/runs.json, qrels v4.4):
  orig|rr      = 자체 dense(Qwen3-Embedding-8B, s256o0_nohdr) + Nemotron 리랭커 @50  -> nDCG@10 0.7403 (low)
  d2q_w0.5|rr  = 위 + doc2query 0.5 결합                                             -> 0.7574 (low)
RAG Engine: eval/out/runs_ragengine.json (run_eval.py 결과)

등급: qrels v4.4 consensus (low = 미합의 쌍을 낮은 등급, high = 높은 등급).
지표: nDCG@10, P@5(1점 이상), R@10·MRR@10(2점 기준), 질문 단위 bootstrap 95% CI, 기준선(orig|rr) 대비 차이의 CI,
      judged@10 = 상위 10 중 등급이 있는 글 비율. 등급 없는 글은 0점이라 judged@10 이 낮으면 RAG Engine 점수는 하한이다.
미판정 쌍: eval/out/grading/batch_XX.jsonl (기존 채점 묶음과 같은 필드: q_id, q, post_id, company, title, best_chunk, post_head)
      -> techblog-rag/cross_grade.py 로 Claude·GPT 교차 채점 후 qrels v4.5 를 만들어 다시 실행한다.

사용법  uv run python -m eval.compare [--runs eval/out/runs_ragengine.json]
"""
import argparse
import json
import os
import random
from pathlib import Path

import pandas as pd

from eval.metrics import bootstrap_ci, judged_at10, load_grades, per_question

ROOT = Path(__file__).resolve().parents[1]
TB = Path(os.environ.get("TECHBLOG_ROOT", ROOT.parent))
DATA = TB / "data"
BASE_RUNS = TB / "experiments/2026-11-29_doc2query/runs.json"
SEEDS = TB / "experiments/2026-11-29_eval_v4/seeds.json"
QRELS = {"low": DATA / "qrels_v4_4_consensus.jsonl", "high": DATA / "qrels_v4_4_consensus_high.jsonl"}
BASELINES = ["orig|rr", "d2q_w0.5|rr"]
# 청크 크기 참고(D-G08): 기존 청크 격자 실험. 평가셋 v1 80문항, qrels v3, 말뭉치 v1, 리랭커 없음, Qwen3-8B dense.
CHUNK_GRID = {qv: TB / f"experiments/2026-11-28_chunk_grid/results_v3_consensus{'_high' if qv == 'high' else ''}.csv"
              for qv in ("low", "high")}
CHUNK_TAGS = {"s256o0_nohdr": "256/0 머리말 없음 (자체 확정 설정, D-008)", "s256o0": "256/0 머리말 있음",
              "s512o0_nohdr": "512/0 머리말 없음 (자체 예비안)", "s512o0": "512/0 머리말 있음 (RAG Engine 설정과 가장 비슷)"}
BASE = "orig|rr"
METRICS = ["ndcg@10", "p@5_rel", "r@10_high", "mrr@10_high"]
OUT = ROOT / "eval" / "out"
QUESTIONS_PER_BATCH = 8
CHUNK_CHARS, HEAD_CHARS = 1200, 600

# experiments/2026-11-29_doc2query/eval_aug.py 의 GROUPS 와 같다
GROUPS = {"all": lambda q, s: True,
          "cross_lang": lambda q, s: q["cross_lang"],
          "ko_ko": lambda q, s: q["lang"] == "ko" and not q["cross_lang"],
          "en_question": lambda q, s: q["lang"] == "en",
          "addon_seed": lambda q, s: s is not None and s["part"] == "addon"}


def load_runs(path) -> dict[str, dict[int, list[str]]]:
    return {k: {int(q): v["posts"] for q, v in r.items()} for k, r in json.load(open(path))["runs"].items()}


def score_table(runs, Q, seeds, grades, base=BASE) -> pd.DataFrame:
    per = {n: {qi: per_question(run[qi], grades.get(qi, {})) for qi in run} for n, run in runs.items()}
    rows = []
    for n, run in runs.items():
        for gn, f in GROUPS.items():
            idx = [i for i in range(len(Q)) if f(Q[i], seeds.get(Q[i]["post_id"]) if i >= 80 else None)]
            row = {"run": n, "group": gn, "n": len(idx)}
            for m in METRICS:
                v, lo, hi = bootstrap_ci([per[n][i][m] for i in idx])
                row.update({m: round(v, 4), f"{m}_lo": round(lo, 4), f"{m}_hi": round(hi, 4)})
            d, dlo, dhi = bootstrap_ci([per[n][i]["ndcg@10"] - per[base][i]["ndcg@10"] for i in idx])
            row.update({"ndcg_diff": round(d, 4), "ndcg_diff_lo": round(dlo, 4), "ndcg_diff_hi": round(dhi, 4),
                        "judged@10": round(sum(judged_at10(run[i], grades.get(i, {})) for i in idx) / len(idx), 4),
                        "unjudged_pairs": sum(p not in grades.get(i, {}) for i in idx for p in run[i][:10])})
            rows.append(row)
    return pd.DataFrame(rows)


def unjudged(rag_runs, Q, grades) -> list[tuple[int, str, str]]:
    """(q_id, post_id, 설정 이름) 미판정 쌍, 중복 없이."""
    seen, out = set(), []
    for n, run in rag_runs.items():
        for qi, posts in sorted(run.items()):
            for p in posts[:10]:
                if p not in grades.get(qi, {}) and (qi, p) not in seen:
                    seen.add((qi, p))
                    out.append((qi, p, n))
    return out


def write_batches(pairs, rag_raw, Q, out_dir: Path):
    """기존 채점 묶음 형식. 같은 질문 후보 순서를 섞고(시드 고정), 어느 설정이 몇 위로 가져왔는지는 넣지 않는다(눈가림)."""
    posts = {}
    for f in (DATA / "posts.jsonl", DATA / "posts_addon_merged.jsonl"):
        for line in f.open():
            p = json.loads(line)
            posts[p["id"]] = p
    best = {}
    for run in rag_raw.values():
        for qi, r in run.items():
            for pid, chunk in r.get("best", {}).items():
                best.setdefault((int(qi), pid), chunk)
    byq = {}
    for qi, pid, _ in pairs:
        byq.setdefault(qi, []).append(pid)
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("batch_*.jsonl"):
        f.unlink()
    rng, qids = random.Random(20261208), sorted(byq)
    for b in range(0, len(qids), QUESTIONS_PER_BATCH):
        with (out_dir / f"batch_{b // QUESTIONS_PER_BATCH:02d}.jsonl").open("w") as fh:
            for qi in qids[b:b + QUESTIONS_PER_BATCH]:
                pids = byq[qi][:]
                rng.shuffle(pids)
                for pid in pids:
                    p = posts[pid]
                    fh.write(json.dumps({"q_id": qi, "q": Q[qi]["q"], "post_id": pid, "company": p["company"],
                                         "title": p["title"], "best_chunk": best.get((qi, pid), "")[:CHUNK_CHARS],
                                         "post_head": p["text"][:HEAD_CHARS]}, ensure_ascii=False) + "\n")


def chunk_reference() -> list[str]:
    """기존 격자 실험의 256 vs 512 수치(같은 표의 서로 다른 행). 파일이 없으면 빈 목록."""
    if not all(p.exists() for p in CHUNK_GRID.values()):
        return []
    lines = ["## 참고: 청크 크기 256 vs 512 (기존 청크 격자 실험)", "",
             "평가셋 v1 80문항, qrels v3, 말뭉치 v1, Qwen3-Embedding-8B dense, 리랭커 없음. 위 표와 질문·등급·말뭉치가 달라 직접 비교하지 않는다.", "",
             "| 설정 | nDCG@10 low | nDCG@10 high | P@5 low |", "|---|---|---|---|"]
    lo, hi = (pd.read_csv(CHUNK_GRID[q]) for q in ("low", "high"))
    for tag, desc in CHUNK_TAGS.items():
        a = lo[(lo.tag == tag) & (lo.group == "all")].iloc[0]
        b = hi[(hi.tag == tag) & (hi.group == "all")].iloc[0]
        lines.append(f"| {tag}: {desc} | {a.ndcg10:.3f} ({a.ndcg10_lo:.3f}~{a.ndcg10_hi:.3f}) | "
                     f"{b.ndcg10:.3f} ({b.ndcg10_lo:.3f}~{b.ndcg10_hi:.3f}) | {a.p5_rel:.3f} |")
    return lines + [""]


def to_markdown(tables: dict[str, pd.DataFrame]) -> str:
    lines = ["# RAG Engine vs 자체 파이프라인 (평가셋 v4 116문항, qrels v4.4)", "",
             "차이는 orig|rr(자체 dense + Nemotron 리랭커) 대비, 괄호는 95% bootstrap CI. "
             "judged@10 이 1 보다 낮으면 미판정 글이 0점 처리돼 그 설정의 점수는 하한이다.", ""]
    for qv, df in tables.items():
        lines += [f"## qrels {qv}", "", "| 설정 | nDCG@10 | 차이 | P@5 | R@10 | MRR@10 | judged@10 |", "|---|---|---|---|---|---|---|"]
        for _, r in df[df.group == "all"].iterrows():
            lines.append(f"| {r.run} | {r['ndcg@10']:.3f} ({r['ndcg@10_lo']:.3f}~{r['ndcg@10_hi']:.3f}) | "
                         f"{r.ndcg_diff:+.3f} ({r.ndcg_diff_lo:+.3f}~{r.ndcg_diff_hi:+.3f}) | {r['p@5_rel']:.3f} | "
                         f"{r['r@10_high']:.3f} | {r['mrr@10_high']:.3f} | {r['judged@10']:.2f} |")
        lines += ["", "그룹별 nDCG@10", "", "| 설정 | " + " | ".join(GROUPS) + " |", "|---" * (len(GROUPS) + 1) + "|"]
        for run in df.run.unique():
            d = df[df.run == run].set_index("group")
            lines.append(f"| {run} | " + " | ".join(f"{d.loc[g, 'ndcg@10']:.3f} (n={d.loc[g, 'n']})" for g in GROUPS) + " |")
        lines.append("")
    return "\n".join(lines + chunk_reference())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(OUT / "runs_ragengine.json"))
    a = ap.parse_args()
    Q = [json.loads(l) for l in (DATA / "eval_questions_v4.jsonl").open() if l.strip()]
    seeds = {s["post_id"]: s for s in json.load(SEEDS.open())}
    base = {k: v for k, v in load_runs(BASE_RUNS).items() if k in BASELINES}
    rag_raw = json.load(open(a.runs))["runs"]
    rag = load_runs(a.runs)
    for n, run in rag.items():
        assert len(run) == len(Q), f"{n}: {len(run)}/{len(Q)}문항만 있음 (run_eval 을 끝까지 돌릴 것)"
    runs = {**base, **rag}
    OUT.mkdir(parents=True, exist_ok=True)
    tables = {}
    for qv, path in QRELS.items():
        grades = load_grades(path)
        tables[qv] = df = score_table(runs, Q, seeds, grades)
        df.to_csv(OUT / f"compare_v4_4_{qv}.csv", index=False)
        print(f"[qrels v4.4 {qv}]")
        print(df[df.group == "all"][["run", "ndcg@10", "ndcg_diff", "ndcg_diff_lo", "ndcg_diff_hi", "p@5_rel", "judged@10"]].to_string(index=False))
    (OUT / "compare_v4_4.md").write_text(to_markdown(tables))
    pairs = unjudged(rag, Q, load_grades(QRELS["low"]))
    with (OUT / "unjudged_pairs.jsonl").open("w") as fh:
        for qi, pid, n in pairs:
            fh.write(json.dumps({"q_id": qi, "post_id": pid, "first_seen_in": n}) + "\n")
    write_batches(pairs, rag_raw, Q, OUT / "grading")
    print(f"미판정 쌍 {len(pairs)}개 -> {OUT / 'unjudged_pairs.jsonl'}, 채점 묶음 -> {OUT / 'grading'}")
    print(f"표 -> {OUT / 'compare_v4_4.md'}")


if __name__ == "__main__":
    main()
