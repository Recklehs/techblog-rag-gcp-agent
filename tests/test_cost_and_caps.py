import importlib.util
from pathlib import Path

import pytest

from ingest import cost

spec = importlib.util.spec_from_file_location("spend_caps", Path(__file__).resolve().parents[1] / "scripts" / "spend_caps.py")
caps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(caps)


def test_estimate_eval_counts_only_todo(monkeypatch):
    monkeypatch.setenv("PRICE_EMBED_PER_1K_CHARS_USD", "1")
    monkeypatch.setenv("PRICE_RANK_PER_1K_QUERIES_USD", "1000")
    monkeypatch.setenv("PRICE_VS_READ_PER_100K_USD", "100000")   # 읽기 1건 = $1
    monkeypatch.setenv("USD_KRW", "1000")
    e = cost.estimate_eval({"rag": (["a" * 500], {"rerank": False}), "rag|rank": (["b" * 500, "c" * 1000], {"rerank": True})},
                           n_objects=1000)
    assert e["사용량"].startswith("검색 3회") and "재정렬 2회" in e["사용량"]
    assert e["items"]["질문 임베딩"] == pytest.approx(2.0)
    assert e["items"]["랭킹 API"] == pytest.approx(2.0)
    assert e["items"]["벡터 DB 읽기(KNN)"] == pytest.approx(3 * (1000 / 100 + 50))   # 객체 100개당 1건 + 반환 50건
    assert e["krw"] == pytest.approx(e["usd"] * 1000)


def test_confirm_requires_yes(capsys):
    e = {"단계": "x", "사용량": "y", "items": {"a": 1.0}, "usd": 1.0, "krw": 1450.0}
    with pytest.raises(SystemExit):
        cost.confirm(e, yes=False)
    assert "합계 약 $1.00" in capsys.readouterr().out
    cost.confirm(e, yes=True)


def test_estimate_import_items(tmp_path, monkeypatch):
    for k in list(cost.DEFAULTS):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "v1_00").mkdir()
    (tmp_path / "v1_00" / "a.txt").write_text("a" * 1_673_000)
    e = cost.estimate_import(tmp_path, ["v1_00"], overlap=0)
    assert "청크 약 1,000개" in e["사용량"]
    assert e["items"]["임베딩"] == pytest.approx(1673 * 0.000025)
    assert e["items"]["벡터 DB 쓰기"] == pytest.approx(1000 / 1e5 * 0.18)
    assert set(e["items"]) == {"임베딩", "벡터 DB 쓰기", "청크 수 세기(스캔) 2회", "저장 1개월"}

    e_ov = cost.estimate_import(tmp_path, ["v1_00"], overlap=50, chunk_size=512)
    assert e_ov["items"]["임베딩"] > e["items"]["임베딩"]
    assert e_ov["items"]["벡터 DB 쓰기"] > e["items"]["벡터 DB 쓰기"]


def test_spend_cap_bodies_follow_api_rules(monkeypatch):
    monkeypatch.delenv("CAP_AIPLATFORM_KRW", raising=False)
    monkeypatch.delenv("CAP_RUN_KRW", raising=False)
    bodies = [caps.cap_body("techblog-rag-agent", *c) for c in caps.default_caps()]
    assert [b["amount"]["specifiedAmount"]["units"] for b in bodies] == ["9000", "1500"]
    assert [b["budgetFilter"]["services"] for b in bodies] == [["services/C7E2-9256-1C43"], ["services/152E-C115-5142"]]
    for b in bodies:
        f = b["budgetFilter"]
        assert f["projects"] == ["projects/techblog-rag-agent"] and len(f["services"]) == 1
        assert f["creditTypesTreatment"] == "EXCLUDE_ALL_CREDITS" and f["calendarPeriod"] == "MONTH"
        assert [r["thresholdPercent"] for r in b["thresholdRules"]] == [0.5, 0.8, 1.0]
        assert {r["spendBasis"] for r in b["thresholdRules"]} == {"CURRENT_SPEND"}
        assert b["notificationsRule"] == {"enableProjectLevelRecipients": True}
        assert b["spendCap"] == {"inputState": "CONFIGURED"}
        assert b["amount"]["specifiedAmount"]["currencyCode"] == "KRW"
    assert sum(c[2] for c in caps.default_caps()) <= 11_000
