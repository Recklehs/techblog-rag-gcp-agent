"""비용 큰 단계 앞의 예상 비용과 확인 (D-G09). 클라우드를 부르지 않는다.

크레딧이 월 약 ₩13,436 뿐이고 넘으면 카드로 청구되므로, 임베딩 적재(rag_setup import)와 eval 전체 실행(run_eval) 은
예상치를 먼저 출력하고 --yes 가 없으면 아무것도 호출하지 않고 끝낸다.

단가 (2026-12-08 가격 페이지에서 확인, 정가 USD). config.env 의 같은 이름 변수로 바꿀 수 있다.
  PRICE_EMBED_PER_1K_CHARS_USD   0.000025  비-Gemini 텍스트 임베딩(text-multilingual-embedding-002) 온라인, 입력 1,000자당
                                           https://cloud.google.com/vertex-ai/generative-ai/pricing
  PRICE_RANK_PER_1K_QUERIES_USD  1.00      랭킹 API 1,000회당 (문서 100개까지가 1회)
                                           https://cloud.google.com/generative-ai-app-builder/pricing
  Agent Retrieval(옛 Vector Search 2.0) 페이로드 DB  https://cloud.google.com/vertex-ai/pricing
  PRICE_VS_STORAGE_GIB_HOUR_USD  0.000410959  저장 GiB·시간당
  PRICE_VS_READ_PER_100K_USD     0.06         읽기 10만 건당. 검색 1회 = 컬렉션 객체 100개당 1건 + 반환 문서 1개당 1건
  PRICE_VS_WRITE_PER_100K_USD    0.18         쓰기·수정·삭제 10만 건당 (문서 1개 = 1건)
  (ANN 인덱스 CU $0.065~$2.30/시간은 쓰지 않으므로 넣지 않는다, D-G08)
  Gemini 3.8 Flash (global 엔드포인트, 2026-12-31 까지)  https://cloud.google.com/vertex-ai/generative-ai/pricing (2026-12-08 확인)
  PRICE_GEMINI_IN_PER_1M_USD     0.75      입력 100만 토큰당. 2027-01-01 부터 1.50. global 이 아닌 리전은 10% 비쌈
  PRICE_GEMINI_OUT_PER_1M_USD    3.75      출력 100만 토큰당. 2027-01-01 부터 7.50
  USD_KRW                        1450      환율
청크 수는 import 전에는 모르므로 기존 512토큰 격자 실험(v1 8,004만 자 -> 47,840청크, 약 1,673자/청크)으로 추정한다.
"""
import os
import sys
from pathlib import Path

DEFAULTS = {
    "PRICE_EMBED_PER_1K_CHARS_USD": 0.000025,
    "PRICE_RANK_PER_1K_QUERIES_USD": 1.00,
    "PRICE_VS_STORAGE_GIB_HOUR_USD": 0.000410959,
    "PRICE_VS_READ_PER_100K_USD": 0.06,
    "PRICE_VS_WRITE_PER_100K_USD": 0.18,
    "PRICE_GEMINI_IN_PER_1M_USD": 0.75,
    "PRICE_GEMINI_OUT_PER_1M_USD": 3.75,
    "USD_KRW": 1450.0,
}
CHARS_PER_CHUNK = 1673          # 512토큰 청크 (Qwen3 토크나이저 기준 추정)
EMBED_DIM = 768                 # text-multilingual-embedding-002
HOURS_PER_MONTH = 730
CHUNK_K = 50                    # 검색 1회 반환 청크 수 (mcp_server.search.CHUNK_K)


def prices() -> dict:
    return {k: float(os.environ.get(k) or v) for k, v in DEFAULTS.items()}


def docs_bytes_chars(docs_dir: Path, parts) -> tuple[int, int]:
    b = c = 0
    for part in parts:
        for f in (docs_dir / part).glob("*.txt"):
            t = f.read_text(encoding="utf-8")
            c += len(t)
            b += len(t.encode("utf-8"))
    return b, c


def est_chunks(chars: int, overlap: int = 0, chunk_size: int = 512) -> int:
    step_ratio = max(0.1, (chunk_size - overlap) / chunk_size)
    return round(chars / (CHARS_PER_CHUNK * step_ratio))


def search_reads(n_objects: int, returned: int = CHUNK_K) -> float:
    """검색 1회 읽기 건수: 컬렉션 객체 100개당 1건 + 반환 문서 1개당 1건 (brute-force KNN)"""
    return n_objects / 100 + returned


def _krw(items: dict[str, float], p) -> dict:
    usd = sum(items.values())
    return {"items": items, "usd": usd, "krw": usd * p["USD_KRW"]}


def estimate_import(docs_dir: Path, parts, overlap: int = 0, chunk_size: int = 512) -> dict:
    p = prices()
    size, chars = docs_bytes_chars(docs_dir, parts)
    if chars == 0:
        sys.exit(f"{docs_dir} 에 파일이 없다 (make prepare 먼저)")
    n = est_chunks(chars, overlap=overlap, chunk_size=chunk_size)
    embed_chars = round(chars * (chunk_size / max(1, chunk_size - overlap)))
    scans = len(parts) + 1
    gib = (size * (embed_chars / chars) + n * EMBED_DIM * 4) / 2**30      # 본문 + float32 벡터 (메타데이터 제외)
    items = {
        "임베딩": embed_chars / 1000 * p["PRICE_EMBED_PER_1K_CHARS_USD"],
        "벡터 DB 쓰기": n / 1e5 * p["PRICE_VS_WRITE_PER_100K_USD"],
        f"청크 수 세기(스캔) {scans}회": scans * search_reads(n, 0) / 1e5 * p["PRICE_VS_READ_PER_100K_USD"],
        "저장 1개월": gib * HOURS_PER_MONTH * p["PRICE_VS_STORAGE_GIB_HOUR_USD"],
    }
    return {"단계": f"임베딩 적재 ({len(parts)}개 배치: {', '.join(parts)})",
            "사용량": f"문서 {chars:,}자(임베딩 약 {embed_chars:,}자, {chunk_size}/{overlap}), 청크 약 {n:,}개(추정), 저장 약 {gib:.2f}GiB",
            **_krw(items, p)}


def estimate_eval(todo: dict[str, tuple[list[str], dict]], n_objects: int = 52_000) -> dict:
    """todo: {설정 이름: (아직 안 한 질문들, 설정)}. 검색마다 질문 임베딩 1회 + KNN 스캔, 재정렬 켠 설정은 랭킹 1회."""
    p = prices()
    n_search = sum(len(qs) for qs, _ in todo.values())
    n_rank = sum(len(qs) for qs, c in todo.values() if c.get("rerank"))
    qchars = sum(len(q) for qs, _ in todo.values() for q in qs)
    items = {
        "질문 임베딩": qchars / 1000 * p["PRICE_EMBED_PER_1K_CHARS_USD"],
        "벡터 DB 읽기(KNN)": n_search * search_reads(n_objects) / 1e5 * p["PRICE_VS_READ_PER_100K_USD"],
        "랭킹 API": n_rank / 1000 * p["PRICE_RANK_PER_1K_QUERIES_USD"],
    }
    return {"단계": f"평가 검색 ({', '.join(todo)})",
            "사용량": f"검색 {n_search}회(컬렉션 약 {n_objects:,}객체), 재정렬 {n_rank}회", **_krw(items, p)}


# 질문 1회 비용 가정 (D-G11). 토큰은 실제 지시문·도구 응답 길이(문자 수)를 2자 = 1토큰으로 어림하고(한국어 기준, 영어 글은
# 이보다 적다) ADK·도구 선언 오버헤드를 호출마다 400토큰으로 잡았다.
#   초안 1회차: 지시문 488자 + 질문 평균 119자          -> 입력 약 700,  출력 50 (검색 호출)
#   초안 2회차: + 검색 결과 5글 x 발췌 1,500자 = 8,425자 -> 입력 약 4,950, 출력 300 (초안)
#   검증:      지시문 766자 + 출력 형식 627자 + 질문·문장 약 720자 + 근거 약 8,250자 -> 입력 약 5,450, 출력 300
#   보통(검색 1번): 입력 11,100 / 출력 650.  많을 때(검색 2번, 상한 2회 강제): 입력 19,800 / 출력 700
ANSWER_SEARCHES_PER_Q = 1
ANSWER_TOKENS_PER_Q = {"in": 11_100, "out": 650}
ANSWER_TOKENS_PER_Q_MAX = {"in": 19_800, "out": 700, "searches": 2}


def per_question(tokens=None, searches=None, n_objects: int = 52_000) -> dict:
    """질문 1회 예상 비용(USD): Gemini 입력·출력 + 벡터 DB 읽기(KNN)."""
    p, t = prices(), tokens or ANSWER_TOKENS_PER_Q
    n_search = searches or ANSWER_SEARCHES_PER_Q
    items = {"Gemini 입력": t["in"] / 1e6 * p["PRICE_GEMINI_IN_PER_1M_USD"],
             "Gemini 출력": t["out"] / 1e6 * p["PRICE_GEMINI_OUT_PER_1M_USD"],
             "벡터 DB 읽기(KNN)": n_search * search_reads(n_objects) / 1e5 * p["PRICE_VS_READ_PER_100K_USD"]}
    return _krw(items, p)


def estimate_answer_eval(questions: list[str], n_objects: int = 52_000) -> dict:
    p = prices()
    n = len(questions)
    one = per_question(n_objects=n_objects)
    items = {k: v * n for k, v in one["items"].items()}
    items["질문 임베딩"] = ANSWER_SEARCHES_PER_Q * sum(len(q) for q in questions) / 1000 * p["PRICE_EMBED_PER_1K_CHARS_USD"]
    return {"단계": "답변 품질 평가 (답변 에이전트 + 근거 검증 에이전트)",
            "사용량": f"질문 {n}개, 검색 약 {ANSWER_SEARCHES_PER_Q * n}회, Gemini 호출 약 {3 * n}회"
                    f"(입력 약 {n * ANSWER_TOKENS_PER_Q['in']:,}·출력 약 {n * ANSWER_TOKENS_PER_Q['out']:,} 토큰, 추정)",
            **_krw(items, p)}


def confirm(est: dict, yes: bool):
    """예상치를 출력하고, --yes 가 없으면 종료한다."""
    fx = prices()["USD_KRW"]
    print(f"[예상 비용] {est['단계']}: {est['사용량']}")
    for k, v in est["items"].items():
        print(f"  - {k}: ${v:.4f} (₩{v * fx:,.0f})")
    print(f"  합계 약 ${est['usd']:.2f} (약 ₩{est['krw']:,.0f}, 정가 기준·크레딧 차감 전). 월 크레딧 $10(약 ₩13,436), aiplatform 상한 ₩9,000")
    if not yes:
        sys.exit("확인 후 --yes 를 붙여 다시 실행 (make ... YES=--yes)")


if __name__ == "__main__":   # 질문 1회 예상 비용:  uv run python -m ingest.cost
    for name, t, n in [("보통", None, None), ("많을 때", ANSWER_TOKENS_PER_Q_MAX, ANSWER_TOKENS_PER_Q_MAX["searches"])]:
        e = per_question(t, n)
        print(f"질문 1회 {name}: ${e['usd']:.4f} (약 ₩{e['krw']:.1f})  " + ", ".join(f"{k} ${v:.4f}" for k, v in e["items"].items()))
