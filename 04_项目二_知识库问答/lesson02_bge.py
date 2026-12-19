"""只用 CPU 的本地 BGE 工作进程，stdin 和 stdout 都走 JSON；要求本地文件已提前校验。"""

import hashlib, importlib.util, json, os, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
READER = ROOT / "lesson02_bge_math.py"
READER_SHA = "f922fb4fcb3bdf6e148dbb18cac3089ffbf4fcf5621eb7c89a3329de80e1e3cf"
PIN = {
    "config.json": "3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "vocab.txt": "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c",
    "1_Pooling/config.json": "aaa8861589f80c961a03cc86c7eeaef7605c1676b9ab55329d33a304738769c6",
    "model.safetensors": "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026",
}


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def embed(args):
    start = time.perf_counter()
    model = Path(args["model_dir"])
    if not all((model / f).is_file() for f in PIN):
        raise RuntimeError("MODEL_FILES_MISSING")
    if any(sha(model / f) != v for f, v in PIN.items()):
        raise RuntimeError("MODEL_CHECKSUM_MISMATCH")
    source = READER
    if sha(source) != READER_SHA:
        raise RuntimeError("WEIGHTS_READER_CHECKSUM_MISMATCH")
    spec = importlib.util.spec_from_file_location("archived_bge_local", source)
    bge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bge)
    try:
        import torch
    except ImportError as e:
        raise RuntimeError("TORCH_UNAVAILABLE") from e
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    cfg = read(model / "config.json")
    if (cfg["model_type"], cfg["num_hidden_layers"], cfg["hidden_size"]) != (
        "bert",
        4,
        512,
    ):
        raise RuntimeError("MODEL_CONFIG_MISMATCH")
    vocab = {
        w: i
        for i, w in enumerate(
            (model / "vocab.txt").read_text(encoding="utf-8").split("\n")
        )
        if w
    }
    if (
        read(model / "tokenizer.json")["model"]["vocab"] != vocab
        or not read(model / "1_Pooling/config.json")["pooling_mode_cls_token"]
    ):
        raise RuntimeError("TOKENIZER_OR_POOLING_MISMATCH")
    w = bge.readweights(torch, model / "model.safetensors", "cpu")
    setup_ms = (time.perf_counter() - start) * 1000
    t = time.perf_counter()
    passages, _ = bge.infer(torch, w, vocab, args["passages"], "cpu")
    passage_ms = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    queries, _ = bge.infer(
        torch, w, vocab, [bge.PREFIX + q for q in args["queries"]], "cpu"
    )
    query_ms = (time.perf_counter() - t) * 1000
    mat = queries @ passages.T
    if not bool(torch.isfinite(mat).all()):
        raise RuntimeError("NONFINITE_EMBEDDING")
    o = {
        "status": "MODEL_AVAILABLE",
        "model": "BAAI/bge-small-zh-v1.5",
        "revision": "7999e1d3359715c523056ef9478215996d62a620",
        "weights_sha256": PIN["model.safetensors"],
        "torch": torch.__version__,
        "device": "cpu",
        "dimension": int(passages.shape[1]),
        "embed_calls": 2,
        "setup_ms": setup_ms,
        "passage_ms": passage_ms,
        "query_ms": query_ms,
        "scores": mat.tolist(),
    }
    if args.get("evidence"):
        o.update(passages=passages.tolist(), queries=queries.tolist())
    return o


if __name__ == "__main__":
    try:
        req = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        result = embed(req)
    except (OSError, ValueError, RuntimeError, KeyError, AssertionError) as e:
        result = {"status": "UNAVAILABLE", "reason": str(e) or type(e).__name__}
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    raise SystemExit(0 if result["status"] == "MODEL_AVAILABLE" else 2)
