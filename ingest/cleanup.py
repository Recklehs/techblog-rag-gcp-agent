"""정리 (클라우드 호출). 기본은 무엇을 지울지 보여주기만 한다(dry run). 실제로 지우려면 --yes.

  코퍼스 삭제: RAG_CORPUS 또는 display_name 이 techblog-v2-s256o0 인 코퍼스. RAG 관리 Vector Search 2.0 컬렉션도 같이 지워지는지는 첫 정리 때 콘솔에서 확인할 것.
  --spanner-unprovision: 예전에 Spanner 모드를 쓴 적이 있으면 그 인스턴스를 Unprovisioned 로 내린다(Spanner 쪽 데이터 삭제).
      Serverless 로 바꾼 뒤에도 Spanner 쪽은 따로 과금될 수 있다는 문서 경고 때문. 모드가 Spanner 로 바뀌므로,
      다시 쓰려면 rag_setup.py mode 를 먼저 실행한다.
  그 밖의 리소스(Cloud Run, 버킷, Artifact Registry, 서비스 계정)는 `make destroy` (terraform destroy).

사용법  uv run python -m ingest.cleanup [--yes] [--spanner-unprovision]
"""
import argparse
import os

from ingest.rag_setup import DISPLAY_NAME, engine_config_name, init


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="실제로 지운다")
    ap.add_argument("--spanner-unprovision", action="store_true")
    a = ap.parse_args()
    init()
    from agentplatform import rag
    targets = [c.name for c in rag.list_corpora()
               if c.display_name == DISPLAY_NAME or c.name == os.environ.get("RAG_CORPUS")]
    print("지울 코퍼스:", targets or "없음")
    if a.spanner_unprovision:
        print("Spanner 모드 인스턴스: Unprovisioned 로 내림 (Spanner 쪽 데이터 삭제)")
    if not a.yes:
        print("dry run. 실제로 지우려면 --yes")
        return
    for name in targets:
        rag.delete_corpus(name=name)
        print(f"삭제: {name}")
    if a.spanner_unprovision:
        from agentplatform.preview import rag as prag
        prag.update_rag_engine_config(rag_engine_config=prag.RagEngineConfig(
            name=engine_config_name(),
            rag_managed_db_config=prag.RagManagedDbConfig(mode=prag.Spanner(tier=prag.Unprovisioned()))))
        print("Spanner: Unprovisioned")


if __name__ == "__main__":
    main()
