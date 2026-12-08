"""eval/metrics.py 가 기존 pooled_eval.py 와 같은 값을 내는지: 기존 결과 파일의 숫자를 다시 만든다.
기준: experiments/2026-11-29_doc2query/results_v4_4_consensus(_high).csv (all 그룹)."""
import json

import pytest

from eval import compare
from eval.metrics import load_grades, ndcg, per_question

needs_data = pytest.mark.skipif(not compare.BASE_RUNS.exists(), reason="techblog-rag 데이터 없음")


def test_ndcg_basic():
    assert ndcg([2, 1, 0], [2, 1, 0]) == pytest.approx(1.0)
    assert ndcg([0, 0], [0, 0]) is None
    q = per_question(["x", "y", "z"], {"y": 2, "w": 2})
    assert q["mrr@10_high"] == 0.5 and q["r@10_high"] == 0.5


@needs_data
@pytest.mark.parametrize("qv,expected", [("low", {"orig|rr": (0.7403, 0.8638), "d2q_w0.5|rr": (0.7574, 0.8879)}),
                                         ("high", {"orig|rr": (0.7464, 0.9155), "d2q_w0.5|rr": (0.7651, 0.9276)})])
def test_reproduces_existing_results(qv, expected):
    Q = [json.loads(l) for l in (compare.DATA / "eval_questions_v4.jsonl").open() if l.strip()]
    seeds = {s["post_id"]: s for s in json.load(compare.SEEDS.open())}
    runs = {k: v for k, v in compare.load_runs(compare.BASE_RUNS).items() if k in compare.BASELINES}
    df = compare.score_table(runs, Q, seeds, load_grades(compare.QRELS[qv]))
    for run, (nd, p5) in expected.items():
        r = df[(df.run == run) & (df.group == "all")].iloc[0]
        assert r["ndcg@10"] == pytest.approx(nd, abs=1e-4)
        assert r["p@5_rel"] == pytest.approx(p5, abs=1e-4)
        assert r["judged@10"] == 1.0
    d = df[(df.run == "d2q_w0.5|rr") & (df.group == "all")].iloc[0]
    assert (d.ndcg_diff, d.ndcg_diff_lo, d.ndcg_diff_hi) == pytest.approx((0.0171, 0.0059, 0.0287) if qv == "low" else (0.0187, 0.0089, 0.0287), abs=1e-4)


@needs_data
def test_compare_end_to_end_with_fake_rag_runs(tmp_path, monkeypatch):
    """RAG Engine 결과 대신 기준선을 복사하고 한 질문에 등급 없는 글을 넣어, 표·미판정 쌍·채점 묶음이 맞게 나오는지."""
    base = json.load(compare.BASE_RUNS.open())["runs"]["orig|rr"]
    fake = json.loads(json.dumps(base))
    posts_v1 = json.loads(open(compare.DATA / "posts.jsonl").readline())["id"]
    graded = load_grades(compare.QRELS["low"])
    assert posts_v1 not in graded.get(0, {})
    fake["0"]["posts"][9] = posts_v1
    fake["0"]["best"] = {posts_v1: "청크"}
    runs = tmp_path / "runs.json"
    runs.write_text(json.dumps({"runs": {"rag": fake}}))
    monkeypatch.setattr(compare, "OUT", tmp_path / "out")
    monkeypatch.setattr("sys.argv", ["compare", "--runs", str(runs)])
    compare.main()
    out = tmp_path / "out"
    pairs = [json.loads(l) for l in (out / "unjudged_pairs.jsonl").open()]
    assert pairs == [{"q_id": 0, "post_id": posts_v1, "first_seen_in": "rag"}]
    batch = [json.loads(l) for l in (out / "grading" / "batch_00.jsonl").open()]
    assert list(batch[0]) == ["q_id", "q", "post_id", "company", "title", "best_chunk", "post_head"]
    import pandas as pd
    df = pd.read_csv(out / "compare_v4_4_low.csv")
    r = df[(df.run == "rag") & (df.group == "all")].iloc[0]
    assert r["judged@10"] == pytest.approx(1 - 1 / 1160, abs=1e-4)
    assert (out / "compare_v4_4.md").read_text().startswith("# RAG Engine")


@needs_data
def test_chunk_reference_has_256_and_512():
    lines = compare.chunk_reference()
    text = "\n".join(lines)
    assert "| s512o0: " in text and "| s256o0_nohdr: " in text
    assert "0.796 (0.771~0.820)" in text      # s256o0_nohdr low (D-008)
    assert "0.781 (0.755~0.806)" in text      # s512o0 low
