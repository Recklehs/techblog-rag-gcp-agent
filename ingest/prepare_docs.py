"""1단계 (로컬, 클라우드 호출 없음): 말뭉치 v2 를 글 하나당 파일 하나로 만든다.

입력  ../data/posts.jsonl (v1, 8,592개) + ../data/posts_addon_merged.jsonl (추가 수집, 792개) = 9,384개
출력  build/docs/v1/<post_id>.txt, build/docs/addon/<post_id>.txt
        내용 = 제목 한 줄 + 빈 줄 + 본문. 파일 이름이 post_id 라서 검색 결과의 source uri 로 글을 되찾는다.
        부분(v1/addon)별 폴더로 나눈 것은 import 를 두 번에 나눠 하기 위해서다(요청당 파일 수 상한 확인 전).
      mcp_server/posts_meta.json  {post_id: {company, title, url, lang, part}}  MCP 서버가 결과에 붙이는 정보.
        RAG Engine 청크에는 회사·URL 이 없으므로 이미지에 같이 넣는다(약 2MB).
      build/docs/manifest.json  개수·sha256 (재현 확인용)

사용법  uv run python ingest/prepare_docs.py [--data ../data] [--out build/docs]
"""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = {"v1": "posts.jsonl", "addon": "posts_addon_merged.jsonl"}
EXPECTED = 9384


def doc_text(post: dict) -> str:
    return f"{post['title'].strip()}\n\n{post['text'].strip()}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT.parent / "data"))
    ap.add_argument("--out", default=str(ROOT / "build" / "docs"))
    ap.add_argument("--meta", default=str(ROOT / "mcp_server" / "posts_meta.json"))
    a = ap.parse_args()
    data, out = Path(a.data), Path(a.out)

    meta, manifest = {}, {"parts": {}}
    for part, fname in PARTS.items():
        src = data / fname
        (out / part).mkdir(parents=True, exist_ok=True)
        n = 0
        for line in src.open(encoding="utf-8"):
            if not line.strip():
                continue
            p = json.loads(line)
            pid = p["id"]
            assert pid not in meta, f"중복 post_id {pid}"
            assert p.get("title") and p.get("text"), f"제목/본문 없음 {pid}"
            (out / part / f"{pid}.txt").write_text(doc_text(p), encoding="utf-8")
            meta[pid] = {"company": p["company"], "title": p["title"], "url": p["url"], "lang": p["lang"], "part": part}
            n += 1
        manifest["parts"][part] = {"source": str(src), "sha256": hashlib.sha256(src.read_bytes()).hexdigest(), "n_posts": n}

    assert len(meta) == EXPECTED, f"글 수 {len(meta)} != {EXPECTED} (말뭉치 v2 가 바뀌었으면 EXPECTED 를 고칠 것)"
    manifest["n_posts"] = len(meta)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    Path(a.meta).write_text(json.dumps(meta, ensure_ascii=False))
    print(f"{len(meta)}개 글 -> {out} ({', '.join(f'{k} {v['n_posts']}' for k, v in manifest['parts'].items())}), 메타 -> {a.meta}")


if __name__ == "__main__":
    main()
