"""第三课完整入口：实际 MCP 发现、模型提议、人工确认和反馈。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcp_agent_f042 import main

if __name__ == "__main__":
    raise SystemExit(main("03"))
