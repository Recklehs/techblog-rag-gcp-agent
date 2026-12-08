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
    monkeypatch.setenv("USD_KRW", "1000")
    e = cost.estimate_eval({"rag": (["a" * 500], {"rerank": False}), "rag|rank": (["b" * 500, "c" * 1000], {"rerank": True})})
    assert e["사용량"] == "검색 3회, 재정렬 2회"
    assert e["usd"] == pytest.approx(2.0 + 2.0) and e["krw"] == pytest.approx(4000) and e["단가 확인"]


def test_confirm_requires_yes(capsys):
    e = {"단계": "x", "사용량": "y", "usd": 1.0, "krw": 1450.0, "단가 확인": False, "빠진 항목": "z"}
    with pytest.raises(SystemExit):
        cost.confirm(e, yes=False)
    assert "단가 미확인" in capsys.readouterr().out
    cost.confirm(e, yes=True)


def test_estimate_import_counts_chars(tmp_path, monkeypatch):
    monkeypatch.setenv("PRICE_EMBED_PER_1K_CHARS_USD", "0.5")
    (tmp_path / "v1").mkdir()
    (tmp_path / "v1" / "a.txt").write_text("가" * 2000)
    assert cost.estimate_import(tmp_path, ["v1"])["usd"] == pytest.approx(1.0)


def test_spend_cap_bodies_follow_api_rules():
    bodies = [caps.cap_body("techblog-rag-agent", *c) for c in caps.CAPS]
    assert [b["amount"]["specifiedAmount"]["units"] for b in bodies] == ["10000", "3000"]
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
    assert sum(c[2] for c in caps.CAPS) <= 13_000
