"""项目二课程复用的原文索引、检索及本机回环生成接口。"""

import json
import os
import re
import sys
from bisect import bisect_right
from pathlib import Path

import kb_core as kb
import lesson02_retrieval as previous_search

ROOT = Path(__file__).resolve().parent
F01_ROOT = (
    Path(os.environ["F02_F01_ROOT"]).expanduser().resolve()
    if os.environ.get("F02_F01_ROOT")
    else ROOT.parent / "03_项目一_单智能体"
)
DEFAULT_SIZE = kb.DEFAULT_SIZE
MODES = ("fixed", "sentence", "paragraph")
MAX_CONTEXT_CHARS = 1350
MAX_QUESTION_CHARS = 250


def natural_chunks(name, text, method):
    starts = [0] + [m.end() for m in re.finditer(r"\r\n|\r|\n", text)]
    if method == "paragraph":
        pattern = r"[^\r\n]+(?:(?:\r\n|\r|\n)(?![ \t]*(?:\r\n|\r|\n))[^\r\n]+)*"
    elif method == "sentence":
        # 按中文句号、问号、叹号，西文标点和换行切分。
        pattern = r"[^。！？.!?\r\n]+(?:[。！？.!?]+|(?=[\r\n]|\Z))"
    else:
        raise ValueError("不支持的切分方式。")
    for match in re.finditer(pattern, text):
        start, end = match.span()
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start == end:
            continue
        yield {
            "chunk_id": f"{name}:{start}-{end}",
            "document": name,
            "start": start,
            "end": end,
            "start_line": bisect_right(starts, start),
            "end_line": bisect_right(starts, end - 1),
            "text": text[start:end],
        }


def make_index(docs, method="fixed", size=DEFAULT_SIZE):
    if method == "fixed":
        return kb.build(docs, size)
    if method not in MODES:
        raise ValueError("索引未知切分方式。")
    meta, chunks = [], []
    for file in kb.doc_files(docs):
        text, sha = kb.read_doc(file)
        meta.append({"document": file.name, "characters": len(text), "sha256": sha})
        chunks.extend(natural_chunks(file.name, text, method))
    return {
        "format": 1,
        "size": size,
        "method": method,
        "documents": meta,
        "chunks": chunks,
    }


def check_index(index, docs):
    if make_index(docs, index.get("method", "fixed"), index["size"]) != index:
        raise ValueError("过期或损坏索引；请按当前原文重新 build。")
    return index["chunks"]


def locate(index, id, docs):
    matches = [chunk for chunk in check_index(index, docs) if chunk["chunk_id"] == id]
    if len(matches) != 1:
        raise ValueError("片段编号不存在或非唯一。")
    return matches[0]


def retrieve(
    question,
    index,
    docs,
    *,
    backend="keyword",
    top_k=3,
    model_dir=None,
    bge_python=None,
):
    if (
        not isinstance(question, str)
        or not question.strip()
        or len(question) > MAX_QUESTION_CHARS
    ):
        raise ValueError("问题须为 1–250 字符。")
    if backend not in ("keyword", "bge"):
        raise ValueError("非法检索模式。")
    if type(top_k) is not int or not 1 <= top_k <= kb.GENERATION_TOP_K_MAX:
        raise ValueError(f"生成阶段 Top-K 须为 1–{kb.GENERATION_TOP_K_MAX}。")
    chunks = check_index(index, docs)
    if not chunks:
        return {"status": "EMPTY_KNOWLEDGE_BASE", "backend": backend, "results": []}
    if backend == "keyword":
        return {
            "status": "OK",
            "backend": backend,
            "results": kb.keyword(question, chunks, top_k),
        }
    model = model_dir if model_dir is not None else previous_search.MODEL
    python = bge_python if bge_python is not None else previous_search.BGE_PY
    return previous_search.search(question, chunks, backend, top_k, model, python)


def context_of(results):
    keys = ("chunk_id", "document", "start", "end", "text")
    rows = [{k: row["chunk"][k] for k in keys} for row in results]
    if sum(len(r["text"]) for r in rows) > MAX_CONTEXT_CHARS:
        raise ValueError("检索片段过长，超过1350字符；缩小切分长度或 Top-K。")
    return rows


def f01_transport():
    # 不安装任何东西，以禁用字节码的方式导入已有的学生课程模块。
    path = F01_ROOT / "第1课_第一次调用模型"
    if not (path / "lesson01.py").is_file():
        raise ValueError(
            "同一资料包内缺少 03_项目一_单智能体 文件夹，无法复用本机模型接口；请确认资料包完整解压。"
        )
    sys.dont_write_bytecode = True
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    import lesson01

    return lesson01


def visible(content):
    if not isinstance(content, str):
        return ""
    for tag in ("think", "analysis", "reasoning"):
        content = re.sub(
            r"<" + tag + r"(?:\s[^>]*)?>.*?(?:</" + tag + r">|\Z)",
            "",
            content,
            flags=re.S | re.I,
        )
        if re.search(r"</" + tag + r">", content, re.I):
            content = re.split(r"</" + tag + r">", content, flags=re.I)[-1]
    if "<|channel|>" in content.casefold():
        parts = re.split(r"<\|channel\|>final(?:<\|message\|>)?", content, flags=re.I)
        content = parts[-1] if len(parts) > 1 else ""
    return content.strip()


NOT_CONFIGURED_HINT = (
    "还没有配置本机模型，所以这一步没法生成回答。先按《02_环境准备/说明.md》下载模型，"
    "在资料包根目录运行 .\\run.bat configure 配置一次，再运行 .\\run.bat serve 启动服务（等 READY）；"
    "暂时不想配模型，可以先做本课 demo 或前两课的检索练习。"
)
SERVICE_OFFLINE_HINT = (
    "已配置模型，但本机模型服务没有启动（或端口不对）。请在资料包根目录运行 .\\run.bat serve，"
    "等窗口显示 READY 后再重试；端口要和 configure 时一致。"
)


def _resolve_port(f01, base_url):
    """区分三种情形：未配置模型 / 显式地址非法 / 正常。返回端口或抛 LessonError。"""
    if base_url:
        return f01.base_port(base_url)  # 显式地址非法仍报 BAD_BASE_URL 格式诊断
    if not f01.BASE_URL:
        raise f01.LessonError("MODEL_NOT_CONFIGURED", NOT_CONFIGURED_HINT)
    return f01.base_port(f01.BASE_URL)


def _friendly(error):
    if error.code == "SERVICE_OFFLINE":
        return SERVICE_OFFLINE_HINT
    return str(error)


def check_connection(base_url=None, timeout=5):
    f01 = f01_transport()
    trace = {"http": []}
    try:
        port = _resolve_port(f01, base_url)
        catalog = f01.http_json(port, "/v1/models", None, timeout, trace)
        if (
            not isinstance(catalog, dict)
            or not isinstance(catalog.get("data"), list)
            or not any(
                isinstance(x, dict) and x.get("id") == f01.MODEL
                for x in catalog["data"]
            )
        ):
            raise f01.LessonError(
                "MODEL_MISMATCH",
                "本机模型服务未公开本课指定模型；请确认 serve 启动的是配置好的 Qwen 模型。",
            )
        return {"status": "OK", "url": base_url or f01.BASE_URL, "model": f01.MODEL}
    except f01.LessonError as error:
        return {
            "status": "UNAVAILABLE",
            "reason": error.code,
            "detail": _friendly(error),
        }


def generate(messages, *, base_url=None, timeout=120, schema=None):
    """只向指定回环发一次预测；GET 仅核对别名。HTTP 证据不保存私有推理。"""
    record = {
        "status": "UNAVAILABLE",
        "answer": "",
        "finish_reason": None,
        "http": [],
        "response": None,
    }
    try:
        f01 = f01_transport()
    except (OSError, ValueError, ImportError) as error:
        record["reason"] = str(error)
        return record
    try:
        port = _resolve_port(f01, base_url)
        models = f01.http_json(port, "/v1/models", None, timeout, record)
        if (
            not isinstance(models, dict)
            or not isinstance(models.get("data"), list)
            or not any(
                isinstance(x, dict) and x.get("id") == f01.MODEL for x in models["data"]
            )
        ):
            raise f01.LessonError(
                "MODEL_MISMATCH",
                "本机模型服务未公开本课指定模型；请确认 serve 启动的是配置好的 Qwen 模型。",
            )
        body = {
            "model": f01.MODEL,
            "messages": list(messages),
            "temperature": 0,
            "seed": 20261203,
            "max_tokens": 180,
            "stream": False,
        }
        if schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "grounded_qa",
                    "strict": True,
                    "schema": schema,
                },
            }
        response = f01.http_json(port, "/v1/chat/completions", body, timeout, record)
        picked = response["choices"][0]
        msg = picked["message"]
        answer = visible(msg.get("content"))
        finish = picked.get("finish_reason")
        record.update(
            answer=answer,
            finish_reason=finish,
            response={
                "id": response.get("id"),
                "model": response.get("model"),
                "content": answer,
                "finish_reason": finish,
                "usage": response.get("usage"),
            },
        )
        if msg.get("tool_calls") or not answer or finish != "stop":
            record.update(
                status="INVALID_GENERATION", reason="EMPTY_TRUNCATED_OR_UNEXPECTED_TOOL"
            )
        else:
            record["status"] = "OK"
    except f01.LessonError as error:
        record.update(reason=error.code, detail=_friendly(error))
    except (KeyError, TypeError, IndexError, AttributeError, ValueError):
        record.update(status="INVALID_GENERATION", reason="MALFORMED_RESPONSE")
    finally:
        for step in record["http"]:
            step.pop("raw_body", None)
    return record
