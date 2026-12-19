"""第 2 课：固定的第一章切分，支持关键词检索和可选的离线 BGE。"""

import argparse, json, os, subprocess, sys, time
from pathlib import Path
from kb_core import build, keyword, load_index, lookup, DEFAULT_DOCS, DEFAULT_INDEX

HERE = Path(__file__).resolve().parent
MODEL = (
    Path(os.environ["F02_BGE_MODEL_DIR"])
    if os.environ.get("F02_BGE_MODEL_DIR")
    else None
)
BGE_PY = Path(os.environ.get("F02_BGE_PYTHON", sys.executable))


def index_check(index, docs):
    # 只在内存里重建，查询前拒绝过期、被改动或损坏的索引。
    if build(docs, index["size"]) != index:
        raise ValueError("SOURCE_OR_INDEX_CHANGED_REBUILD")
    return index["chunks"]


def rank_bge(scores, chunks, k):
    return [
        {"score": s, "chunk": c}
        for s, c in sorted(zip(scores, chunks), key=lambda x: -x[0])[:k]
    ]


def call_bge(passages, queries, model=MODEL, python=BGE_PY, evidence=False):
    if not python.is_file():
        return {"status": "UNAVAILABLE", "reason": "LOCAL_TORCH_PYTHON_MISSING"}
    if model is None:
        return {"status": "UNAVAILABLE", "reason": "MODEL_DIRECTORY_NOT_CONFIGURED"}
    if not model.is_dir():
        return {"status": "UNAVAILABLE", "reason": "MODEL_DIRECTORY_MISSING"}
    # 不下载、不安装、不改缓存，也不往 C 盘写临时文件。
    t = HERE / "lesson02_evidence" / "temp"
    temp = str(t if t.is_dir() else HERE)
    env = dict(
        os.environ,
        TEMP=temp,
        TMP=temp,
        TMPDIR=temp,
        PYTHONDONTWRITEBYTECODE="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
    )
    data = json.dumps(
        {
            "passages": passages,
            "queries": queries,
            "model_dir": str(model),
            "evidence": evidence,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    try:
        result = subprocess.run(
            [str(python), "-I", "-B", str(HERE / "lesson02_bge.py")],
            input=data,
            capture_output=True,
            env=env,
            timeout=90,
        )
        o = json.loads(result.stdout.decode("utf-8"))
        if result.returncode and o.get("status") != "UNAVAILABLE":
            return {"status": "UNAVAILABLE", "reason": "LOCAL_WORKER_FAILED"}
        return o
    except (subprocess.TimeoutExpired, OSError, UnicodeError, ValueError) as e:
        return {"status": "UNAVAILABLE", "reason": type(e).__name__}


def search(query, chunks, backend, k, model=MODEL, python=BGE_PY):
    if not query.strip():
        raise ValueError("EMPTY_QUERY")
    if backend == "keyword":
        return {
            "status": "OK",
            "backend": "keyword",
            "top_k": k,
            "results": keyword(query, chunks, k),
            "generation_calls": 0,
        }
    o = call_bge([c["text"] for c in chunks], [query], model, python)
    if o["status"] != "MODEL_AVAILABLE":
        return dict(
            o,
            backend="bge",
            top_k=k,
            results=[],
            suggestion="Run --backend keyword explicitly.",
        )
    scores = o.pop("scores")[0]
    return {
        "status": "OK",
        "backend": "bge",
        "top_k": k,
        "results": rank_bge(scores, chunks, k),
        "runtime": o,
        "generation_calls": 0,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    for action in ("search", "lookup"):
        x = sub.add_parser(action)
        x.add_argument("query" if action == "search" else "chunk_id")
        x.add_argument("--index", type=Path, default=DEFAULT_INDEX)
        x.add_argument("--docs", type=Path, default=DEFAULT_DOCS)
        if action == "search":
            x.add_argument("--backend", choices=("keyword", "bge"), default="keyword")
            x.add_argument("--top-k", type=int, choices=range(1, 51), default=3)
            x.add_argument("--model-dir", type=Path, default=MODEL)
            x.add_argument("--python", type=Path, default=BGE_PY)
    args = p.parse_args()
    start = time.perf_counter()
    try:
        idx = load_index(args.index)
        chunks = index_check(idx, args.docs)
        if args.action == "lookup":
            o = {"status": "OK", "result": lookup(idx, args.chunk_id, args.docs)}
        else:
            o = search(
                args.query,
                chunks,
                args.backend,
                args.top_k,
                args.model_dir,
                args.python,
            )
    except (OSError, KeyError, ValueError) as e:
        o = {"status": "ERROR", "reason": str(e)}
    o["wall_ms"] = (time.perf_counter() - start) * 1000
    print(json.dumps(o, ensure_ascii=True, indent=2, allow_nan=False))
    return 0 if o["status"] == "OK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
