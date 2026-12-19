"""第二层策略：单独的 MCP 进程，负责保护固定的只读数据集。"""

import argparse
import asyncio
import json
import os
import sys
from protocol_settings import require_sdk
from readonly_server import note, registry, schema
from access_policy_f042 import authorize, syntax, snapshot


async def serve():
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

    defs = registry("02", False)

    async def on_list(ctx, params):
        # 能被发现不等于有权限：不对外列出未授权的工具。
        allowed = snapshot("04")["allowed_tools"]
        return ListToolsResult(
            tools=[
                Tool(name=n, description=defs[n][0], input_schema=schema(defs[n][1]))
                for n in allowed
            ]
        )

    async def on_call(ctx, params):
        name, args = params.name, params.arguments or {}
        reason = syntax(name, args) or authorize("04", name, args)
        if reason:
            note("SERVER_POLICY_REJECT", name=name, reason=reason)
            return CallToolResult(
                is_error=True, content=[TextContent(type="text", text=reason)]
            )
        note("TOOL_ENTER", name=name)
        result = defs[name][2](**args)
        return CallToolResult(
            is_error=False,
            structured_content=result,
            content=[
                TextContent(type="text", text=json.dumps(result, ensure_ascii=False))
            ],
        )

    server = Server("F04.2-fixed-policy-A", on_list_tools=on_list, on_call_tool=on_call)
    async with stdio_server() as pipes:
        await server.run(*pipes, server.create_initialization_options())


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--fixture-lifecycle",
        choices=("normal", "early-exit", "timeout"),
        default="normal",
    )
    a = p.parse_args()
    require_sdk()
    note(
        "SERVER_START",
        lesson="04",
        parent_pid=os.getppid(),
        fixture_lifecycle=a.fixture_lifecycle,
    )
    if a.fixture_lifecycle == "early-exit":
        note("CONTROLLED_SERVER_EARLY_EXIT")
        return 17
    if a.fixture_lifecycle == "timeout":
        note("CONTROLLED_SERVER_WAIT_BEFORE_PROTOCOL")
        for _ in sys.stdin.buffer:
            pass
        note("CONTROLLED_SERVER_EOF_EXIT")
        return 18
    asyncio.run(serve())
    note("SERVER_STOP")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
