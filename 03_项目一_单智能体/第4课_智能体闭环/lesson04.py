"""有界单 Agent：先提议和确认，再让模型读取真实工具结果。"""

import argparse
import hashlib
import re
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "第3课_工具提议"))
from lesson03 import (
    BASE_URL,
    MODEL,
    LessonError,
    TOOLS,
    accept_scope,
    base_port,
    compact,
    http_json,
    parse_response,
    visible,
)
import tools

SYSTEM = (
    "你是成绩统计助手。对最后一个用户的明确问题，只提出一个原生工具调用。"
    "如果最后一条消息是当前任务的工具结果，则不再调用工具；只依据该结果回答一条中文自然语言。"
    "正常结果只用以下格式之一：某组平均分为x分。或某组有效成绩记录数为x条。"
    "其中组别、统计类型和数字是格式示例，必须用本轮实际工具结果替换。"
    "如果当前工具结果status是UNDEFINED，回答：C组平均分无定义。组别同样以当前工具结果为准。"
    "不要输出标题、Markdown、推理过程、解释或其他句子。"
)
FIXTURES = {key: HERE / "fixtures" / f"scores_{key}.csv" for key in ("A", "B")}
MAX_MODEL = 2
MAX_TOOL = 1
MAX_HISTORY = 3
DEMO_QUESTION = "计算A组平均分"


def transport(port, path, payload, timeout, record):
    try:
        return http_json(port, path, payload, timeout, record)
    finally:
        # 沿用的 HTTP 传输只在内存里保留原始响应，不写入本课 trace。
        for step in record["http"]:
            step.pop("raw_body", None)


def check_model(port, model, timeout, record):
    data = transport(port, "/v1/models", None, timeout, record)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("data"), list)
        or not any(
            isinstance(item, dict) and item.get("id") == model for item in data["data"]
        )
    ):
        raise LessonError("MODEL_MISMATCH", "当前服务未公布指定模型。")


def post(messages, final, args, record):
    if record["model_posts"] >= MAX_MODEL:
        raise LessonError("MODEL_LIMIT", "已达到两次模型请求上限。")
    if final and not (record["model_posts"] == 1 and record["executions"] == 1):
        raise LessonError("ORDER_ERROR", "工具未执行，不能生成最终回答。")
    payload = dict(
        model=args.model,
        messages=list(messages),
        max_tokens=160,
        temperature=0,
        seed=20261203,
        stream=False,
        tools=TOOLS,
        tool_choice="none" if final else "auto",
    )
    record["model_posts"] += 1
    return transport(
        base_port(args.base_url), "/v1/chat/completions", payload, args.timeout, record
    )


def execute_once(name, args, fixture_key, record):
    if record["executions"] >= MAX_TOOL or record.get("confirmed") is not True:
        raise LessonError(
            "TOOL_LIMIT_OR_UNCONFIRMED", "无有效确认或达到单轮一次执行上限。"
        )
    clean = tools.validate(name, args)
    selected = FIXTURES[fixture_key]
    original = tools.FIXTURE
    record["executions"] += 1
    record["fixture_sha256"] = hashlib.sha256(selected.read_bytes()).hexdigest()
    try:
        tools.FIXTURE = (
            selected  # 复用第三课函数，仅在这次同步只读调用中切换固定教学副本。
        )
        return tools.dispatch(name, clean)
    finally:
        tools.FIXTURE = original


def first(response, group, expected, record):
    evidence = {}
    try:
        plan = parse_response(response, "native", evidence)
    finally:
        record["first_response"] = evidence.get("visible_response")
    raw = record["first_response"]
    if raw["finish_reason"] != "tool_calls":
        raise LessonError("INVALID_PROPOSAL", "缺少原生工具停止原因。")
    clean = tools.validate(plan["name"], plan["arguments"])
    if plan["name"] != expected or clean["group"] != group:
        raise ValueError("模型提议与明确的原请求不符。")
    message = {
        "role": "assistant",
        "content": raw["content"],
        "tool_calls": raw["tool_calls"],
    }
    return plan, message


def final_response(response, record):
    try:
        choice = response["choices"][0]
        message = choice["message"]
        assert isinstance(message, dict)
    except (KeyError, IndexError, TypeError, AssertionError):
        raise LessonError("INVALID_FINAL", "最终响应结构无效。") from None
    from lesson03 import safe_value

    answer = visible(message.get("content"))
    record["final_response"] = {
        "id": response.get("id"),
        "model": response.get("model"),
        "content": answer,
        "finish_reason": choice.get("finish_reason"),
        "tool_calls": safe_value(message.get("tool_calls")),
    }
    calls = message.get("tool_calls")
    if calls not in (None, []) or choice.get("finish_reason") == "tool_calls":
        raise LessonError(
            "EXTRA_TOOL_REJECTED", "最终阶段出现额外工具提议，已终止，不执行。"
        )
    if (
        choice.get("finish_reason") != "stop"
        or not isinstance(answer, str)
        or not answer.strip()
    ):
        raise LessonError("INVALID_FINAL", "最终回答为空、截断或未正常停止。")
    return answer


def check_answer(answer, name, result):
    """只核对本课单句白名单格式，不是开放文本事实核查。"""
    group, value = result["group"], result["result"]
    if value is None:
        return name == "average_score" and bool(
            re.fullmatch(rf"{group}\s*组平均分(?:为|是)?无定义[。.]?", answer.strip())
        )
    if name == "average_score":
        pattern = rf"{group}\s*组(?:的)?平均(?:分|成绩)(?:为|是|[:：])\s*([0-9]+(?:\.[0-9]+)?)\s*分?[。.]?"
    else:
        pattern = rf"{group}\s*组(?:的)?有效成绩(?:记录)?(?:数|数量)?(?:为|是|[:：])\s*([0-9]+)\s*(?:条|个)[。.]?"
    match = re.fullmatch(pattern, answer.strip())
    return bool(match and Decimal(match[1]) == Decimal(str(value)))


class Session:
    def __init__(self):
        self.rounds = []

    def messages(self):
        return [{"role": "system", "content": SYSTEM}] + [
            msg for task in self.rounds for msg in task
        ]

    def commit(self, task):
        self.rounds = (self.rounds + [task])[-MAX_HISTORY:]

    def clear(self):
        self.rounds.clear()


def solve(question, args, session, record, confirm=input, show=print):
    """一次有界循环：两次推理、一次确认/执行；只有完整正确任务提交会话。"""
    from lesson03 import safe_value

    record.update(
        mode="DEMO" if args.demo else "LOCAL_MODEL",
        question=question,
        fixture=args.fixture,
        model_posts=0,
        executions=0,
        confirmed=False,
        fallback="NOT_NEEDED",
        http=[],
        history_before=len(session.rounds),
    )
    user = {"role": "user", "content": question}
    messages = session.messages() + [user]
    try:
        group, expected = accept_scope(question)
    except ValueError:
        return "SCOPE_REJECTED"
    try:
        if args.demo:
            raw_id = "DEMO-NOT-NATIVE"
            demo_call = {
                "id": raw_id,
                "type": "function",
                "function": {"name": "average_score", "arguments": '{"group":"A"}'},
            }
            proposal = {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {"content": None, "tool_calls": [demo_call]},
                    }
                ]
            }
            show("DEMO 步骤1：预设提议，不请求模型。")
        else:
            check_model(base_port(args.base_url), args.model, args.timeout, record)
            show("模型请求 1/2：提出工具，不携带程序解析出的答案。")
            proposal = post(messages, False, args, record)
        plan, assistant_call = first(proposal, group, expected, record)
    except (LessonError, ValueError, OSError) as exc:
        record["failure"] = getattr(exc, "code", str(exc))
        show("本机请求或工具提议无法使用：" + str(exc))
        return "PROPOSAL_REJECTED" if record.get("first_response") else "UNAVAILABLE"
    record["proposal"] = safe_value(plan)
    show("工具提议：" + compact(record["proposal"]))
    show("校验通过（只读白名单、组别及统计类型一致）。")
    try:
        record["confirmed"] = (
            confirm("输入「确认」执行；其他输入取消：").strip() == "确认"
        )
    except (EOFError, KeyboardInterrupt):
        pass
    if not record["confirmed"]:
        return "USER_CANCELLED"
    try:
        result = execute_once(plan["name"], plan["arguments"], args.fixture, record)
    except (LessonError, ValueError, OSError, RuntimeError) as exc:
        record["failure"] = getattr(exc, "code", str(exc))
        return "TOOL_FAILED"
    record["python_result"] = result
    show("Python 工具真实结果：" + compact(result))
    tool = {"role": "tool", "tool_call_id": plan["id"], "content": compact(result)}
    record["tool_message"] = tool
    if args.demo:
        show("DEMO 步骤2：展示 tool 反馈结构：" + compact(tool))
        show("DEMO 最终展示：数据已计算；本轮没有模型自然语言回答。")
        return "DEMO_COMPLETE"
    show("模型请求 2/2：回传 tool 消息（只生成回答，禁用再调用）。")
    try:
        response = post(messages + [assistant_call, tool], True, args, record)
        answer = final_response(response, record)
    except (LessonError, ValueError, OSError) as exc:
        record["failure"] = getattr(exc, "code", str(exc))
        record["fallback"] = "PYTHON_RESULT_RETAINED"
        show("计算已完成，最终生成失败或被拦截。不会重算。")
        return "FINAL_FAILED"
    show("模型原始回答：" + answer)
    ok = check_answer(answer, plan["name"], result)
    record["consistency"] = ok
    show(
        "有限一致性检查："
        + ("通过。" if ok else "不一致或超出限定格式；保留上方 Python 结果。")
    )
    if not ok:
        record["fallback"] = "PYTHON_RESULT_RETAINED"
        return "FINAL_INCONSISTENT"
    session.commit(
        [user, assistant_call, tool, {"role": "assistant", "content": answer}]
    )
    return "COMPLETE"


def selfcheck():
    assert all(p.is_file() for p in FIXTURES.values())
    assert len(TOOLS) == 2 and len(Session().messages()) == 1
    tools._vendor()
    print(
        "SELF_CHECK_OK Python",
        sys.version.split()[0],
        "；固定合成 CSV、本地接口及 B0 引擎可用。",
    )


def options():
    ap = argparse.ArgumentParser(description=__doc__)
    for flag in ("start-model", "selfcheck", "check-model", "demo", "debug"):
        ap.add_argument("--" + flag, action="store_true")
    ap.add_argument("--fixture", choices=FIXTURES, default="A")
    ap.add_argument("--trace")
    ap.add_argument("--base-url", default=BASE_URL)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--timeout", type=float, default=120.0)
    return ap.parse_args()


def main():
    args = options()
    if args.start_model:
        from student_config import serve_current

        return serve_current()
    if args.selfcheck:
        selfcheck()
        return 0
    try:
        if not 0 < args.timeout <= 300:
            raise ValueError("超时设置无效。")
        port = base_port(args.base_url)
        if args.check_model:
            check_model(port, args.model, args.timeout, {"http": []})
            print("MODEL_CONNECTION_OK", args.model)
            return 0
        dest = (HERE / args.trace).resolve() if args.trace else None
        if dest and (not dest.is_relative_to(HERE) or dest.suffix != ".jsonl"):
            raise ValueError("日志只能写入本课目录内的 .jsonl 文件。")
    except (LessonError, ValueError) as exc:
        print("UNAVAILABLE：" + str(exc))
        return 2
    session = Session()
    status = None
    print("[DEMO：预设，非推理]" if args.demo else "[LOCAL_MODEL：原生工具闭环]")
    while True:
        try:
            question = (
                DEMO_QUESTION
                if args.demo
                else input("明确统计需求；/history、/clear、/exit：").strip()
            )
        except (EOFError, KeyboardInterrupt):
            break
        if not question or question == "/exit":
            break
        if question == "/clear":
            session.clear()
            print("历史已清空；System 保留。")
            continue
        if question == "/history":
            print(
                compact(session.messages())
                if args.debug
                else f"已保存 {len(session.rounds)} 个完整任务轮。"
            )
            continue
        record = {}
        status = solve(question, args, session, record)
        record.update(status=status, history_after=len(session.rounds))
        print("任务状态：" + status)
        if args.debug:
            print(compact(record))
        if dest:
            with dest.open("a", encoding="utf-8") as file:
                file.write(compact(record) + "\n")
        if args.demo:
            break
    return (
        2
        if status
        in (
            "TOOL_FAILED",
            "FINAL_FAILED",
            "FINAL_INCONSISTENT",
            "UNAVAILABLE",
            "PROPOSAL_REJECTED",
        )
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
