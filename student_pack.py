"""资料包根入口：检查各项目、配置并启动共用的本机模型服务。"""

import argparse, json, os, platform, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ONE = ROOT / "03_项目一_单智能体"
TWO = ROOT / "04_项目二_知识库问答"
THREE = ROOT / "05_项目三_多智能体"
FOUR = ROOT / "06_项目四_工具接入"
LESSONS = {
    "f01": (
        "第1课_第一次调用模型/lesson01.py",
        "第2课_角色与对话/lesson02.py",
        "第3课_工具提议/lesson03.py",
        "第4课_智能体闭环/lesson04.py",
    ),
    "f02": (
        "第1课_文档与索引/lesson01.py",
        "第2课_检索/student_runner.py",
        "第3课_检索增强生成/lesson03.py",
        "第4课_引用与拒答/main.py",
    ),
    "f03": (
        "第1课_角色设计/lesson01.py",
        "第2课_协作交接/main.py",
        "第3课_人工审核/lesson03.py",
        "第4课_任务编排/lesson04.py",
    ),
    "f04": (
        "第1课_协议通信/run.bat",
        "第2课_工具调用/run.bat",
        "第3课_智能体接入/run.bat",
        "第4课_安全审计/run.bat",
    ),
}
DIRS = dict(zip(LESSONS, (ONE, TWO, THREE, FOUR)))


def invoke(entry, args):
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(entry), *args],
        cwd=None if args[0] == "configure" else entry.parent,
    ).returncode


def check(argv):
    p = argparse.ArgumentParser(
        description="检查所选项目（f01=项目一 f02=项目二 f03=项目三 f04=项目四），不安装任何东西。"
    )
    p.add_argument("--project", choices=(*LESSONS, "all"), default="all")
    p.add_argument("--live", action="store_true")
    p.add_argument("--bge-python")
    p.add_argument("--bge-dir")
    a = p.parse_args(argv)
    if bool(a.bge_python) != bool(a.bge_dir) or (
        a.bge_python and a.project not in ("all", "f02")
    ):
        p.error("--bge-python 与 --bge-dir 必须成对提供，且只用于项目二（f02）或 all。")
    selected = LESSONS if a.project == "all" else (a.project,)
    statuses = {
        i: all((DIRS[i] / path).is_file() for path in LESSONS[i]) for i in selected
    }
    config = ONE / "model_config.json"
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "system": platform.system(),
                "machine": platform.machine(),
                "lesson_entries_present": statuses,
                "shared_local_model_configured": config.is_file(),
                "weights_bundled": False,
                "setup_per_project": True,
            }
        ),
        flush=True,
    )
    checks = [all(statuses.values())]
    if "f04" in selected:
        rc = invoke(FOUR / "student_entry.py", ["check"])
        checks.append(rc == 0)
    if a.bge_python:
        rc = invoke(
            TWO / "student_entry.py",
            [
                "2",
                "check",
                "--python",
                str(Path(a.bge_python).resolve()),
                "--model-dir",
                str(Path(a.bge_dir).resolve()),
            ],
        )
        checks.append(rc == 0)
    if a.live:
        if a.project == "f03":
            checks.append(invoke(THREE / "student_entry.py", ["check", "--live"]) == 0)
        else:
            checks.append(invoke(ONE / "student_config.py", ["check", "--live"]) == 0)
    return 0 if all(checks) else 2


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(
            "run.bat check [--project f01|f02|f03|f04|all] [--live]\nrun.bat configure --server PATH --model PATH [--port 18770]\nrun.bat serve"
        )
        return 0
    if args[0] == "check":
        return check(args[1:])
    if args[0] in ("configure", "serve"):
        return invoke(ONE / "student_config.py", args)
    print(
        "不认识这个命令。根目录只支持 check / configure / serve；上课请进对应项目文件夹运行 .\\run.bat。"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
