"""2026-12-14 净室（clean-room）重写。依据 SPEC-v2 实现 CSV 校验和分组查询。"""

import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

__all__ = ["P", "load", "engine", "dispatch", "run"]

P = Path(__file__).parent


def load(path: Path) -> tuple[list[tuple[str, str, Decimal | None]], list[tuple[int, str]]]:
    """返回接受的记录和按非空逻辑行编号的错误。"""
    records = []
    errors = []
    accepted_ids = set()

    with path.open(encoding="utf-8", newline="") as source:
        rows = csv.reader(source)
        if next(rows, None) != ["id", "group", "value"]:
            return [], [(1, "bad schema")]

        nonempty = (row for row in rows if row)
        for number, row in enumerate(nonempty, start=2):
            if len(row) != 3 or not row[0] or not row[1]:
                errors.append((number, "invalid"))
                continue

            identifier, group, raw = row
            if identifier in accepted_ids:
                errors.append((number, "duplicate"))
                continue

            value = None
            if raw != "":
                try:
                    value = Decimal(raw)
                except InvalidOperation:
                    errors.append((number, "invalid"))
                    continue
                if not value.is_finite():
                    errors.append((number, "invalid"))
                    continue

            # 只有整行通过校验才占用 id。
            records.append((identifier, group, value))
            accepted_ids.add(identifier)

    return records, errors


def engine(data, op, grp):
    values = [value for _, group, value in data if group == grp and value is not None]
    if op == "count":
        return len(values)
    if not values:
        return None
    if op == "average":
        return float(sum(values) / len(values))
    if op == "sum":
        return float(sum(values))
    raise ValueError("invalid operation")


def dispatch(q: str) -> list[str] | None:
    if not isinstance(q, str):
        raise AttributeError("dispatch requires a string")
    match = re.fullmatch(r"(average|count|sum) group ([a-z])", q.lower())
    if match is None:
        return None
    return [match[1], match[2].upper()]


def run():
    """依次检查冻结文件能否打开，保留缺文件异常。旧报告生成已移除。"""
    for name in ("GOLDEN_TRUTH.json", "TRUTH_FREEZE.json"):
        with (P / name).open("rb"):
            pass
    raise NotImplementedError("frozen truth self-check removed")


if __name__ == "__main__":
    run()
