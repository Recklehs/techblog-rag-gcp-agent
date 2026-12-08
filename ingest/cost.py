"""비용 큰 단계 앞의 예상 비용과 확인 (D-G09). 클라우드를 부르지 않는다.

크레딧이 월 약 ₩13,436 뿐이고 넘으면 카드로 청구되므로, 임베딩 적재(rag_setup import)와 eval 전체 실행(run_eval) 은
예상치를 먼저 출력하고 --yes 가 없으면 아무것도 호출하지 않고 끝낸다.

단가는 환경변수(config.env)로 바꾼다. **기본값은 2026-12-08 에 가격 페이지(자바스크립트 렌더링)를 읽지 못해 확인하지 못한 값이다.**
콘솔 가격표나 Cloud Billing Catalog 로 확인한 뒤 config.env 에 넣을 것. 사용량(문자 수, 요청 수)은 정확히 센다.
  PRICE_EMBED_PER_1K_CHARS_USD  text-multilingual-embedding-002 입력 1,000자당 (기본 0.000025, 미확인)
  PRICE_RANK_PER_1K_QUERIES_USD 랭킹 API 1,000요청당 (기본 1.0, 미확인)
  USD_KRW                       환율 (기본 1450)
Vector Search 2.0 저장·KNN 스캔·aggregate 단가는 문서에서 찾지 못해 계산에 넣지 않는다(예상치는 하한).
"""
import os
import sys
from pathlib import Path


def _f(name: str, default: float) -> tuple[float, bool]:
    v = os.environ.get(name)
    return (float(v), True) if v else (default, False)


def prices() -> dict:
    embed, e_ok = _f("PRICE_EMBED_PER_1K_CHARS_USD", 0.000025)
    rank, r_ok = _f("PRICE_RANK_PER_1K_QUERIES_USD", 1.0)
    fx, _ = _f("USD_KRW", 1450.0)
    return {"embed": embed, "rank": rank, "fx": fx, "confirmed": e_ok and r_ok}


def docs_chars(docs_dir: Path, parts) -> int:
    return sum(len(f.read_text(encoding="utf-8")) for part in parts for f in (docs_dir / part).glob("*.txt"))


def estimate_import(docs_dir: Path, parts) -> dict:
    p = prices()
    chars = docs_chars(docs_dir, parts)
    if chars == 0:
        sys.exit(f"{docs_dir} 에 파일이 없다 (make prepare 먼저)")
    usd = chars / 1000 * p["embed"]
    return {"단계": f"임베딩 적재 ({', '.join(parts)})", "사용량": f"문서 {chars:,}자 임베딩 1회",
            "usd": usd, "krw": usd * p["fx"], "단가 확인": p["confirmed"],
            "빠진 항목": "Vector Search 2.0 저장·쓰기, 청크 수 세기(aggregate 스캔)"}


def estimate_eval(todo: dict[str, tuple[list[str], dict]]) -> dict:
    """todo: {설정 이름: (아직 안 한 질문들, 설정)}. 검색마다 질문 임베딩 1회, 재정렬 켠 설정은 랭킹 1요청."""
    p = prices()
    n_search = sum(len(qs) for qs, _ in todo.values())
    n_rank = sum(len(qs) for qs, c in todo.values() if c.get("rerank"))
    qchars = sum(len(q) for qs, _ in todo.values() for q in qs)
    usd = qchars / 1000 * p["embed"] + n_rank / 1000 * p["rank"]
    return {"단계": f"평가 검색 ({', '.join(todo)})", "사용량": f"검색 {n_search}회, 재정렬 {n_rank}회",
            "usd": usd, "krw": usd * p["fx"], "단가 확인": p["confirmed"],
            "빠진 항목": "Vector Search 2.0 KNN 스캔(검색마다 컬렉션 전체)"}


def confirm(est: dict, yes: bool):
    """예상치를 출력하고, --yes 가 없으면 종료한다."""
    print(f"[예상 비용] {est['단계']}: {est['사용량']}")
    print(f"  약 ${est['usd']:.2f} (약 ₩{est['krw']:,.0f})"
          + ("" if est["단가 확인"] else "  ※ 단가 미확인 기본값 (config.env 의 PRICE_* 로 고칠 것)"))
    print(f"  계산에 없는 항목: {est['빠진 항목']} -> 실제는 이보다 크다. 월 크레딧 약 ₩13,436, 예산 알림 ₩13,000")
    if not yes:
        sys.exit("확인 후 --yes 를 붙여 다시 실행 (make ... YES=--yes)")
