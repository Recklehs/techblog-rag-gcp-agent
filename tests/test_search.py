from mcp_server.search import EXCERPT_CHARS, check_order, group_by_post, post_id_from_uri


def ctx(pid, text="t", score=None, part="v1"):
    return {"source_uri": f"gs://b/docs/{part}/{pid}.txt", "text": text, "score": score}


def test_post_id_from_uri():
    assert post_id_from_uri("gs://b/docs/v1/53bb6e6b94d9d9f8.txt") == "53bb6e6b94d9d9f8"
    assert post_id_from_uri("gs://b/docs/v1_00/53bb6e6b94d9d9f8.txt") == "53bb6e6b94d9d9f8"
    assert post_id_from_uri("gs://b/docs/addon/0123456789abcdef.txt") == "0123456789abcdef"
    assert post_id_from_uri("gs://b/other/readme.txt") is None
    assert post_id_from_uri("") is None
    assert EXCERPT_CHARS >= 1500


def test_group_by_post_keeps_first_chunk_per_post_and_order():
    a, b, c = "a" * 16, "b" * 16, "c" * 16
    cs = [ctx(a, "a1"), ctx(b, "b1"), ctx(a, "a2"), {"source_uri": "gs://x/junk", "text": "j"}, ctx(c, "c1")]
    got = group_by_post(cs, k=10)
    assert [g["post_id"] for g in got] == [a, b, c]
    assert got[0]["chunk"] == "a1"
    assert [g["post_id"] for g in group_by_post(cs, k=2)] == [a, b]


def test_check_order():
    assert check_order([ctx("a" * 16, score=s) for s in (0.1, 0.2, 0.2)]) == "asc"
    assert check_order([ctx("a" * 16, score=s) for s in (0.9, 0.5)]) == "desc"
    assert check_order([ctx("a" * 16, score=s) for s in (0.1, 0.5, 0.2)]) == "mixed"
    assert check_order([ctx("a" * 16)]) == "n/a"


def test_group_by_post_collects_extra_chunks_of_selected_posts_only():
    a, b, c = "a" * 16, "b" * 16, "c" * 16
    u = lambda pid: f"gs://x/docs/v1/{pid}.txt"
    cs = [{"source_uri": u(a), "text": "a1"}, {"source_uri": u(b), "text": "b1"}, {"source_uri": u(a), "text": "a2"},
          {"source_uri": u(c), "text": "c1"}, {"source_uri": u(a), "text": "a3"}, {"source_uri": u(a), "text": "a4"},
          {"source_uri": u(b), "text": "b2"}]
    got = group_by_post(cs, k=2, chunks_per_post=3)
    assert [g["post_id"] for g in got] == [a, b]            # k 를 넘는 글(c)은 뒤에 나와도 들어오지 않는다
    assert got[0]["chunks"] == ["a1", "a2", "a3"] and got[1]["chunks"] == ["b1", "b2"]
    assert got[0]["chunk"] == "a1"                          # eval 이 쓰는 첫 청크는 그대로
    assert group_by_post(cs, k=2)[0]["chunks"] == ["a1"]    # 기본값은 예전과 같다
