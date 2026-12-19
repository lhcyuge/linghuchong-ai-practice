"""两个只读课堂工具，底层使用固定版本的 B0 统计模块。"""

import importlib
import math
import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "scores.csv"
VENDOR = HERE.parent / "vendor" / "p01.py"
VENDOR_SHA256 = "37b0231e866fb0eb904076116413dd8901a0c17f1f198c27e1e62318b52bc4fb"
GROUPS = ("A", "B", "C")
SCOPES = GROUPS


def _declaration(name, desc):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {
                    "group": {
                        "type": "string",
                        "enum": list(SCOPES),
                        "description": "仅允许明确指定一个分组：A、B 或 C。",
                    }
                },
                "required": ["group"],
                "additionalProperties": False,
            },
        },
    }


TOOLS = [
    _declaration(
        "average_score",
        "只读计算合成表中的平均分。仅纳入非空数值（0 也计入）；若无数值则返回 UNDEFINED。",
    ),
    _declaration(
        "count_scores",
        "只读统计合成表中非空的有效数值分数个数，0 是有效分数。不是总记录行数。",
    ),
]
TOOL_SCHEMAS = TOOLS


def _vendor():
    if sha256(VENDOR.read_bytes()).hexdigest() != VENDOR_SHA256:
        raise ValueError("B0_VENDOR_HASH_MISMATCH")
    if (
        "p01" in sys.modules
        and Path(getattr(sys.modules["p01"], "__file__", "") or "").resolve() != VENDOR
    ):
        raise ValueError("B0_VENDOR_NAME_COLLISION")
    # 普通导入一个固定的教学模块，导入前已核对 SHA。
    # 绝不根据模型生成的内容去查找 Python 模块或函数。
    path = str(VENDOR.parent)
    before = sys.dont_write_bytecode
    sys.path.insert(0, path)
    sys.dont_write_bytecode = True
    try:
        pkg = importlib.import_module("p01")
    finally:
        sys.dont_write_bytecode = before
        sys.path.remove(path)
    if Path(pkg.__file__).resolve() != VENDOR:
        raise ValueError("B0_VENDOR_LOCATION_MISMATCH")
    return pkg


def _run(operation, group):
    if type(group) is not str or group not in SCOPES:
        raise ValueError("INVALID_GROUP")
    pkg = _vendor()
    records, errors = pkg.load(FIXTURE)
    if errors or {record[1] for record in records} != set(GROUPS):
        raise ValueError("FIXTURE_INVALID")
    value = pkg.engine(records, operation, group)
    if value is not None and not math.isfinite(value):
        raise ValueError("NONFINITE_RESULT")
    return {
        "status": "UNDEFINED" if value is None else "OK",
        "result": value,
        "group": group,
    }


def average_score(group):
    return _run("average", group)


def count_scores(group):
    return _run("count", group)


REGISTRY = {"average_score": average_score, "count_scores": count_scores}


def validate(name, arguments):
    if type(name) is not str or name not in REGISTRY:
        raise ValueError("UNKNOWN_TOOL")
    if type(arguments) is not dict or set(arguments) != {"group"}:
        raise ValueError("INVALID_PARAMETER_KEYS")
    group = arguments["group"]
    if type(group) is not str or group not in SCOPES:
        raise ValueError("INVALID_GROUP")
    return {"group": group}


def dispatch(name, args):
    checked = validate(name, args)
    return REGISTRY[name](**checked)
