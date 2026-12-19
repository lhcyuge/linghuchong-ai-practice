"""用官方 Python SDK 做客户端，记录本程序启动的子进程 stdio 会话。"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from protocol_settings import EVIDENCE, PROTOCOL, ROOT, SDK, require_sdk, version
from wire_tap import valid_label


def dump(v):
    print(json.dumps(v, ensure_ascii=False, indent=2))


async def transaction(
    lesson, label, action, extended=False, fixture="normal", name=None, args=None
):
    from mcp import Client, StdioServerParameters, stdio_client

    folder = EVIDENCE / label
    try:
        folder.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise ValueError(
            f"trace 名称「{label}」已经存在（目录：{folder}）。为保留历史记录，请换一个新的 --trace 名称重试。"
        ) from None
    options = [str(ROOT / "wire_tap.py"), lesson, label, fixture]
    if extended:
        options.append("--extended")
    target = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-u", *options],
        env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    record = {
        "mode": "REAL_MCP",
        "label": label,
        "sdk": version(),
        "protocol_version": None,
        "action": action,
        "fixture": fixture,
        "tools": [],
        "calls": [],
    }

    async def one(client, tool, arg, key):
        result = await client.call_tool(tool, arg)
        data = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        record["calls"].append(
            {"case": key, "name": tool, "arguments": arg, "result": data}
        )
        return result

    try:
        with (folder / "client_transport_stderr.log").open("x", encoding="utf8") as err:
            async with asyncio.timeout(2.5 if fixture == "timeout" else 12):
                async with Client(
                    stdio_client(target, errlog=err), mode="auto"
                ) as client:
                    record["protocol_version"] = client.protocol_version
                    if client.protocol_version != PROTOCOL:
                        raise RuntimeError("MODERN_VERSION_REQUIRED")
                    caps = client.server_capabilities
                    record["capabilities"] = (
                        caps.model_dump(mode="json", by_alias=True, exclude_none=True)
                        if caps is not None
                        else None
                    )
                    result = await client.list_tools()
                    record["tools"] = [
                        v.model_dump(mode="json", by_alias=True, exclude_none=True)
                        for v in result.tools
                    ]
                    if action == "call":
                        await one(client, name, args, "manual")
                    elif action in ("examples", "minimal"):
                        await one(
                            client,
                            "get_course_info",
                            {"course": "网络基础"},
                            "valid_course",
                        )
                        if lesson == "02" and action == "examples":
                            await one(
                                client,
                                "get_group_stats",
                                {"group": "B", "metric": "average"},
                                "valid_average",
                            )
                            await one(
                                client,
                                "get_group_stats",
                                {"group": "A", "metric": "count"},
                                "valid_count",
                            )
                            await one(
                                client,
                                "get_group_stats",
                                {"group": "C", "metric": "average"},
                                "valid_empty_group",
                            )
                            for key, tool, values in (
                                ("missing", "get_group_stats", {"group": "A"}),
                                (
                                    "wrong_type",
                                    "get_group_stats",
                                    {"group": 1, "metric": "count"},
                                ),
                                (
                                    "unknown_group",
                                    "get_group_stats",
                                    {"group": "Z", "metric": "count"},
                                ),
                                (
                                    "extra",
                                    "get_group_stats",
                                    {"group": "A", "metric": "count", "other": "x"},
                                ),
                                ("unknown_tool", "not_a_registered_tool", {}),
                            ):
                                await one(client, tool, values, key)
                            # 本地用 SDK 模型做的信封校验对照，不是伪造的线上请求。
                            from mcp.types import CallToolRequestParams

                            try:
                                CallToolRequestParams.model_validate(
                                    {"name": "get_group_stats", "arguments": []}
                                )
                            except ValueError as exc:
                                record["sdk_validation_control"] = {
                                    "generated_wire": False,
                                    "reject_type": type(exc).__name__,
                                    "meaning": "arguments must be an object",
                                }
                            else:
                                record["sdk_validation_control"] = {
                                    "generated_wire": False,
                                    "unexpectedly_accepted": True,
                                }
                    record["state"] = "PROTOCOL_COMPLETE"
    except Exception as exc:
        if fixture != "normal":
            record["state"] = (
                "CONTROLLED_TIMEOUT"
                if fixture == "timeout" and isinstance(exc, TimeoutError)
                else "CONTROLLED_COMM_FAILURE"
            )
        else:
            record["state"] = "UNAVAILABLE"
        record["error_type"] = type(exc).__name__
        record["error_detail"] = str(exc)
    lifecycle = folder / "owned_lifecycle.jsonl"
    if lifecycle.is_file():
        record["lifecycle"] = [
            json.loads(line)
            for line in lifecycle.read_text(encoding="utf8").splitlines()
            if line
        ]
    lc_events = record.get("lifecycle", [])
    if fixture == "early-exit" and record["state"] == "CONTROLLED_COMM_FAILURE":
        ok = any(
            e.get("event") == "OWNED_SERVER_EXITED"
            and e.get("returncode") == 17
            and e.get("actual_identity_verified") is True
            for e in lc_events
        )
        if not ok:
            record["state"] = "UNAVAILABLE"
    elif fixture == "timeout" and record["state"] == "CONTROLLED_TIMEOUT":
        ok = any(e.get("event") == "OWNED_SERVER_STARTED" for e in lc_events)
        if not ok:
            record["state"] = "UNAVAILABLE"
    with (folder / "client_record.json").open("x", encoding="utf8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return record


def command(lesson, argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for action in (
        "check",
        "demo",
        "discover",
        "call",
        "examples",
        "minimal",
        "lifecycle",
    ):
        sub = subs.add_parser(action)
        if action not in ("check", "demo"):
            sub.add_argument("--trace")
        if lesson == "02" and action in ("discover", "call", "examples"):
            sub.add_argument("--extended", action="store_true")
        if action == "call":
            sub.add_argument("tool")
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument("--args-json")
            group.add_argument("--args-file", type=Path)
        if action == "lifecycle":
            sub.add_argument("--case", choices=("early-exit", "timeout"), required=True)
    a = parser.parse_args(argv)
    if a.action == "demo":
        dump(
            {
                "mode": "DEMO",
                "actual_protocol_messages": 0,
                "lesson": "示意：discover → list_tools → call_tool；未启动进程。",
            }
        )
        return 0
    try:
        require_sdk()
        from mcp import Client, StdioServerParameters
        from mcp.server import Server

        if a.action == "check":
            dump(
                {
                    "mode": "REAL_MCP",
                    "state": "SDK_READY_NO_SESSION",
                    "sdk": SDK,
                    "expected_protocol": PROTOCOL,
                    "python": sys.version.split()[0],
                }
            )
            return 0
        args = None
        if a.action == "call":
            if a.args_file:
                path = a.args_file.resolve()
                if (
                    not path.is_relative_to(ROOT.resolve())
                    or path.suffix.lower() != ".json"
                    or path.stat().st_size > 8192
                ):
                    raise ValueError("参数文件须为课程目录内 8 KiB 以下的 JSON。")
                args = json.loads(path.read_text(encoding="utf-8-sig"))
            else:
                if len(a.args_json) > 8192:
                    raise ValueError("参数 JSON 过长。")
                args = json.loads(a.args_json)
            if not isinstance(args, dict):
                raise ValueError("参数必须是 JSON 对象。")
        label = a.trace or f"lesson{lesson}_{a.action}_{os.getpid()}_{time.time_ns()}"
        if not valid_label(label):
            raise ValueError(
                "trace 名称不合法：请以 ASCII 字母或数字开头，仅含字母/数字/下划线/连字符，且不要使用 CON/NUL 等 Windows 保留名。"
            )
        result = asyncio.run(
            transaction(
                lesson,
                label,
                a.action,
                extended=getattr(a, "extended", False),
                fixture=getattr(a, "case", "normal"),
                name=getattr(a, "tool", None),
                args=args,
            )
        )
        dump(result)
        if a.action == "lifecycle":
            expected = (
                "CONTROLLED_TIMEOUT"
                if a.case == "timeout"
                else "CONTROLLED_COMM_FAILURE"
            )
            return 0 if result["state"] == expected else 2
        return 0 if result["state"] == "PROTOCOL_COMPLETE" else 2
    except (OSError, ImportError, RuntimeError, ValueError) as error:
        dump(
            {"mode": "UNAVAILABLE", "state": "NO_PROTOCOL_RESULT", "reason": str(error)}
        )
        return 2
