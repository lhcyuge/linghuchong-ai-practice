"""最小真实入口；同一只读工具仅授权 A 组，人工确认不可绕过。"""

import sys
from agent import main

if __name__ == "__main__":
    raise SystemExit(main("04", ["minimal", *sys.argv[1:]]))
