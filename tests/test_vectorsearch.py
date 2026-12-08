import pytest

from ingest import vectorsearch as vs


class Resp:
    def __init__(self, code=200, body=None):
        self.status_code, self._b, self.ok = code, body or {}, code < 400

    def json(self):
        return self._b

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _go(self, method, url, **kw):
        self.calls.append((method, url, kw.get("json")))
        return self.routes.get((method, url), Resp(404))

    def get(self, url, **kw): return self._go("GET", url, **kw)
    def post(self, url, **kw): return self._go("POST", url, **kw)
    def delete(self, url, **kw): return self._go("DELETE", url, **kw)


COL = "projects/123/locations/us-central1/collections/vertex-rag-456"


def test_collection_name_rule():
    assert vs.collection_from_corpus("projects/123/locations/us-central1/ragCorpora/456") == COL
    with pytest.raises(AssertionError):
        vs.collection_from_corpus("projects/123/locations/us-central1/other/456")


def test_count_objects_request_and_404():
    s = FakeSession({("POST", f"{vs.API}/{COL}/dataObjects:aggregate"): Resp(200, {"aggregateResults": [{"count": "51234"}]})})
    assert vs.count_objects(COL, s) == 51234
    assert s.calls[0][2] == {"aggregate": "COUNT", "filter": {}}
    assert vs.count_objects(COL + "x", FakeSession({})) == 0          # 컬렉션 아직 없음


def test_chunk_limit():
    assert vs.check_chunk_limit(52_000) is None
    assert vs.check_chunk_limit(90_000) is None
    assert "90,001" in vs.check_chunk_limit(90_001)
    assert vs.CHUNK_LIMIT < vs.KNN_LIMIT


def test_list_indexes_list_api_and_fallback():
    s = FakeSession({("GET", f"{vs.API}/{COL}/indexes"): Resp(200, {"indexes": [{"name": COL + "/indexes/x"}]})})
    assert vs.list_indexes(COL, s) == [COL + "/indexes/x"]
    guess = f"{COL}/indexes/vertex-rag-456-index"
    s2 = FakeSession({("GET", f"{vs.API}/{COL}/indexes"): Resp(400), ("GET", f"{vs.API}/{guess}"): Resp(200)})
    assert vs.list_indexes(COL, s2) == [guess]
    assert vs.list_indexes(COL, FakeSession({})) == []
