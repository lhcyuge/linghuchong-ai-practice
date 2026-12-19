"""最小真实入口；仍然需要人工确认，最多运行一个 MCP 工具。"""

import sys
from agent import main

if __name__ == "__main__":
    raise SystemExit(main("03", ["minimal", *sys.argv[1:]]))
