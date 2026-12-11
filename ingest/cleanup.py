"""정리 (클라우드 호출). 기본은 무엇을 지울지 보여주기만 한다(dry run). 실제로 지우려면 --yes.

코퍼스마다 (D-G08):
  1. 컬렉션(vertex-rag-<id>)과 인덱스를 확인한다. 이 프로젝트는 인덱스를 만들지 않지만, 누가 만들었다면
     존재하는 동안 계속 과금되므로 먼저 지운다.
  2. 코퍼스를 지운다.
  3. 컬렉션이 남았는지 다시 본다. 코퍼스 삭제가 컬렉션까지 지우는지 문서에 없어서다. 남아 있으면 지운다.
--spanner-unprovision: 예전에 Spanner 모드를 쓴 적이 있으면 그 인스턴스를 Unprovisioned 로 내린다(Spanner 쪽 데이터 삭제).
    Serverless 로 바꾼 뒤에도 Spanner 쪽은 따로 과금될 수 있다는 문서 경고 때문. 모드가 Spanner 로 바뀌므로,
    다시 쓰려면 `make rag-mode` 를 먼저 실행한다.
그 밖의 리소스(Cloud Run, 버킷, Artifact Registry, 서비스 계정)는 `make destroy` (terraform destroy).

사용법  uv run python -m ingest.cleanup [--yes] [--spanner-unprovision]
"""
import argparse
import os
import time

from ingest import vectorsearch as vs
from ingest.rag_setup import DISPLAY_NAMES, corpus_collection, engine_config_name, init


def plan(corpora, s):
    out = []
    for name in corpora:
        col = corpus_collection(name)
        has_col = vs.exists(col, s)
        idx = vs.list_indexes(col, s) if has_col else []
        out.append({"corpus": name, "collection": col if has_col else None, "indexes": idx})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="실제로 지운다")
    ap.add_argument("--spanner-unprovision", action="store_true")
    a = ap.parse_args()
    init()
    from agentplatform import rag
    corpora = [c.name for c in rag.list_corpora()
               if c.display_name in DISPLAY_NAMES or c.name == os.environ.get("RAG_CORPUS")]
    s = vs.session()
    items = plan(corpora, s)
    if not items:
        print("지울 코퍼스 없음")
    for it in items:
        print(f"코퍼스 {it['corpus']}\n  컬렉션 {it['collection'] or '없음'}\n  인덱스 {it['indexes'] or '없음'}"
              + ("  <- 존재하는 동안 계속 과금" if it["indexes"] else ""))
    if a.spanner_unprovision:
        print("Spanner 모드 인스턴스: Unprovisioned 로 내림 (Spanner 쪽 데이터 삭제)")
    if not a.yes:
        print("dry run. 실제로 지우려면 --yes")
        return
    for it in items:
        for idx in it["indexes"]:
            vs.delete(idx, s)
            print(f"인덱스 삭제 요청: {idx}")
        rag.delete_corpus(name=it["corpus"])
        print(f"코퍼스 삭제: {it['corpus']}")
        if it["collection"]:
            for _ in range(6):   # 코퍼스 삭제가 컬렉션을 비동기로 지울 수 있어 최대 1분 기다린다
                time.sleep(10)
                if not vs.exists(it["collection"], s):
                    break
            if vs.exists(it["collection"], s):
                vs.delete(it["collection"], s, force=True)
                print(f"남아 있던 컬렉션 삭제 요청(force=true): {it['collection']}")
            else:
                print(f"컬렉션도 사라짐: {it['collection']}")
    if a.spanner_unprovision:
        from agentplatform.preview import rag as prag
        prag.update_rag_engine_config(rag_engine_config=prag.RagEngineConfig(
            name=engine_config_name(),
            rag_managed_db_config=prag.RagManagedDbConfig(mode=prag.Spanner(tier=prag.Unprovisioned()))))
        print("Spanner: Unprovisioned")


if __name__ == "__main__":
    main()
