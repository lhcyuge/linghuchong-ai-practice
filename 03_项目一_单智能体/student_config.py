"""一次配置、双终端启动。仅 Windows 本机标准库；不管理下载。"""

import argparse
import ctypes as c
import hashlib
import http.client
import json
import os
import runpy
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "model_config.json"
MODEL = "qwen3-4b-q4-k-m"
WEIGHT_SIZE = 2497280256
WEIGHT_SHA = "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"
VENDOR_SHA = "37b0231e866fb0eb904076116413dd8901a0c17f1f198c27e1e62318b52bc4fb"
LESSONS = {
    "1": "第1课_第一次调用模型",
    "2": "第2课_角色与对话",
    "3": "第3课_工具提议",
    "4": "第4课_智能体闭环",
}
DEFAULT_PORT = 18770


def port_value(value):
    if type(value) is not int or not 1024 <= value <= 65535:
        raise ValueError("端口须为 1024–65535 内整数。")
    return value


def asset(text, suffix):
    if type(text) is not str or not text.strip():
        raise ValueError(f"缺少 {suffix} 文件路径。")
    return (HERE / Path(text).expanduser()).resolve()


def configuration():
    if not CONFIG.is_file():
        raise ValueError(
            "未配置模型。先运行 run.bat configure，或使用任一课程的 --demo。"
        )
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {
        "server",
        "model",
        "device",
        "port",
        "gpu_device",
    }:
        raise ValueError("配置键错误；请使用 configure 重新生成。")
    server, weight = asset(data["server"], ".exe"), asset(data["model"], ".gguf")
    if server.name.casefold() != "llama-server.exe" or not server.is_file():
        raise ValueError("找不到 llama-server.exe；请保留原运行包旁的 DLL。")
    if weight.suffix.casefold() != ".gguf" or not weight.is_file():
        raise ValueError("找不到 GGUF；检查路径或先用 DEMO。")
    if weight.stat().st_size != WEIGHT_SIZE:
        raise ValueError("GGUF 文件大小与本课指定 Qwen3-4B-Q4_K_M 不一致。")
    device = data["device"]
    if device not in ("cpu", "gpu"):
        raise ValueError("device 只能是 cpu 或 gpu。")
    gpu_device = data["gpu_device"]
    if (
        type(gpu_device) is not str
        or not gpu_device.startswith("CUDA")
        or not gpu_device[4:].isdigit()
    ):
        raise ValueError("GPU 设备名格式例如 CUDA0。")
    return server, weight, device, port_value(data["port"]), gpu_device


def endpoint():
    # DEMO 即使配置缺失/损坏也可读；真实 run.bat 入口在启动 Lesson 前会严格检查。
    try:
        port = port_value(json.loads(CONFIG.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        # 项目一第 4 课即使是不联网的 DEMO，也会校验显式传入的地址格式。
        # 真实运行时若未配置，本课和下游调用方都会直接报错，不会放行。
        if "--demo" not in sys.argv[1:]:
            return None
        port = DEFAULT_PORT
    return f"http://127.0.0.1:{port}"


def configure(args):
    server = Path(args.server).expanduser().resolve(strict=True)
    model = Path(args.model).expanduser().resolve(strict=True)
    if server.name.casefold() != "llama-server.exe" or not server.is_file():
        raise ValueError("程序路径必须指向真实 llama-server.exe。")
    if (
        not model.is_file()
        or model.suffix.casefold() != ".gguf"
        or model.stat().st_size != WEIGHT_SIZE
    ):
        raise ValueError("需要指定本课 Qwen3-4B-Q4_K_M 完整 GGUF。")
    if not args.gpu_device.startswith("CUDA") or not args.gpu_device[4:].isdigit():
        raise ValueError("GPU 设备名格式例如 CUDA0。")
    obj = dict(
        server=str(server),
        model=str(model),
        device=args.device,
        port=port_value(args.port),
        gpu_device=args.gpu_device,
    )
    with CONFIG.open("w", encoding="utf-8") as handle:
        json.dump(obj, handle, indent=2, ensure_ascii=False)
    print("CONFIGURED；四课共用。model_config.json 仅本机使用，不分享。")


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            result.update(chunk)
    return result.hexdigest()


def package_check():
    files = [
        HERE / folder / f"lesson0{number}.py" for number, folder in LESSONS.items()
    ]
    files += [HERE / folder / "minimal_example.py" for folder in LESSONS.values()]
    files += [
        HERE / "第3课_工具提议/fixtures/scores.csv",
        HERE / "第4课_智能体闭环/fixtures/scores_A.csv",
        HERE / "第4课_智能体闭环/fixtures/scores_B.csv",
    ]
    for file in files:
        if not file.is_file():
            raise ValueError(f"学习包缺文件：{file.relative_to(HERE)}")
    if digest(HERE / "vendor/p01.py") != VENDOR_SHA:
        raise ValueError("B0 教学计算模块缺失或与验收版校验不一致。")
    print(
        "PACKAGE_OK Python "
        + sys.version.split()[0]
        + "；课程、固定 CSV 和 B0 校验通过。"
    )


def runtime_env(runtime):
    scratch = runtime / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for key in (
        "TEMP",
        "TMP",
        "TMPDIR",
        "HF_HOME",
        "HF_HUB_CACHE",
        "LLAMA_CACHE",
        "XDG_CACHE_HOME",
        "CUDA_CACHE_PATH",
    ):
        env[key] = str(scratch)
    env.update(
        CUDA_CACHE_DISABLE="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        NO_PROXY="127.0.0.1,localhost",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return env


def runtime_version(server, env):
    result = subprocess.run(
        [str(server), "--version"],
        cwd=server.parent,
        env=env,
        capture_output=True,
        timeout=20,
        text=True,
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    text = result.stdout + result.stderr
    if result.returncode != 0 or "12948" not in text:
        raise ValueError("没有检测到本课验收的 llama.cpp b12948；检查 DLL 或运行包。")
    return "b12948"


def listener(port):
    # 读 Windows TCP 连接归属表，沿用此前验证过的启动方式，不调用外部 shell。
    api = c.windll.iphlpapi.GetExtendedTcpTable
    api.argtypes = [
        c.c_void_p,
        c.POINTER(c.c_uint32),
        c.c_int,
        c.c_uint32,
        c.c_int,
        c.c_uint32,
    ]
    found = []
    for family, size in ((socket.AF_INET, 24), (socket.AF_INET6, 56)):
        length = c.c_uint32()
        status = api(None, c.byref(length), 0, family, 3, 0)
        if status == 232:
            continue
        if status not in (0, 122):
            raise RuntimeError(f"无法查监听表：{status}")
        buf = c.create_string_buffer(length.value)
        if api(buf, c.byref(length), 0, family, 3, 0) != 0:
            raise RuntimeError("无法读监听表。")
        for index in range(struct.unpack_from("<I", buf)[0]):
            off = 4 + index * size
            if family == socket.AF_INET:
                _, addr, lp, _, _, pid = struct.unpack_from("<6I", buf, off)
                addr = struct.pack("<I", addr)
            else:
                addr, _, lp, _, _, _, _, pid = struct.unpack_from(
                    "<16sII16sIIII", buf, off
                )
            if socket.ntohs(lp & 65535) == port:
                found.append((socket.inet_ntop(family, addr), pid))
    return found


def get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status, json.loads(response.read(1024 * 1024))
    finally:
        conn.close()


def ready(port):
    status, health = get(port, "/health")
    if status != 200 or health.get("status") != "ok":
        return False
    status, names = get(port, "/v1/models")
    return status == 200 and any(
        isinstance(x, dict) and x.get("id") == MODEL for x in names.get("data", [])
    )


def _attach_kill_on_close_job(child):
    """在 Windows 上把子进程绑定到 KILL_ON_JOB_CLOSE Job Object，避免关窗残留模型服务。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                (n, ctypes.c_uint64)
                for n in (
                    "ReadOperationCount",
                    "WriteOperationCount",
                    "OtherOperationCount",
                    "ReadTransferCount",
                    "WriteTransferCount",
                    "OtherTransferCount",
                )
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE：Job 句柄关闭时结束其中的进程
        if not kernel32.SetInformationJobObject(
            job, 9, ctypes.byref(info), ctypes.sizeof(info)
        ):
            kernel32.CloseHandle(job)
            return None
        if not kernel32.AssignProcessToJobObject(job, int(child._handle)):
            kernel32.CloseHandle(job)
            return None
        return (kernel32, job)
    except Exception:
        return None


def serve_current():
    server, weight, device, port, gpu_device = configuration()
    if listener(port):
        raise ValueError(f"端口 {port} 已占用；没有启动重复服务，也不会关闭其他进程。")
    folder = HERE / "local_runtime"
    env = runtime_env(folder)
    version = runtime_version(server, env)
    if digest(weight) != WEIGHT_SHA:
        raise ValueError("GGUF SHA-256 不通过，未启动。")
    if listener(port):
        raise ValueError(f"端口 {port} 已占用；未启动。")
    cmd = [
        str(server),
        "--model",
        str(weight),
        "--alias",
        MODEL,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--ctx-size",
        "2048",
        "--threads",
        "4",
        "--parallel",
        "1",
        "--gpu-layers",
        "99" if device == "gpu" else "0",
        "--device",
        gpu_device if device == "gpu" else "none",
        "--offline",
        "--no-ui",
        "--jinja",
        "--reasoning",
        "off",
        "--no-warmup",
        "--cors-origins",
        f"http://127.0.0.1:{port}",
        "--no-cors-credentials",
    ]
    logfile = folder / f"server_{os.getpid()}.log"
    print(f"正在启动 {version} / {device.upper()}；等待 READY。", flush=True)
    child = None
    job_handle = None
    try:
        with logfile.open("xb") as log:
            child = subprocess.Popen(
                cmd,
                cwd=server.parent,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_NO_WINDOW,
            )
            job_handle = _attach_kill_on_close_job(child)
            end = time.monotonic() + 150
            while time.monotonic() < end and child.poll() is None:
                try:
                    if ready(port):
                        break
                except (OSError, ValueError, AttributeError, http.client.HTTPException):
                    pass
                time.sleep(0.25)
            else:
                tail = ""
                try:
                    lines = logfile.read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines()[-15:]
                    if lines:
                        tail = "\n--- 服务日志末尾 ---\n" + "\n".join(lines)
                except OSError:
                    pass
                raise RuntimeError(
                    f"服务没有就绪；查看 local_runtime/{logfile.name} 与 DLL。{tail}"
                )
            if listener(port) != [("127.0.0.1", child.pid)]:
                raise RuntimeError("监听所有者或地址不匹配；中止本次启动。")
            print(
                f"READY http://127.0.0.1:{port} | {MODEL} | PID {child.pid}", flush=True
            )
            try:
                input(
                    "保持此窗口开启，第二个终端运行课程。回本窗按 Enter 关闭本次服务。\n"
                )
            except (EOFError, KeyboardInterrupt):
                pass
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        if job_handle is not None:
            try:
                job_handle[0].CloseHandle(job_handle[1])
            except Exception:
                pass
        if child is not None:
            print(
                f"OWNED_SERVICE_STOPPED PID {child.pid}；端口监听：{listener(port)}",
                flush=True,
            )
    return 0


def launch(number, switches):
    folder = HERE / LESSONS[number]
    minimal = "--minimal" in switches
    if minimal and len(switches) != 1:
        raise ValueError("--minimal 不与其他选项组合。")
    if any(
        flag.split("=")[0] in ("--base-url", "--model", "--start-model", "--method")
        for flag in switches
    ):
        raise ValueError(
            "统一运行入口通过 configure 固定模型与本地端口；不启用备用 JSON 计划。"
        )
    if "--demo" not in switches and not any(x in ("-h", "--help") for x in switches):
        configuration()
    target = folder / ("minimal_example.py" if minimal else f"lesson0{number}.py")
    sys.path.insert(0, str(folder))
    sys.argv = [str(target)] + ([] if minimal else switches)
    runpy.run_path(str(target), run_name="__main__")


def main():
    args = sys.argv[1:]
    try:
        if args and args[0] in LESSONS:
            return launch(args[0], args[1:])
        parser = argparse.ArgumentParser(description=__doc__)
        commands = parser.add_subparsers(dest="cmd", required=True)
        setup = commands.add_parser("configure")
        setup.add_argument("--server", required=True)
        setup.add_argument("--model", required=True)
        setup.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
        setup.add_argument("--port", type=int, default=DEFAULT_PORT)
        setup.add_argument("--gpu-device", default="CUDA0")
        check = commands.add_parser("check")
        check.add_argument("--live", action="store_true")
        commands.add_parser("serve")
        parsed = parser.parse_args(args)
        if parsed.cmd == "configure":
            configure(parsed)
        elif parsed.cmd == "check":
            package_check()
            server, _, device, port, _ = configuration()
            version = runtime_version(server, runtime_env(HERE / "local_runtime"))
            print(
                f"CONFIG_OK {version} {device.upper()} | port {port}；完整权重哈希在服务启动时检查。"
            )
            if parsed.live:
                active = listener(port)
                if len(active) != 1 or active[0][0] != "127.0.0.1" or not ready(port):
                    raise ValueError("本机服务未就绪，地址或模型别名不匹配。")
                print("MODEL_CONNECTION_OK")
        else:
            return serve_current()
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        AttributeError,
        subprocess.TimeoutExpired,
        http.client.HTTPException,
    ) as err:
        print("UNAVAILABLE：" + str(err), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
