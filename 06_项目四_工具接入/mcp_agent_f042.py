"""流程：MCP 动态发现工具 -> 模型原生提议 -> 确认后调用一次 -> 把结果回传给模型。"""

import argparse
import asyncio
import json
import os
import re
import sys
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from decimal import Decimal
from pathlib import Path

from access_policy_f042 import TOOL_FIELDS, authorize, replay, snapshot, syntax
from protocol_settings import COURSES, PROTOCOL, ROOT, require_sdk, version
from stdio_tap_f042 import valid_label

sys.path.insert(0, str(ROOT / "vendor" / "f01_runtime" / "第3课_工具提议"))
from lesson03 import compact, safe_value, strict_json, visible
from lesson01 import BASE_URL, MODEL, LessonError, base_port, http_json

EVIDENCE = ROOT / "evidence_f042"
SYSTEM = (
    "你是虚构课堂只读查询助手。第一次只用一个工具得到答案，不猜测。课程课时使用课程信息工具；"
    "平均分和有效记录用成绩工具；两个工具的数据定义由Host提供。"
    "如果最后一条消息是工具结果，不再调用工具，依据structuredContent仅输出一句中文。"
    "课程只输出「{课程名}课时为{学时}学时。」不要「课程信息」前缀、主题、冒号或列表。"
    "平均分输出「X组平均分为Y分。」空组平均分输出「X组平均分无定义。」计数输出「X组有效成绩记录数为Y条。」"
    "用工具返回的实际课程名、组别及数字替换占位符，不输出推理或其他信息。"
)


def input_scope(question):
    if type(question) is not str or len(question) > 80:
        raise ValueError("OUT_OF_SCOPE")
    q = question.strip().rstrip("？?。！!").replace(" ", "")
    for course in COURSES:
        if re.fullmatch(
            rf"(?:请)?(?:查询|查看|查一下|告诉我)?{course}(?:课程信息|课程时长|课时|是多少学时|多少学时|有多少学时)",
            q,
        ):
            return "get_course_info", {"course": course}
    m = re.fullmatch(
        r"(?:请)?(?:计算|统计|查询|查看|查一下)?([ABC])组(?:的)?(平均分|平均成绩|有效成绩记录数|有效成绩条数|有效成绩数)(?:是多少|有多少|是多少条|有几条)?",
        q,
    )
    if not m:
        raise ValueError("OUT_OF_SCOPE")
    return "get_group_stats", {
        "group": m[1],
        "metric": "average" if m[2] in ("平均分", "平均成绩") else "count",
    }


def conversion(tools, lesson):
    """只接受能完整转发的封闭扁平枚举 Schema，不做近似处理。"""
    accepted = []
    seen = set()
    for t in tools:
        name = t["name"]
        if name not in TOOL_FIELDS or name in seen:
            raise ValueError("UNSUPPORTED_DISCOVERED_TOOL")
        if name not in snapshot(lesson)["allowed_tools"]:
            continue
        seen.add(name)
        schema = t["inputSchema"]
        if (
            not isinstance(schema, dict)
            or set(schema) != {"type", "properties", "required", "additionalProperties"}
            or schema.get("type") != "object"
            or schema.get("additionalProperties") is not False
            or not isinstance(schema["properties"], dict)
            or not isinstance(schema["required"], list)
            or len(schema["required"]) != len(set(schema["required"]))
            or set(schema["required"]) != set(TOOL_FIELDS[name])
            or set(schema["properties"]) != set(TOOL_FIELDS[name])
        ):
            raise ValueError("UNSUPPORTED_SCHEMA")
        for field, allowed in TOOL_FIELDS[name].items():
            p = schema["properties"][field]
            if (
                not isinstance(p, dict)
                or set(p) != {"type", "enum"}
                or p["type"] != "string"
                or not isinstance(p["enum"], list)
                or tuple(p["enum"]) != allowed
            ):
                raise ValueError("UNSUPPORTED_SCHEMA")
        if not isinstance(t.get("description"), str) or not t["description"]:
            raise ValueError("UNSUPPORTED_DESCRIPTION")
        accepted.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": t["description"],
                    "parameters": schema,
                },
            }
        )
    if not accepted:
        raise ValueError("NO_APPROVED_DISCOVERED_TOOLS")
    return accepted


def show(out):
    print(json.dumps(out, ensure_ascii=False, indent=2))


def read_records(file):
    if not file.is_file():
        return []
    rows = []
    for line in file.read_text(encoding="utf8", errors="strict").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            # 子进程诊断里可能有 SDK 输出的非 JSON 日志行，原始 stderr 会保留。
            pass
    return rows


def name_path(label):
    if not valid_label(label):
        raise ValueError("INVALID_TRACE_LABEL")
    return EVIDENCE / label


@asynccontextmanager
async def mcp_session(lesson, label, fixture="normal"):
    from mcp import Client, StdioServerParameters, stdio_client

    folder = name_path(label)
    folder.mkdir(parents=True, exist_ok=True)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-u", str(ROOT / "stdio_tap_f042.py"), lesson, label, fixture],
        env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    with (folder / "client_transport_stderr.log").open("x", encoding="utf8") as err:
        async with AsyncExitStack() as stack:
            async with asyncio.timeout(2.5 if fixture == "timeout" else 12):
                client = await stack.enter_async_context(
                    Client(stdio_client(params, errlog=err), mode="auto")
                )
                if client.protocol_version != PROTOCOL:
                    raise ValueError("MODERN_VERSION_REQUIRED")
            yield client


def configured_endpoint(explicit):
    if explicit:
        return explicit  # base_port 仍会校验是数字形式的 IPv4 回环地址。
    from student_config import configuration

    return f"http://127.0.0.1:{configuration()[3]}"


def model_check(endpoint):
    port = base_port(configured_endpoint(endpoint))
    record = {"http": []}
    try:
        names = http_json(port, "/v1/models", None, 5, record)
        if not isinstance(names, dict) or not any(
            isinstance(x, dict) and x.get("id") == MODEL for x in names.get("data", [])
        ):
            raise LessonError("MODEL_MISMATCH", "本机服务模型别名不是教学版本。")
    finally:
        for step in record["http"]:
            step.pop("raw_body", None)
    return record["http"]


def native_request(endpoint, messages, tools, final, receipt):
    body = {
        "model": MODEL,
        "messages": list(messages),
        "temperature": 0,
        "seed": 20261203,
        "max_tokens": 160,
        "stream": False,
        "tools": tools,
        "tool_choice": "none" if final else "auto",
    }
    try:
        raw = http_json(
            base_port(configured_endpoint(endpoint)),
            "/v1/chat/completions",
            body,
            120,
            receipt,
        )
        choice = raw["choices"][0]
        msg = choice["message"]
        sanitized = {
            "role": "assistant",
            "content": visible(msg.get("content")),
            "tool_calls": safe_value(msg.get("tool_calls")),
        }
        receipt["response"] = {
            "id": raw.get("id"),
            "model": raw.get("model"),
            "finish_reason": choice.get("finish_reason"),
            "message": sanitized,
        }
        usage = raw.get("usage")
        if isinstance(usage, dict):
            receipt["response"]["usage"] = {
                k: v
                for k, v in usage.items()
                if k in ("prompt_tokens", "completion_tokens", "total_tokens")
                and type(v) is int
            }
        if msg.get("tool_calls") != sanitized["tool_calls"]:
            raise ValueError("PRIVATE_OR_MALFORMED_TOOL_CALL")
        return receipt["response"]
    finally:
        for step in receipt["http"]:
            step.pop("raw_body", None)


def proposal(response):
    m = response["message"]
    v = m["tool_calls"]
    if (
        response["finish_reason"] != "tool_calls"
        or not isinstance(v, list)
        or len(v) != 1
    ):
        raise ValueError("NOT_EXACTLY_ONE_NATIVE_CALL")
    c = v[0]
    if (
        not isinstance(c, dict)
        or c.get("type") != "function"
        or not isinstance(c.get("id"), str)
        or not c["id"].strip()
    ):
        raise ValueError("BAD_NATIVE_CALL_ID")
    f = c.get("function")
    if (
        not isinstance(f, dict)
        or set(f) != {"name", "arguments"}
        or not isinstance(f["arguments"], str)
    ):
        raise ValueError("BAD_NATIVE_FUNCTION")
    return f["name"], strict_json(f["arguments"]), c["id"]


def valid_answer(text, name, args, out):
    if not isinstance(text, str) or not isinstance(out, dict):
        return False
    m = None
    if name == "get_course_info":
        title = re.escape(args["course"])
        m = re.fullmatch(
            rf"(?:课程)?[「“]?{title}[」”]?(?:课程)?(?:的)?(?:课时|时长)?(?:为|是|共)\s*(\d+(?:\.\d+)?)\s*学时[。.]?",
            text.strip(),
        )
        return bool(
            m
            and out.get("title") == args["course"]
            and Decimal(m[1]) == Decimal(str(out["duration_hours"]))
        )
    group = args["group"]
    value = out.get("result")
    if value is None:
        return False
    if args["metric"] == "average":
        m = re.fullmatch(
            rf"{group}\s*组(?:的)?平均(?:分|成绩)(?:为|是)\s*([0-9]+(?:\.[0-9]+)?)\s*分[。.]?",
            text.strip(),
        )
    else:
        m = re.fullmatch(
            rf"{group}\s*组(?:的)?有效成绩(?:记录)?(?:数|条数)?(?:为|是)\s*([0-9]+)\s*条[。.]?",
            text.strip(),
        )
    return bool(
        m
        and out.get("group") == group
        and out.get("metric") == args["metric"]
        and Decimal(m[1]) == Decimal(str(value))
    )


def course_fact(text, title, out):
    if any(other in text for other in COURSES if other != title):
        return "MISMATCH"
    hours = re.findall(r"([+-]?\d+(?:\.\d+)?)\s*学时", text)
    if any(Decimal(n) != Decimal(str(out["duration_hours"])) for n in hours):
        return "MISMATCH"
    topics = re.findall(r"主题\s*(?:为|是|[:：])?\s*([^，,。；;.\n]*)", text)
    if any(topic.strip() != out.get("topic") for topic in topics):
        return "MISMATCH"
    if title not in text or not hours:
        return "UNVERIFIED"
    # 只放行已知整句，避免从否定句或附加主张中摘取恰好正确的数字。
    course = re.escape(title)
    prefix = rf"(?:(?:{course})?课程信息\s*[:：]\s*)?{course}(?:课程)?"
    duration = r"\s*(?:(?:的)?(?:课时|时长)?(?:为|是|共|有|[:：])|[，,])\s*\d+(?:\.\d+)?\s*学时"
    suffix = r"(?:\s*[，,]\s*主题\s*(?:为|是|[:：])\s*[^，,。；;.\n]+)?[。.]?"
    return "MATCH" if re.fullmatch(prefix + duration + suffix, text) else "UNVERIFIED"


def stats_fact(text, group, metric, value):
    if any(g != group for g in re.findall(r"([ABC])\s*组", text)):
        return "MISMATCH"
    prefix = rf"{group}\s*组(?:的)?\s*"
    average = r"平均(?:分|成绩)"
    count = r"有效成绩(?:记录)?(?:数|条数|数量)?"
    link = r"\s*(?:为|是|共|[:：])\s*"
    if value is None:
        if re.search(
            r"(?:\d|零)\s*分|平均(?:分|成绩)\s*(?:为|是|共|[:：])?\s*[+-]?\d", text
        ):
            return "MISMATCH"
        missing = r"(?:没有|无)有效成绩"
        form = rf"(?:{average}\s*(?:为|是)?\s*(?:无定义|{missing})|{missing}(?:[，,]\s*{average}无定义)?)"
        return (
            "MATCH" if re.fullmatch(prefix + form + r"[。.]?", text) else "UNVERIFIED"
        )
    if re.search(r"无定义", text) or (
        Decimal(str(value)) != 0 and re.search(r"(?:没有|无)有效成绩", text)
    ):
        return "MISMATCH"
    if metric == "average":
        label, number, unit = average, r"[0-9]+(?:\.[0-9]+)?", "分"
    else:
        label, number, unit = count, r"[0-9]+", "[条个]"
    expected = Decimal(str(value))
    claims = re.findall(rf"([+-]?[0-9]+(?:\.[0-9]+)?)\s*{unit}", text)
    if any(Decimal(n) != expected for n in claims):
        return "MISMATCH"
    match = re.fullmatch(prefix + label + link + rf"({number})\s*{unit}?[。.]?", text)
    if not match:
        return "UNVERIFIED"
    return "MATCH" if Decimal(match[1]) == expected else "MISMATCH"


def assess_answer(text, name, args, out):
    """严格统计沿用 valid_answer；另核对有限的等价句，保留模型原话。"""
    result = {
        "fact_consistency": "UNVERIFIED",
        "format_compliance": "NON_STANDARD",
        "strict_format_pass": False,
        "standard_answer": None,
        "display_source": "MODEL",
    }
    if syntax(name, args) or not isinstance(out, dict):
        return result
    text = text.strip() if isinstance(text, str) else ""
    if name == "get_course_info":
        title = args["course"]
        if out.get("title") != title:
            return result
        hours = out.get("duration_hours")
        if not re.fullmatch(r"\d+(?:\.\d+)?", str(hours)):
            return result
        standard = f"{title}课时为{hours}学时。"
        strict = valid_answer(text, name, args, out)
        fact = "MATCH" if strict else course_fact(text, title, out)
    else:
        group, metric = args["group"], args["metric"]
        if (
            out.get("group") != group
            or out.get("metric") != metric
            or "result" not in out
        ):
            return result
        value = out["result"]
        if value is None:
            if (
                metric != "average"
                or type(out.get("valid_count")) is not int
                or out["valid_count"] != 0
            ):
                return result
            standard = f"{group}组平均分无定义。"
            strict = bool(
                re.fullmatch(rf"{group}\s*组平均分(?:为|是)?无定义[。.]?", text)
            )
        else:
            if metric == "average":
                if out.get("valid_count") == 0 or not re.fullmatch(
                    r"\d+(?:\.\d+)?", str(value)
                ):
                    return result
                standard = f"{group}组平均分为{value}分。"
            else:
                if not re.fullmatch(r"\d+", str(value)):
                    return result
                standard = f"{group}组有效成绩记录数为{value}条。"
            strict = valid_answer(text, name, args, out)
        fact = "MATCH" if strict else stats_fact(text, group, metric, value)
    result.update(
        fact_consistency=fact,
        format_compliance="STRICT" if strict else "NON_STANDARD",
        strict_format_pass=strict,
        standard_answer=standard,
        display_source="MODEL" if strict else "TOOL_RENDERED",
    )
    return result


def exact_confirm():
    try:
        return input("输入「确认」执行；其他输入取消：").strip() == "确认"
    except (EOFError, KeyboardInterrupt):
        return False


def record_base(lesson, label, question):
    return {
        "lesson": lesson,
        "task_id": str(uuid.uuid4()),
        "trace": label,
        "mode": "LOCAL_MODEL_REAL_MCP",
        "question": question,
        "scope": snapshot(lesson),
        "state": "UNAVAILABLE",
        "confirmation": False,
        "policy": "NOT_EVALUATED",
        "validation": "NOT_EVALUATED",
        "model_attempts": [],
        "mcp_execution_attempts": 0,
        "mcp_request_ids": [],
        "model_tool_call_id": None,
        "actual_tool_executions": 0,
    }


def finish_record(task):
    folder = name_path(task["trace"])
    folder.mkdir(parents=True, exist_ok=True)
    wire = read_records(folder / "wire.jsonl")
    diag = read_records(folder / "server_stderr.log")
    task["mcp_request_ids"] = [
        r["message"].get("id")
        for r in wire
        if r["direction"] == "client_to_server"
        and (r["message"] or {}).get("method") == "tools/call"
    ]
    task["mcp_tool_calls_on_wire"] = len(task["mcp_request_ids"])
    task["actual_tool_executions"] = sum(d.get("event") == "TOOL_ENTER" for d in diag)
    task["server_policy_rejections"] = [
        d for d in diag if d.get("event") == "SERVER_POLICY_REJECT"
    ]
    task["owned_lifecycle"] = read_records(folder / "owned_lifecycle.jsonl")
    task["model_posts"] = sum(
        h.get("method") == "POST" for a in task["model_attempts"] for h in a["http"]
    )
    task["model_post_200"] = sum(
        h.get("method") == "POST" and h.get("http_status") == 200
        for a in task["model_attempts"]
        for h in a["http"]
    )
    with (folder / "TASK.json").open("x", encoding="utf8") as f:
        json.dump(task, f, ensure_ascii=False, indent=2)


async def workflow(task, endpoint=None, confirm=exact_confirm, invoke=native_request):
    question, lesson, label = task["question"], task["lesson"], task["trace"]
    try:
        expected = input_scope(question)
    except ValueError as error:
        task.update(state="REJECTED_SCOPE", reason=str(error), validation="REJECTED")
        return
    try:
        async with mcp_session(lesson, label) as client:
            task["protocol"] = client.protocol_version
            async with asyncio.timeout(7):
                result = await client.list_tools()
            catalog = [
                x.model_dump(mode="json", by_alias=True, exclude_none=True)
                for x in result.tools
            ]
            tools = conversion(catalog, lesson)
            task.update(mcp_catalog=catalog, model_tools=tools)
            # 宿主可以在模型提议前就拒绝已知的越界请求，这一步不会授予任何权限。
            pre = authorize(lesson, *expected)
            if pre:
                task.update(
                    state="HOST_POLICY_REJECT",
                    reason=pre,
                    policy="DENY",
                    requested_tool=expected[0],
                    requested_arguments=expected[1],
                    validation="SCOPE_PARSED",
                )
                return
            task["model_get_metadata"] = model_check(endpoint)
            messages = [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": question},
            ]
            a = {"phase": "proposal", "http": []}
            task["model_attempts"].append(a)
            response = invoke(endpoint, messages, tools, False, a)
            name, args, call_id = proposal(response)
            task.update(
                proposed_tool=name, proposed_arguments=args, model_tool_call_id=call_id
            )
            problem = syntax(name, args)
            if (
                problem
                or name not in {x["function"]["name"] for x in tools}
                or (name, args) != expected
            ):
                task.update(
                    state="INVALID_PROPOSAL",
                    reason=problem or "NOT_DISCOVERED_OR_INTENT_MISMATCH",
                    validation="REJECTED",
                )
                return
            task["validation"] = "PASSED"
            denial = authorize(lesson, name, args)
            if denial:
                task.update(state="HOST_POLICY_REJECT", reason=denial, policy="DENY")
                return
            task["policy"] = "ALLOW"
            # 确认只针对这次解析出的提议，确认和调用之间不再经过模型。
            approved = (name, compact(args), call_id)
            print(
                "待确认已校验提议 "
                + compact(
                    {"tool": approved[0], "arguments": args, "scope": task["scope"]}
                ),
                file=sys.stderr,
                flush=True,
            )
            if not confirm():
                task.update(state="USER_CANCELLED", reason="CONFIRMATION_NOT_GRANTED")
                return
            task["confirmation"] = True
            task["mcp_execution_attempts"] = 1
            async with asyncio.timeout(7):
                value = await client.call_tool(approved[0], strict_json(approved[1]))
            task["mcp_result"] = value.model_dump(
                mode="json", by_alias=True, exclude_none=True
            )
            if value.is_error:
                task.update(state="MCP_TOOL_REJECTED", reason="MCP_ERROR_RESULT")
                return
            tool_message = {
                "role": "tool",
                "tool_call_id": approved[2],
                "content": compact(task["mcp_result"]),
            }
            task["tool_feedback"] = tool_message
            b = {"phase": "final", "http": []}
            task["model_attempts"].append(b)
            task["state"] = "FINAL_INCOMPLETE"
            final = invoke(
                endpoint, messages + [response["message"], tool_message], tools, True, b
            )
            raw = final["message"]["content"]
            task["final_raw"] = raw
            if final["finish_reason"] != "stop" or final["message"]["tool_calls"]:
                task.update(
                    state="FINAL_INCOMPLETE", reason="BAD_FINAL_OR_REPEATED_TOOL"
                )
                return
            task.update(assess_answer(raw, name, args, value.structured_content))
            fact = task["fact_consistency"]
            task["answer_agrees_with_tool"] = fact == "MATCH"
            if fact == "MATCH":
                task["state"] = (
                    "COMPLETE"
                    if task["strict_format_pass"]
                    else "COMPLETE_WITH_FORMAT_WARNING"
                )
            else:
                task["state"] = (
                    "FINAL_FACT_MISMATCH" if fact == "MISMATCH" else "FINAL_UNVERIFIED"
                )
    except (
        OSError,
        ImportError,
        LessonError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        TimeoutError,
        ExceptionGroup,
    ) as error:
        if task["state"] == "UNAVAILABLE":
            task["state"] = (
                "INVALID_PROPOSAL"
                if task["model_attempts"] and task["model_attempts"][-1].get("response")
                else "UNAVAILABLE"
            )
        task["reason"] = (
            getattr(error, "code", None) or str(error) or type(error).__name__
        )
    finally:
        # 调用方读完子进程、stderr 和生命周期证据后，再保存审计快照。
        pass


async def probe(task, fixture="normal", direct=None, confirm=exact_confirm):
    lesson, label = task["lesson"], task["trace"]
    task["mode"] = "CONTROLLED_TRANSPORT" if fixture != "normal" else "REAL_MCP_ONLY"
    if direct:
        name, args = direct
        task.update(
            proposed_tool=name,
            proposed_arguments=args,
            validation="FIXED_PROBE",
            policy="ALLOW" if not authorize(lesson, name, args) else "DENY",
        )
        if not confirm():
            task["state"] = "USER_CANCELLED"
            return
        task["confirmation"] = True
    try:
        async with mcp_session(lesson, label, fixture) as client:
            task["protocol"] = client.protocol_version
            async with asyncio.timeout(7):
                c = await client.list_tools()
            task["mcp_catalog"] = [
                v.model_dump(mode="json", by_alias=True, exclude_none=True)
                for v in c.tools
            ]
            task["model_tools"] = conversion(task["mcp_catalog"], lesson)
            if direct:
                task["mcp_execution_attempts"] = 1
                async with asyncio.timeout(7):
                    r = await client.call_tool(*direct)
                task["mcp_result"] = r.model_dump(
                    mode="json", by_alias=True, exclude_none=True
                )
                task["state"] = "SERVER_DENIED" if r.is_error else "DIRECT_RESULT"
            else:
                task["state"] = "DISCOVERED"
    except (OSError, ImportError, ValueError, TimeoutError, ExceptionGroup) as error:
        task.update(
            state="CONTROLLED_TIMEOUT"
            if isinstance(error, TimeoutError) and fixture == "timeout"
            else "CONTROLLED_COMM_FAILURE"
            if fixture != "normal"
            else "UNAVAILABLE",
            reason=type(error).__name__,
        )


def main(lesson, argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    choices = ["check", "demo", "discover", "run", "minimal", "probe"]
    if lesson == "04":
        choices += ["policy-check", "replay"]
    for name in choices:
        x = sub.add_parser(name)
        if name not in ("check", "demo", "replay"):
            x.add_argument("--trace")
        if name in ("check", "run", "minimal"):
            x.add_argument("--base-url")
        if name == "check":
            x.add_argument("--live", action="store_true")
        if name == "run":
            x.add_argument("question")
        if name == "probe":
            x.add_argument("--case", choices=("early-exit", "timeout"), required=True)
        if name == "policy-check":
            x.add_argument("--group", choices=("A", "B"), required=True)
            x.add_argument("--metric", choices=("average", "count"), default="average")
    a = p.parse_args(argv)
    try:
        if a.action == "demo":
            show(
                {
                    "mode": "DEMO",
                    "message": "仅流程示意；model和MCP均0请求。",
                    "model_posts": 0,
                    "mcp_tool_calls_on_wire": 0,
                }
            )
            return 0
        if a.action == "replay":
            rows = strict_json(
                (ROOT / "第4课_安全审计" / "replay_fixture.json").read_text(
                    encoding="utf8"
                )
            )
            show(replay(rows))
            return 0
        require_sdk()
        if a.action == "check":
            if a.live:
                model_check(a.base_url)
            show(
                {
                    "state": "CHECK_OK",
                    "sdk": version(),
                    "protocol_target": PROTOCOL,
                    "live_model_check": a.live,
                }
            )
            return 0
        label = a.trace or "f042_" + uuid.uuid4().hex
        path = name_path(label)
        try:
            path.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            raise ValueError(
                f"trace 名称「{label}」已经存在（目录：{path}）。为保留历史记录，请换一个新的 --trace 名称重试。"
            ) from None
        q = getattr(a, "question", None) or (
            ("查询网络基础课程信息" if lesson == "03" else "计算A组平均分")
            if a.action == "minimal"
            else None
        )
        task = record_base(lesson, label, q)
        if a.action in ("run", "minimal"):
            asyncio.run(workflow(task, a.base_url))
        else:
            direct = (
                ("get_group_stats", {"group": a.group, "metric": a.metric})
                if a.action == "policy-check"
                else None
            )
            asyncio.run(
                probe(task, fixture=getattr(a, "case", "normal"), direct=direct)
            )
        if a.action == "probe":
            lc_events = read_records(path / "owned_lifecycle.jsonl")
            if a.case == "early-exit" and task["state"] == "CONTROLLED_COMM_FAILURE":
                if not any(
                    e.get("event") == "OWNED_SERVER_EXITED"
                    and e.get("returncode") == 17
                    and e.get("actual_identity_verified") is True
                    for e in lc_events
                ):
                    task["state"] = "UNAVAILABLE"
            elif a.case == "timeout" and task["state"] == "CONTROLLED_TIMEOUT":
                if not any(e.get("event") == "OWNED_SERVER_STARTED" for e in lc_events):
                    task["state"] = "UNAVAILABLE"
        finish_record(task)
        show(task)
        if a.action == "probe":
            expected = (
                "CONTROLLED_TIMEOUT"
                if a.case == "timeout"
                else "CONTROLLED_COMM_FAILURE"
            )
            return 0 if task["state"] == expected else 2
        return (
            0
            if task["state"]
            in (
                "COMPLETE",
                "COMPLETE_WITH_FORMAT_WARNING",
                "DIRECT_RESULT",
                "SERVER_DENIED",
                "DISCOVERED",
                "USER_CANCELLED",
                "HOST_POLICY_REJECT",
                "REJECTED_SCOPE",
            )
            else 2
        )
    except (OSError, ValueError, RuntimeError, LessonError) as error:
        show({"mode": "UNAVAILABLE", "reason": str(error)})
        return 2
