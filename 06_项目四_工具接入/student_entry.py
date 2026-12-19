"""项目四入口：setup 联网从 PyPI 官方源安装定版依赖到隔离环境；不下载 Python 与模型。"""

import argparse, importlib.metadata, json, os, platform, struct, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
ENV = ROOT / "_local_env"
PYTHON = ENV / "Scripts/python.exe"
LOCK = ROOT / "requirements-win-cp313-x64.txt"


def process(cmd, **kwargs):
    return subprocess.run([str(x) for x in cmd], check=True, **kwargs)


def isolated_env():
    scratch = ROOT / "_setup_tmp"
    scratch.mkdir(exist_ok=True)
    env = dict(os.environ)
    for name in ("TEMP", "TMP", "TMPDIR", "PIP_CACHE_DIR"):
        env[name] = str(scratch)
    env["PIP_CONFIG_FILE"] = os.devnull
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def compatible_python():
    return (
        os.name == "nt"
        and sys.implementation.name == "cpython"
        and sys.version_info[:2] == (3, 13)
        and struct.calcsize("P") == 8
        and platform.machine().lower() in ("amd64", "x86_64")
    )


def setup():
    """联网安装：隔离 venv 内用 pip 从 PyPI 官方源按 29 包哈希锁安装。

    --isolated + PIP_CONFIG_FILE=空 屏蔽本机 pip 配置/环境变量改源，
    --index-url 定死官方源，--require-hashes 逐包校验 SHA-256。
    等价命令（在隔离环境内）：pip install --require-hashes -r requirements-win-cp313-x64.txt
    """
    if not compatible_python():
        raise ValueError(
            "需要 Windows x64 + CPython 3.13 才能安装项目四依赖；请先按环境说明准备 Python 3.13。"
        )
    env = isolated_env()
    if ENV.exists() and not PYTHON.is_file():
        raise ValueError(
            "已有的 _local_env 不完整；请先把它改名备份，再重新运行 setup。"
        )
    if not PYTHON.is_file():
        process([sys.executable, "-I", "-B", "-m", "venv", ENV], env=env)
    pip = [PYTHON, "-B", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    try:
        process(
            [
                *pip,
                "--no-cache-dir",
                "install",
                "--index-url",
                "https://pypi.org/simple",
                "--only-binary=:all:",
                "--require-hashes",
                "-r",
                LOCK,
            ],
            env=env,
        )
    except subprocess.SubprocessError as exc:
        raise ValueError(
            "联网安装失败：请检查网络能否访问 PyPI 官方源（pypi.org），稍后重试 .\\run.bat setup；"
            "不要改版本号或换来源。"
        ) from exc
    process([*pip, "check"], env=env)
    process(
        [
            PYTHON,
            "-I",
            "-B",
            "-c",
            "from importlib.metadata import version; import mcp; assert version('mcp') == '2.3.0'",
        ],
        env=env,
    )
    print("SETUP_OK MCP 2.3.0 | 已从 PyPI 官方源安装，29 个定版包哈希校验通过。")


def check():
    env_version = None
    if PYTHON.is_file():
        result = subprocess.run(
            [
                str(PYTHON),
                "-I",
                "-B",
                "-c",
                "import mcp; from importlib.metadata import version; print(version('mcp'))",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode == 0:
            env_version = result.stdout.strip()
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "windows_cp313_x64": compatible_python(),
                "sdk": env_version,
                "protocol": "2026-07-28",
                "model_config_present": (
                    ROOT.parent / "03_项目一_单智能体" / "model_config.json"
                ).is_file(),
                "mode": "LOCAL_MCP_READY"
                if env_version == "2.3.0"
                else "SETUP_REQUIRED",
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    sub.add_parser(
        "setup",
        help="联网从 PyPI 官方源安装定版依赖到隔离环境（需 Windows x64 + CPython 3.13）",
    )
    p = sub.add_parser("configure")
    p.add_argument("--server", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--port", type=int, default=18770)
    p.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    p.add_argument("--gpu-device", default="CUDA0")
    sub.add_parser("serve")
    a = parser.parse_args()
    try:
        if a.command == "setup":
            setup()
        elif a.command == "check":
            check()
        else:
            shared = ROOT.parent / "03_项目一_单智能体" / "student_config.py"
            return subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(shared), *sys.argv[1:]]
            ).returncode
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(
            json.dumps({"mode": "UNAVAILABLE", "reason": str(exc)}, ensure_ascii=False)
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
