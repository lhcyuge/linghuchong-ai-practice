"""最小真实入口；显示 SDK 发现的一组工具及一次真实调用。"""

import sys
from client import command

if __name__ == "__main__":
    raise SystemExit(command("02", ["minimal", *sys.argv[1:]]))
