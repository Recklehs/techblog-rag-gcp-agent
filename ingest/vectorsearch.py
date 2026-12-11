"""RAG Engine Serverless 가 코퍼스마다 만드는 Vector Search 2.0 컬렉션 확인 (D-G08). REST 직접 호출.

문서(use-rag-managed-vertex-ai-vector-search, 2026-12-08 확인):
- 코퍼스마다 컬렉션 하나, 이름 vertex-rag-<RAG_CORPUS_ID>. RAG Engine 은 인덱스를 만들지 않는다.
- 인덱스가 없으면 brute-force KNN. KNN 은 데이터 객체 100,000개까지만 되고, 넘으면 인덱스가 생길 때까지 검색이 실패한다.
  청크 하나 = 데이터 객체 하나.
- 인덱스는 질의가 없어도 존재하는 동안 계속 과금된다 -> 이 프로젝트는 인덱스를 만들지 않는다.
- 객체 수: POST {collection}/dataObjects:aggregate {"aggregate":"COUNT","filter":{}} (컬렉션 스캔으로 과금, 작다).
"""
API = "https://vectorsearch.googleapis.com/v1"
KNN_LIMIT = 100_000
CHUNK_LIMIT = 90_000      # 여유를 두고 여기서 멈춘다


def session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(creds)


def collection_from_corpus(corpus_name: str) -> str:
    """projects/<p>/locations/<r>/ragCorpora/<id> -> projects/<p>/locations/<r>/collections/vertex-rag-<id> (문서의 이름 규칙).
    코퍼스 정보에 collectionName 이 있으면 그것을 먼저 쓴다(rag_setup.corpus_collection)."""
    parts = corpus_name.strip("/").split("/")
    assert len(parts) == 6 and parts[4] == "ragCorpora", corpus_name
    return f"projects/{parts[1]}/locations/{parts[3]}/collections/vertex-rag-{parts[5]}"


def count_objects(collection: str, s=None) -> int:
    r = (s or session()).post(f"{API}/{collection}/dataObjects:aggregate", json={"aggregate": "COUNT", "filter": {}})
    if r.status_code == 404:   # 아직 가져온 파일이 없어 컬렉션이 없을 수 있다
        return 0
    r.raise_for_status()
    res = r.json().get("aggregateResults", [])
    return int(res[0].get("count", 0)) if res else 0


def check_chunk_limit(n: int, limit: int = CHUNK_LIMIT) -> str | None:
    """넘으면 사람이 읽을 경고문, 아니면 None"""
    if n > limit:
        return (f"청크(데이터 객체) {n:,}개 > {limit:,}. KNN 한도 {KNN_LIMIT:,}에 가깝다. 남은 import 를 멈춘다. "
                f"인덱스는 만들지 않는다(상시 과금). 청크 크기를 키우거나 말뭉치를 줄인 새 코퍼스를 검토할 것.")
    return None


def exists(name: str, s=None) -> bool:
    r = (s or session()).get(f"{API}/{name}")
    if r.status_code == 404:
        return False
    r.raise_for_status()
    return True


def list_indexes(collection: str, s=None) -> list[str]:
    """컬렉션의 인덱스 이름 목록. 목록 API 가 안 되면 문서의 기본 이름(<컬렉션>-index)만 확인한다."""
    s = s or session()
    r = s.get(f"{API}/{collection}/indexes")
    if r.status_code == 404:
        return []
    if r.ok:
        return [i["name"] for i in r.json().get("indexes", [])]
    guess = f"{collection}/indexes/{collection.split('/')[-1]}-index"
    return [guess] if exists(guess, s) else []


def delete(name: str, s=None, force: bool = False):
    r = (s or session()).delete(f"{API}/{name}", params={"force": "true"} if force else None)
    if r.status_code != 404:
        r.raise_for_status()
