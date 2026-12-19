"""最小真实入口；独立进程，非直接调用工具函数。"""

import sys
from client import command

if __name__ == "__main__":
    raise SystemExit(command("01", ["minimal", *sys.argv[1:]]))
