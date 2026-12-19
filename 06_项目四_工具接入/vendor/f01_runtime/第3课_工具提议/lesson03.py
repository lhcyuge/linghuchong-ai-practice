"""第三课：让模型提出只读工具，校验并经人确认后最多执行一次。"""

import argparse
import json
import re
import secrets
import sys
from pathlib import Path

from tools import GROUPS, TOOLS, validate, dispatch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "第1课_第一次调用模型"))
from lesson01 import BASE_URL, MODEL, LessonError, base_port, http_json

SYSTEM = (
    "你是学习助手。只提出一个工具调用，不计算、不猜数值。"
    "平均类问题用计算组平均分的函数；查询有成绩的记录数用计数函数。"
    "明确保留用户说的组名。只使用给的两个工具。"
)
JSON_SYSTEM_PREFIX = "以 JSON 对象返回 name 和 arguments（arguments为对象），只提议一个工具；不是原生调用。"
METHODS = ("native", "json-plan")
BUDGET = 160


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def strict_json(raw):
    def unique(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError("重复 JSON 键")
            out[k] = v
        return out

    def invalid(_):
        raise ValueError("非有限 JSON 值")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def accept_scope(text):
    """有限短句教学语法，只决定能否提问。不会把匹配结果写给模型。"""
    if not isinstance(text, str) or len(text) > 90:
        raise ValueError("只支持短句明确的单组平均或有效成绩条数查询。")
    forms = r"(?:(?:请|帮我)?(?:计算|统计|查看|查询|告诉我|求|算一下|数一下|查一下))?[ ]*([A-Z])组(?:的)?[ ]*(平均分|平均成绩|均分|有效成绩条数|有效成绩记录数|有分数的记录数|有成绩的记录数)(?:是多少|有多少条|有几条|有多少|是多少条|多少条|多少)?"
    m = re.fullmatch(forms, text.strip().rstrip("。？！?.!"), re.ASCII)
    if not m:
        raise ValueError(
            "此输入不属于本课一条单组只读统计；混合意图全部拒绝，未请求模型。"
        )
    g, word = m.groups()
    if g not in GROUPS:
        raise ValueError("CSV 没有该组；未请求模型。")
    return g, (
        "average_score" if word in ("平均分", "平均成绩", "均分") else "count_scores"
    )


def visible(text):
    if not isinstance(text, str):
        return text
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
        p = re.split(r"<\|channel\|>final(?:<\|message\|>)?", text, flags=re.I)
        text = p[-1] if len(p) > 1 else ""
    return text


def request_payload(text, model, mechanism):
    system = (
        SYSTEM
        if mechanism == "native"
        else SYSTEM + "\n" + JSON_SYSTEM_PREFIX + "\n" + compact(TOOLS)
    )
    p = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ],
        "max_tokens": BUDGET,
        "temperature": 0,
        "seed": 20261203,
        "stream": False,
    }
    if mechanism == "native":
        p.update(tools=TOOLS, tool_choice="auto")
    else:
        p["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "tool_choice",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "arguments": {
                            "type": "object",
                            "properties": {"group": {"type": "string"}},
                            "required": ["group"],
                            "additionalProperties": False,
                        },
                    },
                    "required": ["name", "arguments"],
                    "additionalProperties": False,
                },
            },
        }
    return p


def safe_value(x):
    if isinstance(x, str):
        return visible(x)
    if isinstance(x, list):
        return [safe_value(v) for v in x]
    if isinstance(x, dict):
        return {
            k: safe_value(v)
            for k, v in x.items()
            if k.casefold()
            not in {
                "reasoning",
                "reasoning_content",
                "analysis",
                "thinking",
                "private_reasoning",
            }
        }
    return x


def parse_response(response, mechanism, record):
    try:
        answer = response["choices"][0]
        message = answer["message"]
        assert isinstance(message, dict)
    except (KeyError, IndexError, TypeError, AssertionError):
        raise LessonError("INVALID_RESPONSE", "响应缺少预期结构。") from None
    out = {k: response[k] for k in ("id", "model") if k in response}
    record["visible_response"] = {
        **out,
        "finish_reason": answer.get("finish_reason"),
        "content": visible(message.get("content")),
        "tool_calls": safe_value(message.get("tool_calls")),
    }
    expected = "tool_calls" if mechanism == "native" else "stop"
    if answer.get("finish_reason") != expected:
        raise LessonError(
            "INVALID_FINISH_REASON",
            f"{mechanism} 提议须以 {expected} 正常结束，未执行工具。",
        )
    if mechanism == "native":
        calls = message.get("tool_calls")
        if not isinstance(calls, list) or len(calls) != 1:
            raise LessonError(
                "NO_NATIVE_PROPOSAL", "没有收到恰好一个结构化 tool_calls 提议。"
            )
        c = calls[0]
        if (
            not isinstance(c, dict)
            or c != safe_value(c)
            or c.get("type") != "function"
            or not isinstance(c.get("id"), str)
            or not c["id"].strip()
        ):
            raise LessonError(
                "INVALID_NATIVE_PROPOSAL", "工具提议缺少有效的调用编号或类型。"
            )
        fn = c.get("function")
        if (
            not isinstance(fn, dict)
            or set(fn) != {"name", "arguments"}
            or not isinstance(fn["arguments"], str)
        ):
            raise LessonError(
                "INVALID_NATIVE_PROPOSAL", "工具调用的 function/arguments 格式无效。"
            )
        try:
            args = strict_json(fn["arguments"])
        except (ValueError, TypeError):
            raise LessonError(
                "INVALID_ARGUMENT_JSON", "工具参数不是严格 JSON。"
            ) from None
        return {"id": c["id"], "name": fn["name"], "arguments": args}
    if message.get("tool_calls"):
        raise LessonError(
            "UNEXPECTED_NATIVE_OUTPUT", "JSON 计划模式不把返回 tool_calls 当计划。"
        )
    try:
        obj = strict_json(visible(message.get("content")))
        if not isinstance(obj, dict) or set(obj) != {"name", "arguments"}:
            raise ValueError("plan")
    except (ValueError, TypeError):
        raise LessonError(
            "INVALID_JSON_PLAN", "没有可解析的 JSON 工具选择计划。"
        ) from None
    return {"id": None, **obj}


def ask(text, base, model, mechanism, timeout, record):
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
            raise LessonError("MODEL_MISMATCH", "本机服务未标明选定模型。")
        val = http_json(
            port,
            "/v1/chat/completions",
            request_payload(text, model, mechanism),
            timeout,
            {"http": steps},
        )
        return parse_response(val, mechanism, record)
    finally:
        record["http"] = [
            {
                k: v
                for k, v in x.items()
                if k in ("method", "path", "request", "http_status", "elapsed_ms")
            }
            for x in steps
        ]
        record["model_post_attempts"] = sum(x.get("method") == "POST" for x in steps)
        record["role_tool_posts"] = sum(
            any(
                m.get("role") == "tool"
                for m in (x.get("request") or {}).get("messages", [])
            )
            for x in steps
        )


class Approval:
    """确认只绑定当前已校验的不可变计划，并恰好可消费一次。"""

    def __init__(self, name, args):
        self._plan = (name, compact(validate(name, args)))
        self._key = None
        self.calls = 0
        self.used = False

    @property
    def preview(self):
        return {"name": self._plan[0], "arguments": strict_json(self._plan[1])}

    def authorize(self, text):
        if text.strip() != "确认" or self.used:
            return None
        self._key = secrets.token_hex(12)
        return self._key

    def execute(self, key):
        if not self._key or key != self._key or self.used:
            return None
        self._key = None
        self.used = True
        plan = self.preview
        validate(plan["name"], plan["arguments"])
        self.calls += 1
        return dispatch(plan["name"], plan["arguments"])


def submit(text, args, record, confirm=input):
    if not text and not args.demo:
        return "USER_EXIT"
    if text in ("/exit", "退出") and not args.demo:
        return "USER_EXIT"
    if args.demo:
        proposal = {"id": None, "name": "average_score", "arguments": {"group": "A"}}
        group, matched = "A", "average_score"
    else:
        try:
            group, matched = accept_scope(text)
        except ValueError as error:
            record.update(reason=str(error), validation="REQUEST_SCOPE_REJECTED")
            print("程序拒绝：" + str(error))
            return "REQUEST_SCOPE_REJECTED"
        try:
            proposal = ask(
                text, args.base_url, args.model, args.method, args.timeout, record
            )
        except LessonError as error:
            record.update(reason=str(error), provider_status=error.code)
            print("模型不可用或提议无法解析：" + str(error))
            return (
                "UNAVAILABLE"
                if error.code
                in (
                    "SERVICE_OFFLINE",
                    "TIMEOUT",
                    "HTTP_ERROR",
                    "CONNECTION_ERROR",
                    "MODEL_MISMATCH",
                )
                else "INVALID_PROPOSAL"
            )
    record["proposal"] = safe_value(proposal)
    print("模型原始提议（DEMO 时是预设）：" + compact(record["proposal"]))
    try:
        clean = validate(proposal["name"], proposal["arguments"])
        if proposed_mismatch(proposal, clean, matched, group):
            raise ValueError("真实提议与明确原问题的指标或组别不符；不会自动修正。")
        approval = Approval(proposal["name"], clean)
    except (KeyError, TypeError, ValueError) as error:
        record.update(reason=str(error), validation="REJECTED")
        print("程序拒绝工具提议：" + str(error))
        return "VALIDATION_REJECTED"
    record["validation"] = "APPROVED_PLAN_WAIT_CONFIRMATION"
    print("校验通过，待确认的只读计划：" + compact(approval.preview))
    try:
        entry = confirm("输入“确认”才执行；其他文字、空行或退出均取消：")
    except (EOFError, KeyboardInterrupt):
        entry = ""
    key = approval.authorize(entry)
    try:
        result = approval.execute(key)
    finally:
        record["actual_tool_calls"] = approval.calls
    if result is None:
        print("已取消；实际工具调用 0。")
        return "USER_CANCELLED"
    record["result"] = result
    print("Python 工具结果：" + compact(result))
    return "EXECUTED"


def proposed_mismatch(p, canonical, matched, group):
    # 守门只能否决，不把解释、默认参数或规则候选送回模型。
    return p["name"] != matched or canonical.get("group") != group


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start-model", action="store_true")
    ap.add_argument("--method", choices=METHODS, default="native")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--trace")
    ap.add_argument("--base-url", default=BASE_URL)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--timeout", type=float, default=120.0)
    args = ap.parse_args()
    if args.start_model:
        from student_config import serve_current

        return serve_current()
    dest = None
    if args.trace:
        dest = (HERE / args.trace).resolve()
        if not dest.is_relative_to(HERE) or dest.suffix != ".jsonl":
            print("证据文件必须在本课目录内并用 .jsonl。")
            return 2
    a = {
        "mode": "DEMO" if args.demo else "LOCAL_MODEL",
        "mechanism": "PRESET_NOT_INFERENCE" if args.demo else args.method,
        "endpoint_provenance": "DEFAULT_LOOPBACK"
        if args.base_url == BASE_URL
        else "CUSTOM_LOOPBACK_NOT_ATTESTED",
        "actual_tool_calls": 0,
        "model_post_attempts": 0,
        "role_tool_posts": 0,
        "http": [],
    }
    try:
        if not args.demo:
            base_port(args.base_url)
            if not 0 < args.timeout <= 300:
                raise LessonError("BAD_TIMEOUT", "无效超时。")
        print(
            "[DEMO｜仅预设，不调用模型]"
            if args.demo
            else "[LOCAL_MODEL｜" + args.method + "｜只允许本机]"
        )
        if args.demo:
            text = "计算A组平均分"
            print("预设问题：" + text)
        else:
            try:
                text = input(
                    "输入一个明确需求，例如“计算A组平均分”；空行或“退出”结束："
                ).strip()
            except (EOFError, KeyboardInterrupt):
                text = ""
        a["question"] = text
        a["status"] = submit(text, args, a)
    except (LessonError, OSError, ValueError, RuntimeError) as error:
        a.update(status="UNAVAILABLE", reason=str(error))
        print("UNAVAILABLE：" + str(error))
    if args.debug:
        print(json.dumps(a, ensure_ascii=False, indent=2))
    if dest:
        with dest.open("a", encoding="utf8") as f:
            f.write(compact(a) + "\n")
    return (
        2
        if a["status"] in ("UNAVAILABLE", "INVALID_PROPOSAL", "VALIDATION_REJECTED")
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
