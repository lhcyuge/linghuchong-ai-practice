"""Lesson 02 官方 SDK Server：两工具与显式扩展。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from readonly_server import main

if __name__ == "__main__":
    raise SystemExit(main("02"))
