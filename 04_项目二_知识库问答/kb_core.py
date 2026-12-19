"""离线知识库：固定字符切片、可复查的偏移和透明的关键词分数。"""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from bisect import bisect_right
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DOCS = ROOT / "documents"
DEFAULT_INDEX = ROOT / "local_output" / "kb_index.json"
DEFAULT_SIZE = 112
GENERATION_TOP_K_MAX = 8  # 仅限生成阶段，前两课的纯检索仍允许 1–50。


def doc_files(directory):
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("原文目录不存在。")
    files = []
    for p in directory.iterdir():
        if p.suffix.lower() in (".txt", ".md"):
            if p.is_symlink():
                raise ValueError(f"不读取符号链接：{p.name}")
            if p.is_file():
                files.append(p)
    return sorted(files, key=lambda p: p.name)


def read_doc(path):
    # 由字节严格解码，不用 read_text 的通用换行替换。
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as err:
        raise ValueError(f"{path.name} 不是 UTF-8 文档。") from err
    return text, hashlib.sha256(raw).hexdigest()


def chunk_text(filename, text, size):
    """迁移 A2.1 的原文半开区间；本课用固定字符窗以控制一个实验变量。"""
    if type(size) is not int or not 8 <= size <= 4096:
        raise ValueError("切片长度须为 8–4096 字符。")
    line_starts = [0] + [m.end() for m in re.finditer(r"\r\n|\r|\n", text)]
    for start in range(0, len(text), size):
        end = min(start + size, len(text))
        yield {
            "chunk_id": f"{filename}:{start}-{end}",
            "document": filename,
            "start": start,
            "end": end,
            "start_line": bisect_right(line_starts, start),
            "end_line": bisect_right(line_starts, end - 1),
            "text": text[start:end],
        }


def build(docs_dir=DEFAULT_DOCS, size=DEFAULT_SIZE):
    if type(size) is not int or not 8 <= size <= 4096:
        raise ValueError("切片长度须为 8–4096 字符。")
    docs, chunks = [], []
    for path in doc_files(docs_dir):
        text, sha = read_doc(path)
        docs.append({"document": path.name, "characters": len(text), "sha256": sha})
        if text.strip():
            chunks.extend(chunk_text(path.name, text, size))
    return {"format": 1, "size": size, "documents": docs, "chunks": chunks}


def save_index(index, path, docs_dir=None):
    path = Path(path)
    if path.suffix != ".json":
        raise ValueError("索引输出必须使用 .json 后缀。")
    if path.is_symlink():
        raise ValueError("拒绝写入符号链接。")
    path = path.resolve()
    if path.exists():
        # 即使 .json 是 .txt 或 .md 的硬链接，也视为同一份原文。
        sources = doc_files(DEFAULT_DOCS if docs_dir is None else docs_dir)
        if any(path.samefile(source) for source in sources):
            raise ValueError("索引不能覆盖原文。")
        try:
            load_index(path)
        except ValueError as err:
            raise ValueError(
                "目标已存在且不是本课索引，拒绝覆盖。若确为损坏的旧索引，请先手动备份或删除后重试。"
            ) from err
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temp = Path(file.name)
            json.dump(index, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_index(path=DEFAULT_INDEX):
    path = Path(path)
    if not path.is_file():
        raise ValueError("找不到索引，请先 build。")
    index = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(index, dict)
        or index.get("format") != 1
        or not all(isinstance(index.get(x), list) for x in ("documents", "chunks"))
    ):
        raise ValueError("索引结构不符合本课格式；请重新 build。")
    ids = [x.get("chunk_id") for x in index["chunks"] if isinstance(x, dict)]
    if (
        len(ids) != len(index["chunks"])
        or any(type(x) is not str for x in ids)
        or len(ids) != len(set(ids))
    ):
        raise ValueError("索引片段编号无效或重复；请重新 build。")
    return index


def validate_sources(index, docs_dir):
    seen = [(p.name, read_doc(p)[1]) for p in doc_files(docs_dir)]
    if seen != [(d["document"], d["sha256"]) for d in index["documents"]]:
        raise ValueError("文档已更改、增删或路径不符，请重新 build 后再查询。")


def lexical(text):
    """沿用 A2.3b-1 中文关键词方法：NFKC、拉丁字词、中文一元/相邻二元。"""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    groups = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", normalized)
    return {
        token
        for group in groups
        for token in (
            [group]
            if group.isascii()
            else list(group) + [group[i : i + 2] for i in range(len(group) - 1)]
        )
    }


def keyword(query, chunks, top_k=3):
    if type(top_k) is not int or not 1 <= top_k <= 50:
        raise ValueError("Top-K 须为 1–50。")
    wanted = lexical(query)
    scored = [(len(wanted & lexical(c["text"])), c) for c in chunks]
    ranked = sorted(((s, c) for s, c in scored if s > 0), key=lambda v: -v[0])
    return [{"score": score, "chunk": c} for score, c in ranked[:top_k]]


def lookup(index, chunk_id, docs_dir=DEFAULT_DOCS):
    matches = [c for c in index["chunks"] if c["chunk_id"] == chunk_id]
    if len(matches) != 1:
        raise ValueError("片段编号不存在或不是唯一的。")
    chunk = matches[0]
    meta = next(
        (d for d in index["documents"] if d["document"] == chunk["document"]), None
    )
    path = next((p for p in doc_files(docs_dir) if p.name == chunk["document"]), None)
    if path is None or meta is None:
        raise ValueError("原文或索引元数据丢失，请重新 build。")
    text, sha = read_doc(path)
    if sha != meta["sha256"]:
        raise ValueError("原文已变更，请重新 build。")
    start, end = chunk["start"], chunk["end"]
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= len(text)
        or text[start:end] != chunk["text"]
    ):
        raise ValueError("原文跨度未通过核验；请重新 build。")
    expected = next(
        (c for c in chunk_text(path.name, text, index["size"]) if c["start"] == start),
        None,
    )
    if expected != chunk:
        raise ValueError("片段位置、编号或行号不一致，请重新 build。")
    return chunk
