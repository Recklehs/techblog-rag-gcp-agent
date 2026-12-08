"""채점 함수. techblog-rag/pooled_eval.py 의 ndcg, bootstrap_ci, per_question, load_grades(qrels 파일 부분)를 그대로 옮겼다.
원본을 import 하지 않은 이유: pooled_eval -> embed 가 torch·sentence-transformers 를 불러온다.
계산이 같은지는 tests/test_metrics.py 가 확인한다(기존 결과 0.7403 / 0.7574 재현).
"""
import json
from pathlib import Path

import numpy as np

TOP = 10


def load_grades(qrels_file) -> dict[int, dict[str, int]]:
    """{q_id: {post_id: grade}}. 교차 채점 합의 파일은 final_grade 를 쓴다 (D-009)."""
    grades = {}
    for line in Path(qrels_file).open():
        if line.strip():
            d = json.loads(line)
            g = d["final_grade"] if "final_grade" in d else d["grade"]
            grades.setdefault(int(d["q_id"]), {})[d["post_id"]] = int(g)
    return grades


def ndcg(grades_ranked, all_grades, k=TOP):
    gain = lambda g: (2 ** g) - 1  # noqa: E731
    dcg = sum(gain(g) / np.log2(r + 2) for r, g in enumerate(grades_ranked[:k]))
    ideal = sorted(all_grades, reverse=True)[:k]
    idcg = sum(gain(g) / np.log2(r + 2) for r, g in enumerate(ideal))
    return dcg / idcg if idcg > 0 else None


def bootstrap_ci(values, n_boot=10000, seed=0, alpha=0.05):
    """질문 단위 재표집 평균의 95% 신뢰구간. 반환: (평균, 하한, 상한)"""
    v = np.asarray([x for x in values if x is not None], dtype=float)
    rng = np.random.default_rng(seed)
    means = v[rng.integers(0, len(v), size=(n_boot, len(v)))].mean(axis=1)
    return float(v.mean()), float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))


def per_question(ranked, qrel):
    g = [qrel.get(p, 0) for p in ranked]              # 등급 없는 글은 0
    n2 = sum(1 for v in qrel.values() if v == 2)
    first2 = next((r + 1 for r, v in enumerate(g) if v == 2), 0)
    return {"ndcg@10": ndcg(g, list(qrel.values())),
            "p@5_rel": sum(v >= 1 for v in g[:5]) / 5,
            "p@5_high": sum(v == 2 for v in g[:5]) / 5,
            "r@10_high": (sum(v == 2 for v in g) / n2) if n2 else None,
            "mrr@10_high": 1 / first2 if first2 else 0.0}


def judged_at10(ranked, qrel) -> float:
    """상위 10개 중 등급이 매겨진 글 비율. 낮으면 '등급 없음 = 0점' 때문에 점수가 과소평가된다."""
    top = ranked[:TOP]
    return sum(p in qrel for p in top) / len(top) if top else 0.0
