"""通过官方 MCP 底层 SDK 注册固定的 Python 可调用函数白名单。"""

import argparse
import asyncio
import csv
import json
import os
import sys
import time
from decimal import Decimal
from protocol_settings import COURSES, GROUPS, METRICS, ROOT, require_sdk


def course(course):
    return dict(COURSES[course])


def grades(group, metric):
    with (ROOT / "fixtures" / "scores.csv").open(encoding="utf-8-sig", newline="") as f:
        values = [
            Decimal(r["score"])
            for r in csv.DictReader(f)
            if r["group"] == group and r["score"] != ""
        ]
    out = (
        len(values)
        if metric == "count"
        else (float(sum(values) / len(values)) if values else None)
    )
    return {"group": group, "metric": metric, "result": out, "valid_count": len(values)}


def course_count():
    return {"count": len(COURSES)}


def registry(lesson, extended):
    defs = {
        "get_course_info": ("查询固定虚构课程信息。", {"course": list(COURSES)}, course)
    }
    if lesson == "02":
        defs["get_group_stats"] = (
            "查询固定合成成绩的平均分或有效成绩条数。",
            {"group": list(GROUPS), "metric": list(METRICS)},
            grades,
        )
    if lesson == "02" and extended:
        defs["get_course_count"] = ("返回固定虚构课程目录的条数。", {}, course_count)
    return defs


def schema(fields):
    return {
        "type": "object",
        "properties": {k: {"type": "string", "enum": v} for k, v in fields.items()},
        "required": list(fields),
        "additionalProperties": False,
    }


def note(event, **extra):
    print(
        json.dumps(
            {"event": event, "server_pid": os.getpid(), **extra}, ensure_ascii=False
        ),
        file=sys.stderr,
        flush=True,
    )


def reject_reason(name, args, entries):
    if name not in entries:
        return "UNKNOWN_TOOL"
    fields = entries[name][1]
    if set(fields) - set(args):
        return "MISSING_PARAMETER"
    if set(args) - set(fields):
        return "EXTRA_PARAMETER"
    for k, allowed in fields.items():
        if type(args[k]) is not str:
            return "INVALID_PARAMETER_TYPE"
        if args[k] not in allowed:
            return "UNKNOWN_GROUP" if k == "group" else "UNKNOWN_ALLOWED_VALUE"
    return None


async def serve(lesson, extended):
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

    entries = registry(lesson, extended)

    async def on_list_tools(ctx, params):
        return ListToolsResult(
            tools=[
                Tool(name=name, description=desc, input_schema=schema(fields))
                for name, (desc, fields, _) in entries.items()
            ]
        )

    async def on_call_tool(ctx, params):
        name = params.name
        args = params.arguments or {}
        reason = reject_reason(name, args, entries)
        if reason:
            note("PROJECT_GUARD_REJECT", name=name, reason=reason)
            return CallToolResult(
                is_error=True, content=[TextContent(type="text", text=reason)]
            )
        note("TOOL_ENTER", name=name)
        out = entries[name][2](**args)
        return CallToolResult(
            is_error=False,
            structured_content=out,
            content=[
                TextContent(type="text", text=json.dumps(out, ensure_ascii=False))
            ],
        )

    server = Server(
        "F04.1-lesson-" + lesson, on_list_tools=on_list_tools, on_call_tool=on_call_tool
    )
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


def main(lesson):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--extended", action="store_true")
    p.add_argument(
        "--fixture-lifecycle",
        choices=("normal", "early-exit", "timeout"),
        default="normal",
    )
    args = p.parse_args()
    require_sdk()
    if args.extended and lesson != "02":
        raise ValueError("Only lesson 02 has the extended server registry.")
    note(
        "SERVER_START",
        lesson=lesson,
        fixture_lifecycle=args.fixture_lifecycle,
        parent_pid=os.getppid(),
    )
    if args.fixture_lifecycle == "early-exit":
        note("CONTROLLED_SERVER_EARLY_EXIT")
        return 17
    if args.fixture_lifecycle == "timeout":
        note("CONTROLLED_SERVER_WAIT_BEFORE_PROTOCOL")
        # 模拟真实的无响应，但客户端关闭 stdin 后会立即退出。
        for _ in sys.stdin.buffer:
            pass
        note("CONTROLLED_SERVER_EOF_EXIT")
        return 18
    asyncio.run(serve(lesson, args.extended))
    note("SERVER_STOP")
    return 0
