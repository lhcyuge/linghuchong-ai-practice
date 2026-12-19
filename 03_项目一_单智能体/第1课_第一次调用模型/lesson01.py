"""第一课：一次真实本机 HTTP 问答。没有多轮、工具或 Agent 循环。"""

import argparse
import http.client
import json
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from student_config import endpoint

BASE_URL = endpoint()
MODEL = "qwen3-4b-q4-k-m"
SYSTEM = "你是学习助手。请用简洁的中文回答。"
MAX_TOKENS = 96
HERE = Path(__file__).resolve().parent


class LessonError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def base_port(base_url):
    """不用环境代理，不接受其他主机、账户、路径、查询或跳转。"""
    try:
        u = urlsplit(base_url)
        port = u.port
    except ValueError:
        raise LessonError(
            "BAD_BASE_URL", "地址无效。请使用 http://127.0.0.1:端口。"
        ) from None
    if (
        u.scheme != "http"
        or not port
        or u.netloc != f"127.0.0.1:{port}"
        or u.path not in ("", "/", "/v1", "/v1/")
        or u.query
        or u.fragment
    ):
        raise LessonError(
            "BAD_BASE_URL", "本课只允许 http://127.0.0.1:端口（可带 /v1），不连接云端。"
        )
    return port


def http_json(port, path, payload, timeout, trace):
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    method = "GET" if body is None else "POST"
    evidence = {"method": method, "path": path, "request": payload}
    trace["http"].append(evidence)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    start = time.perf_counter()
    try:
        conn.request(
            method,
            path,
            body,
            {"Content-Type": "application/json; charset=utf-8"} if body else {},
        )
        response = conn.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        evidence.update(
            http_status=response.status, raw_body=raw.decode("utf-8", "replace")
        )
        if response.status != 200:
            raise LessonError(
                "HTTP_ERROR",
                f"本机服务返回 HTTP {response.status}。请核对终端中的服务日志。",
            )
        if not raw.strip():
            raise LessonError("EMPTY_RESPONSE", "服务返回空响应，没有可显示的答案。")
        if len(raw) > 2 * 1024 * 1024:
            raise LessonError("INVALID_RESPONSE", "响应超过本课可读大小。")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            raise LessonError(
                "INVALID_RESPONSE", "服务返回的不是有效 UTF-8 JSON。"
            ) from None
    except (TimeoutError, socket.timeout):
        raise LessonError(
            "TIMEOUT", "等候本机服务超时。请确认服务已就绪，或适当延长 --timeout。"
        ) from None
    except ConnectionRefusedError:
        raise LessonError(
            "SERVICE_OFFLINE", "模型服务没有启动或端口不对。请先运行 run.bat serve。"
        ) from None
    except (OSError, http.client.HTTPException):
        raise LessonError(
            "CONNECTION_ERROR", "本机连接中断。请查看服务终端，再重新发起一次。"
        ) from None
    finally:
        evidence["elapsed_ms"] = (time.perf_counter() - start) * 1000
        conn.close()


def ask_once(question, base_url, model, timeout, trace):
    port = base_port(base_url)
    models = http_json(port, "/v1/models", None, timeout, trace)
    if not isinstance(models, dict) or not isinstance(models.get("data"), list):
        raise LessonError("INVALID_RESPONSE", "无法读懂服务返回的模型列表。")
    available = [
        m.get("id")
        for m in models["data"]
        if isinstance(m, dict) and isinstance(m.get("id"), str)
    ]
    if not available:
        raise LessonError("INVALID_RESPONSE", "模型列表没有可识别的模型名称。")
    if model not in available:
        raise LessonError(
            "MODEL_MISMATCH", f"模型名称不匹配。当前服务显示：{'、'.join(available)}。"
        )
    # 学生重点看这里：角色、问题、模型、输出预算进入 JSON。
    request = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": question},
        ],
        "max_tokens": MAX_TOKENS,
        "temperature": 0,
        "seed": 20261203,
        "stream": False,
    }
    result = http_json(port, "/v1/chat/completions", request, timeout, trace)
    # choices 的第一项是本轮回答，不拼接历史消息。
    try:
        chosen = result["choices"][0]
        content = chosen["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise LessonError(
            "INVALID_RESPONSE", "响应缺少 choices[0].message.content。"
        ) from None
    if content is None or (isinstance(content, str) and not content.strip()):
        raise LessonError(
            "EMPTY_RESPONSE", "模型没有返回可显示的正文。可以缩短问题再试。"
        )
    if not isinstance(content, str):
        raise LessonError("INVALID_RESPONSE", "返回正文不是文本。")
    trace.update(
        answer=content,
        finish_reason=chosen.get("finish_reason"),
        usage=result.get("usage"),
    )
    return content


def append_trace(file_name, trace):
    if not file_name:
        return
    path = (HERE / file_name).resolve()
    if not path.is_relative_to(HERE) or path.suffix != ".jsonl":
        raise LessonError("BAD_TRACE", "日志须为本课目录下的 .jsonl 文件。")
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(trace, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=BASE_URL)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--question", help="一次性问题；不传则在终端询问")
    parser.add_argument(
        "--timeout", type=float, default=120.0, help="每个 HTTP 请求的等候秒数"
    )
    parser.add_argument("--demo", action="store_true", help="只读预设答案，不访问服务")
    parser.add_argument("--trace", help="可选：本课目录内 JSONL 记录；勿用真实个人数据")
    args = parser.parse_args()
    trace = {"mode": "DEMO" if args.demo else "LOCAL_MODEL", "http": []}
    started = time.perf_counter()
    code = 0
    try:
        if not 0 < args.timeout <= 300:
            raise LessonError("BAD_TIMEOUT", "--timeout 必须在 0 至 300 秒内且大于0。")
        if args.demo:
            trace.update(
                status="DEMO",
                question="什么是栈？",
                answer="栈遵循后进先出，例如把同款盘子叠放。",
            )
            print(
                "[DEMO｜预设文本｜未调用模型]\n问："
                + trace["question"]
                + "\n答："
                + trace["answer"]
            )
        else:
            q = (
                args.question
                if args.question is not None
                else input("输入一个中文问题（空行或“退出”结束）：")
            )
            q = q.strip()
            trace.update(question=q, base_url=args.base_url, model=args.model)
            if not q or q in ("退出", "/exit"):
                trace["status"] = "USER_EXIT"
                print("已退出，未调用模型。")
            elif len(q) > 300:
                raise LessonError("INPUT_LIMIT", "本课问题最多300字。")
            else:
                answer = ask_once(q, args.base_url, args.model, args.timeout, trace)
                trace["status"] = "SUCCESS"
                print("[LOCAL_MODEL｜真实本机模型]\n答：" + answer)
                if trace.get("finish_reason") == "length":
                    print("已到输出长度上限，正文可能未说完。")
    except (EOFError, KeyboardInterrupt):
        trace["status"] = "USER_EXIT"
        print("\n已结束。")
    except LessonError as error:
        trace.update(status=error.code, error=str(error))
        print("未获得模型回答：" + str(error))
        code = 2
    trace["total_ms"] = (time.perf_counter() - started) * 1000
    try:
        append_trace(args.trace, trace)
    except (LessonError, OSError) as error:
        print("证据文件未写入：" + str(error))
        return 2
    return code


if __name__ == "__main__":
    raise SystemExit(main())
