"""固定的 MCP 教学版本和固定数据。"""

import importlib.metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SDK = "2.3.0"
PROTOCOL = "2026-07-28"
EVIDENCE = ROOT / "evidence"
COURSES = {
    "网络基础": {
        "title": "网络基础",
        "duration_hours": 16,
        "topic": "域名解析与可靠传输",
    },
    "算法入门": {
        "title": "算法入门",
        "duration_hours": 12,
        "topic": "线性结构、查找与排序",
    },
}
GROUPS = ("A", "B", "C")
METRICS = ("average", "count")


def version():
    try:
        return importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        return None


def require_sdk():
    stamp = version()
    if stamp != SDK:
        raise RuntimeError(f"SDK_VERSION_REQUIRED_{SDK}; installed={stamp}")
