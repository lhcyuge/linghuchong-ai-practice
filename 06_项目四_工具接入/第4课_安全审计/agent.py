"""第四课完整入口：可信 A 组授权、双层校验与审计。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcp_agent_f042 import main

if __name__ == "__main__":
    raise SystemExit(main("04"))
