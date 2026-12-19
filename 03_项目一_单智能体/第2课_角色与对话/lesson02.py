"""第二课：应用把有界对话历史随每次本机请求发送。"""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "第1课_第一次调用模型"))
# 复用相邻已验收课的本地 HTTP/异常处理；-B 禁止生成 pycache。
from lesson01 import BASE_URL, MODEL, MAX_TOKENS, LessonError, base_port, http_json

ROLES = {
    "tutor": "你是计算机专业课学习助手。用简明中文直接解释关键概念；如用户要求回忆信息，只依据本次消息。",
    "interviewer": "你是计算机考研模拟面试官。遇到专业概念考题，先用简明中文提出一道针对该概念的追问，不直接代答。若用户明确询问自己此前提供的信息，按消息回答。",
}
DEFAULT_TURNS = 3


def outgoing(role, history, question):
    return [
        {"role": "system", "content": ROLES[role]},
        *history,
        {"role": "user", "content": question},
    ]


def visible(text):
    # 不打印、不保存模型返回的 reasoning 字段或内联的 think 块。
    if not isinstance(text, str):
        raise LessonError("INVALID_RESPONSE", "模型返回正文不是文本。")
    for name in ("think", "analysis", "reasoning"):
        text = re.sub(
            r"<" + name + r"(?:\s[^>]*)?>.*?(?:</" + name + r">|\Z)",
            "",
            text,
            flags=re.S | re.I,
        )
        if re.search(r"</" + name + r">", text, re.I):
            text = re.split(r"</" + name + r">", text, flags=re.I)[-1]
    if "<|channel|>" in text.lower():
        prefix = re.split(r"<\|channel\|>final(?:<\|message\|>)?", text, flags=re.I)
        text = prefix[-1] if len(prefix) > 1 else ""
    text = text.strip()
    if not text:
        raise LessonError("EMPTY_RESPONSE", "服务未返回可见回答，不保存本轮。")
    return text


def chat_request(messages, base, model, timeout, trace):
    """同一个Qwen；每轮一次真正 POST。GET 只是核对模型名。"""
    port = base_port(base)
    steps = []
    try:
        data = http_json(port, "/v1/models", None, timeout, {"http": steps})
        names = (
            [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
            if isinstance(data, dict) and isinstance(data.get("data"), list)
            else []
        )
        if model not in names:
            raise LessonError(
                "MODEL_MISMATCH", "模型名称不匹配。请确认本机服务已加载本课模型。"
            )
        request = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "seed": 20261203,
            "max_tokens": MAX_TOKENS,
            "stream": False,
        }
        result = http_json(
            port, "/v1/chat/completions", request, timeout, {"http": steps}
        )
        try:
            first = result["choices"][0]
            raw_content = first["message"]["content"]
        except (TypeError, KeyError, IndexError):
            raise LessonError(
                "INVALID_RESPONSE", "本机JSON缺少 choices[0].message.content。"
            ) from None
        reply = visible(raw_content)
        trace["response_visible"] = {
            "id": result.get("id"),
            "model": result.get("model"),
            "choices": [
                {
                    "message": {"role": "assistant", "content": reply},
                    "finish_reason": first.get("finish_reason"),
                }
            ],
            "usage": {
                k: v
                for k, v in (result.get("usage") or {}).items()
                if k in ("prompt_tokens", "completion_tokens", "total_tokens")
                and type(v) is int
            }
            if isinstance(result.get("usage"), dict)
            else None,
        }
        return reply
    finally:
        # 项目一第 1 课会在内存里保留原始 HTTP 响应；本课只保存元数据
        # 和上面明确选出的可见回答，不保存原始响应体。
        trace["http"] = [
            {
                k: v
                for k, v in i.items()
                if k in ("method", "path", "request", "http_status", "elapsed_ms")
            }
            for i in steps
        ]


def record(dest, entry):
    if dest is not None:
        with dest.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def trace_path(path):
    if path is None:
        return None
    p = (HERE / path).resolve()
    if not p.is_relative_to(HERE) or p.suffix != ".jsonl":
        raise LessonError("BAD_TRACE", "证据须在本课目录，扩展名 .jsonl。")
    return p


def offline_demo(history):
    return (
        "预设演示：这是后续一轮，程序已保留此前的对话。"
        if history
        else "预设演示：这是开头一轮，程序暂未保留历史。"
    )


def run(args):
    mode = "DEMO" if args.demo else "LOCAL_MODEL"
    trace = trace_path(args.trace)
    role = args.role
    history = []
    last = None
    print(
        f"[{mode}] "
        + ("预设示范，不调用模型。" if args.demo else "真实本机，应用随消息重发历史。")
    )
    print(
        "角色 tutor=学习助手 / interviewer=模拟面试官；命令 /history /clear /role /exit。"
    )
    while True:
        try:
            q = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            q = "/exit"
        if q == "/exit":
            record(
                trace,
                {"mode": mode, "event": "EXIT", "role": role, "retained": history},
            )
            print("本次聊天已结束；模型服务需在启动窗口另行关闭。")
            return 0
        if not q:
            record(
                trace,
                {
                    "mode": mode,
                    "event": "EMPTY_INPUT",
                    "role": role,
                    "retained": history,
                },
            )
            print("请输入问题；空输入未发送。")
            continue
        if q == "/history":
            shown = {
                "role": role,
                "last_request": last,
                "next_system": ROLES[role],
                "next_retained_messages": history,
                "complete_turn_limit": args.turns,
            }
            print(json.dumps(shown, ensure_ascii=False, indent=2))
            record(trace, {"mode": mode, "event": "HISTORY", **shown})
            continue
        if q == "/clear":
            history = []
            last = None
            record(
                trace,
                {"mode": mode, "event": "CLEAR", "role": role, "retained": history},
            )
            print("已清空会话，保留当前角色。")
            continue
        if q == "/role" or q.startswith("/role "):
            selection = q.partition(" ")[2].strip()
            if selection in ROLES:
                role = selection
                history = []
                last = None
                record(
                    trace,
                    {"mode": mode, "event": "ROLE", "role": role, "retained": history},
                )
                print(f"当前角色：{role}；旧会话和上次请求视图已清空。")
            else:
                print(f"当前角色：{role}。用 /role tutor 或 /role interviewer 切换。")
            continue
        if q.startswith("/"):
            print("未识别命令，未发送。")
            continue
        if len(q) > 250:
            print("每个问题最多250字，未发送。")
            continue

        messages = outgoing(role, history, q)
        row = {
            "mode": mode,
            "event": "TURN",
            "role": role,
            "messages": messages,
            "retained_before": history,
            "http": [],
        }
        try:
            reply = (
                offline_demo(history)
                if args.demo
                else chat_request(
                    messages, args.base_url, args.model, args.timeout, row
                )
            )
        except LessonError as error:
            row.update(status=error.code, error=str(error), retained_after=history)
            actually_sent = any(i.get("method") == "POST" for i in row["http"])
            last = (
                {"status": "POST_ATTEMPT_FAILED", "messages": messages}
                if actually_sent
                else last
            )
            record(trace, row)
            print(f"未获得回答，原有历史不变：{error}")
            continue
        # 最关键两行：成功才提交 User+Assistant 完整配对；截断完整旧轮。
        history = (
            history
            + [{"role": "user", "content": q}, {"role": "assistant", "content": reply}]
        )[-2 * args.turns :]
        last = {
            "status": "DEMO_NOT_SENT" if args.demo else "LOCAL_POST_SUCCESS",
            "messages": messages,
        }
        row.update(
            status="SUCCESS" if not args.demo else "DEMO_NOT_INFERENCE",
            answer=reply,
            retained_after=history,
        )
        record(trace, row)
        print(("[DEMO｜预设] " if args.demo else "助手> ") + reply)
        if (
            row.get("response_visible", {}).get("choices", [{}])[0].get("finish_reason")
            == "length"
        ):
            print("达到模型输出上限，本轮可见正文可能未完整。")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role", choices=ROLES, default="tutor")
    p.add_argument("--turns", type=int, choices=range(1, 9), default=DEFAULT_TURNS)
    p.add_argument("--base-url", default=BASE_URL)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--trace", help="本课目录内可选 .jsonl，勿使用真实个人资料")
    p.add_argument("--demo", action="store_true")
    p.add_argument(
        "--start-model", action="store_true", help="仅启动已准入的本机CPU服务"
    )
    a = p.parse_args()
    try:
        if a.start_model:
            # 不改Lesson01：仅把复用模块的日志目的地设为本课目录。
            from student_config import serve_current

            return serve_current()
        if not a.demo:
            base_port(a.base_url)
        if not 0 < a.timeout <= 300:
            raise LessonError("BAD_TIMEOUT", "超时须在 0 到 300 秒之间，且大于0。")
        return run(a)
    except (LessonError, OSError, ValueError, RuntimeError) as error:
        print(f"本课停止：{error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
