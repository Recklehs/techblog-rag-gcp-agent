"""RAG Engine 준비 (클라우드 호출). 순서대로 실행한다. 결정 근거: docs/decisions.md D-G01~D-G04.

  mode      프로젝트의 RAG Engine 배포 모드를 Serverless 로 바꾸고 확인한다. **반드시 첫 단계.**
            새 프로젝트 기본값은 Spanner 모드(Basic 등급)라서, 그대로 코퍼스를 만들면 켜져 있는 동안 계속 과금된다.
            Serverless 는 Preview, us-central1 전용, 벡터 DB 는 RAG 관리 Vector Search 2.0.
  create    다국어 임베딩 모델로 코퍼스를 만든다. Serverless 가 아니면 거부한다. 출력된 이름을 config.env 의 RAG_CORPUS 에 넣는다.
  import    gs://$BUCKET/docs/{v1,addon}/ 을 256토큰·겹침 0 으로 가져온다(기준선 s256o0 과 같은 크기).
            결과 요약은 gs://$BUCKET/import_results/ 에 남긴다(같은 경로가 이미 있으면 실패하므로 시각을 붙인다).
  status    모드, 코퍼스 목록, 코퍼스의 파일 수.
  query     한 질문으로 검색해 본다(연결 확인용).

환경변수: PROJECT_ID, REGION(기본 us-central1), BUCKET, RAG_CORPUS, EMBEDDING_MODEL
사용법:  uv run python -m ingest.rag_setup mode|create|import|status|query "질문"
"""
import argparse
import os
import sys
import time

REGION = os.environ.get("REGION", "us-central1")
DISPLAY_NAME = "techblog-v2-s256o0"
CHUNK_SIZE, CHUNK_OVERLAP = 256, 0
PARTS = ("v1", "addon")
EXPECTED_FILES = 9384


def env(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        sys.exit(f"환경변수 {name} 가 비어 있다 (config.env 확인)")
    return v


def init():
    import agentplatform
    agentplatform.init(project=env("PROJECT_ID"), location=REGION)


def engine_config_name() -> str:
    return f"projects/{env('PROJECT_ID')}/locations/{REGION}/ragEngineConfig"


def current_mode() -> str:
    """'serverless' | 'spanner:<tier>' | 'unknown:<repr>'"""
    from agentplatform.preview import rag as prag
    cfg = prag.get_rag_engine_config(name=engine_config_name())
    db = cfg.rag_managed_db_config
    mode = getattr(db, "mode", None) if db else None
    if isinstance(mode, prag.Serverless):
        return "serverless"
    if isinstance(mode, prag.Spanner):
        return f"spanner:{type(mode.tier).__name__ if mode.tier else '?'}"
    return f"unknown:{db!r}"


def cmd_mode(_):
    if REGION != "us-central1":
        sys.exit("Serverless 모드는 us-central1 에서만 된다 (2026-12 문서 기준)")
    from agentplatform.preview import rag as prag
    before = current_mode()
    print(f"현재 모드: {before}")
    if before != "serverless":
        prag.update_rag_engine_config(rag_engine_config=prag.RagEngineConfig(
            name=engine_config_name(), rag_managed_db_config=prag.RagManagedDbConfig(mode=prag.Serverless())))
        after = current_mode()
        print(f"바꾼 뒤 모드: {after}")
        if after != "serverless":
            sys.exit("Serverless 로 바뀌지 않았다. 콘솔(RAG Engine > Switch to Serverless)에서 확인할 것")
    print("Serverless 확인. 참고: 예전에 Spanner 모드로 쓴 적이 있으면 그 인스턴스는 따로 과금될 수 있다 -> cleanup.py --spanner-unprovision")


def cmd_create(_):
    from agentplatform import rag
    if (m := current_mode()) != "serverless":
        sys.exit(f"모드가 {m} 이다. 먼저 `rag_setup.py mode` 로 Serverless 로 바꿀 것 (Spanner Basic 상시 과금 방지)")
    existing = [c for c in rag.list_corpora() if c.display_name == DISPLAY_NAME]
    if existing:
        sys.exit(f"이미 있다: {existing[0].name} (새로 만들려면 cleanup.py 로 지우고 다시)")
    model = os.environ.get("EMBEDDING_MODEL", "publishers/google/models/text-multilingual-embedding-002")
    corpus = rag.create_corpus(
        display_name=DISPLAY_NAME,
        description=f"techblog-rag corpus v2 (9,384 posts), chunk {CHUNK_SIZE}/{CHUNK_OVERLAP}, {model}",
        backend_config=rag.RagVectorDbConfig(rag_embedding_model_config=rag.RagEmbeddingModelConfig(
            vertex_prediction_endpoint=rag.VertexPredictionEndpoint(publisher_model=model))),
    )
    print(f"만듦: {corpus.name}\n-> config.env 에 RAG_CORPUS={corpus.name}")


def cmd_import(a):
    from agentplatform import rag
    corpus, bucket = env("RAG_CORPUS"), env("BUCKET")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for part in a.parts:
        t = time.time()
        res = rag.import_files(
            corpus_name=corpus,
            paths=[f"gs://{bucket}/docs/{part}/"],
            transformation_config=rag.TransformationConfig(
                chunking_config=rag.ChunkingConfig(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)),
            max_embedding_requests_per_min=a.qpm,
            import_result_sink=f"gs://{bucket}/import_results/{stamp}-{part}.ndjson",
            timeout=a.timeout,
        )
        print(f"[{part}] imported={res.imported_rag_files_count} failed={res.failed_rag_files_count} "
              f"skipped={res.skipped_rag_files_count} ({time.time() - t:.0f}s)")


def cmd_status(_):
    from agentplatform import rag
    print(f"모드: {current_mode()}")
    for c in rag.list_corpora():
        print(f"코퍼스: {c.name}  ({c.display_name})")
    if corpus := os.environ.get("RAG_CORPUS"):
        n = sum(1 for _ in rag.list_files(corpus_name=corpus))
        print(f"{corpus}: 파일 {n}개 (기대 {EXPECTED_FILES})")


def cmd_query(a):
    from mcp_server.search import search_posts
    for p in search_posts(a.text, top_k=5, rerank=a.rerank):
        print(f"- [{p['company']}] {p['title']}  {p['url']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mode"); sub.add_parser("create"); sub.add_parser("status")
    i = sub.add_parser("import")
    i.add_argument("--parts", nargs="+", default=list(PARTS), choices=PARTS)
    i.add_argument("--qpm", type=int, default=1000, help="임베딩 요청 분당 상한 (기본값 1,000 은 문서 기본값)")
    i.add_argument("--timeout", type=int, default=3600)
    q = sub.add_parser("query")
    q.add_argument("text"); q.add_argument("--rerank", action="store_true")
    a = ap.parse_args()
    init()
    {"mode": cmd_mode, "create": cmd_create, "import": cmd_import, "status": cmd_status, "query": cmd_query}[a.cmd](a)


if __name__ == "__main__":
    main()
