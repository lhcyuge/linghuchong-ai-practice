"""项目二四课统一入口：默认无模型亦可建库、检索，模型配置与项目一共用一份。"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LESSONS = {
    "1": ("第1课_文档与索引", "lesson01.py"),
    "2": ("第2课_检索", "student_runner.py"),
    "3": ("第3课_检索增强生成", "lesson03.py"),
    "4": ("第4课_引用与拒答", "main.py"),
}


def check(argv):
    p = argparse.ArgumentParser(description="只检查资源与可选本机服务，不生成回答。")
    p.add_argument("--live", action="store_true")
    p.add_argument("--base-url")
    args = p.parse_args(argv)
    from generation_core import F01_ROOT, check_connection

    missing = []
    for directory, entry in LESSONS.values():
        for file in (entry, "minimal_example.py"):
            if not (ROOT / directory / file).is_file():
                missing.append(directory + "/" + file)
    statuses = {
        "python": sys.version.split()[0],
        "stdlib_lessons_ready": sys.version_info >= (3, 11) and not missing,
        "missing_lesson_files": missing,
        "f01_code_present": (F01_ROOT / "第1课_第一次调用模型/lesson01.py").is_file()
        and (F01_ROOT / "student_config.py").is_file(),
        "f01_local_config_present": (F01_ROOT / "model_config.json").is_file(),
        "bge_optional": "选修 BGE 用 run.bat 2 check，并指定已有 BGE 快照目录与 CPU PyTorch 的 Python。",
        "no_generation_requested": True,
    }
    if args.live:
        try:
            statuses["local_generation_connection"] = check_connection(args.base_url)
        except (OSError, ValueError, ImportError) as error:
            statuses["local_generation_connection"] = {
                "status": "UNAVAILABLE",
                "reason": str(error),
            }
    print(json.dumps(statuses, ensure_ascii=False, indent=2))
    good = statuses["stdlib_lessons_ready"] and (
        not args.live or statuses["local_generation_connection"]["status"] == "OK"
    )
    return 0 if good else 2


def dispatch(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(
            "项目二：run.bat check [--live]；run.bat 1|2|3|4 <子命令>；run.bat N minimal"
        )
        return 0
    if argv[0] == "check":
        return check(argv[1:])
    if argv[0] not in LESSONS:
        print("请选择 1、2、3、4 或 check。", file=sys.stderr)
        return 2
    directory, entry = LESSONS[argv[0]]
    args = argv[1:]
    minimum = bool(args and args[0] == "minimal")
    if minimum and len(args) > 1 and argv[0] != "3":
        print("本课最小示例不接收其他参数。", file=sys.stderr)
        return 2
    if minimum and argv[0] in ("2", "4"):
        print("[DEMO] 教学演示：本命令未调用 BGE 或生成模型。", flush=True)
    target = ROOT / directory / ("minimal_example.py" if minimum else entry)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(target),
            *(args[1:] if minimum else args or ["--help"]),
        ],
        cwd=ROOT,
        env=env,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(dispatch(sys.argv[1:]))
