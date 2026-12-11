"""1단계 (로컬, 클라우드 호출 없음): 말뭉치 v2 를 글 하나당 파일 하나로 만든다.

입력  ../data/posts.jsonl (v1, 8,592개) + ../data/posts_addon_merged.jsonl (추가 수집, 792개) = 9,384개
출력  build/docs/v1_00..v1_08/<post_id>.txt (1,000개 단위 9배치), build/docs/addon/<post_id>.txt (792개 1배치)
        내용 = 제목 한 줄 + 빈 줄 + 본문. 파일 이름이 post_id 라서 검색 결과의 source uri 로 글을 되찾는다.
        1,000개 이하 10개 배치 폴더로 나눈 이유는 import_files 의 개별 URI 25개 제한을 피하면서(폴더 URI 전달),
        배치마다 누적 청크 수를 확인해 90,000개(KNN 한도 10만) 도달 전에 즉시 중단하기 위해서다.
      mcp_server/posts_meta.json  {post_id: {company, title, url, lang, part, batch}}  MCP 서버가 결과에 붙이는 정보.
        RAG Engine 청크에는 회사·URL 이 없으므로 이미지에 같이 넣는다(약 2MB).
      build/docs/manifest.json  배치 목록·개수·sha256 (재현 확인용)

사용법  uv run python ingest/prepare_docs.py [--data ../data] [--out build/docs]
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = {"v1": "posts.jsonl", "addon": "posts_addon_merged.jsonl"}
BATCH_SIZE = 1000
EXPECTED = 9384


def batch_dir_name(part: str, idx: int) -> str:
    return f"v1_{idx // BATCH_SIZE:02d}" if part == "v1" else part


def doc_text(post: dict) -> str:
    return f"{post['title'].strip()}\n\n{post['text'].strip()}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT.parent / "data"))
    ap.add_argument("--out", default=str(ROOT / "build" / "docs"))
    ap.add_argument("--meta", default=str(ROOT / "mcp_server" / "posts_meta.json"))
    a = ap.parse_args()
    data, out = Path(a.data), Path(a.out)

    # 예전 단일 v1 폴더나 이전 배치 폴더가 남아 있으면 rsync 중복 업로드를 막기 위해 먼저 비운다
    if out.exists():
        for child in out.iterdir():
            if child.is_dir() and (child.name in ("v1", "addon") or child.name.startswith("v1_")):
                shutil.rmtree(child)
    out.mkdir(parents=True, exist_ok=True)

    meta, manifest = {}, {"parts": {}, "batches": {}}
    for part, fname in PARTS.items():
        src = data / fname
        n = 0
        for line in src.open(encoding="utf-8"):
            if not line.strip():
                continue
            p = json.loads(line)
            pid = p["id"]
            assert pid not in meta, f"중복 post_id {pid}"
            assert p.get("title") and p.get("text"), f"제목/본문 없음 {pid}"
            bname = batch_dir_name(part, n)
            bdir = out / bname
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / f"{pid}.txt").write_text(doc_text(p), encoding="utf-8")
            meta[pid] = {"company": p["company"], "title": p["title"], "url": p["url"], "lang": p["lang"],
                         "part": part, "batch": bname}
            manifest["batches"][bname] = manifest["batches"].get(bname, 0) + 1
            n += 1
        manifest["parts"][part] = {"source": str(src), "sha256": hashlib.sha256(src.read_bytes()).hexdigest(), "n_posts": n}

    assert len(meta) == EXPECTED, f"글 수 {len(meta)} != {EXPECTED} (말뭉치 v2 가 바뀌었으면 EXPECTED 를 고칠 것)"
    manifest["n_posts"] = len(meta)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    Path(a.meta).write_text(json.dumps(meta, ensure_ascii=False))
    print(f"{len(meta)}개 글 ({len(manifest['batches'])}개 배치 폴더) -> {out} "
          f"({', '.join(f'{k} {v['n_posts']}' for k, v in manifest['parts'].items())}), 메타 -> {a.meta}")


if __name__ == "__main__":
    main()
