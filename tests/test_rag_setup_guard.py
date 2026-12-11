"""import 가 부분마다 청크 수를 세고 90,000 을 넘으면 남은 부분을 가져오지 않고 멈추는지 (클라우드 호출 없음, 전부 가짜)."""
import types

import pytest

from ingest import rag_setup, vectorsearch as vs


@pytest.fixture()
def fake(monkeypatch, tmp_path):
    for p in ("v1_00", "v1_01", "addon"):
        (tmp_path / p).mkdir()
        (tmp_path / p / "0123456789abcdef.txt").write_text("title\n\nbody\n")
    monkeypatch.setattr(rag_setup, "DOCS_DIR", tmp_path)
    monkeypatch.setenv("RAG_CORPUS", "projects/1/locations/us-central1/ragCorpora/2")
    monkeypatch.setenv("BUCKET", "b")
    imported, counts = [], iter([0, 45_000, 95_000, 99_000])
    import agentplatform.rag as rag
    monkeypatch.setattr(rag, "import_files", lambda **kw: imported.append(kw) or types.SimpleNamespace(
        imported_rag_files_count=1, failed_rag_files_count=0, skipped_rag_files_count=0))
    monkeypatch.setattr(rag_setup, "corpus_collection", lambda c: "col")
    monkeypatch.setattr(vs, "session", lambda: None)
    monkeypatch.setattr(vs, "count_objects", lambda col, s=None: next(counts))
    return imported


def test_import_stops_after_part_over_limit(fake):
    a = types.SimpleNamespace(parts=None, qpm=300, retries=1, cooldown=0, timeout=10, yes=True)
    with pytest.raises(SystemExit) as e:
        rag_setup.cmd_import(a)
    assert "95,000" in str(e.value)
    assert [kw["paths"] for kw in fake] == [["gs://b/docs/v1_00/"], ["gs://b/docs/v1_01/"]]  # addon 전에 중단
    cfg = fake[0]["transformation_config"].chunking_config
    assert (cfg.chunk_size, cfg.chunk_overlap) == (1024, 64)


def test_import_without_yes_only_prints_estimate(fake, capsys):
    a = types.SimpleNamespace(parts=None, qpm=300, retries=1, cooldown=0, timeout=10, yes=False)
    with pytest.raises(SystemExit) as e:
        rag_setup.cmd_import(a)
    assert "--yes" in str(e.value) and fake == []                       # 아무것도 가져오지 않음
    assert "[예상 비용] 임베딩 적재" in capsys.readouterr().out
