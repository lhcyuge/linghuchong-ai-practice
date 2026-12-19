"""透明的 stdio 教学记录层，原样转发协议字节，不改动消息。"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from protocol_settings import EVIDENCE, ROOT

_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def valid_label(label):
    if not isinstance(label, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", label
    ):
        return False
    return label.upper() not in _WIN_RESERVED


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lesson", choices=("01", "02"))
    p.add_argument("label")
    p.add_argument("fixture", choices=("normal", "early-exit", "timeout"))
    p.add_argument("--extended", action="store_true")
    a = p.parse_args()
    if not valid_label(a.label):
        raise ValueError("Bad trace label.")
    directory = EVIDENCE / a.label
    directory.mkdir(parents=True, exist_ok=True)
    name = {"01": "第1课_协议通信", "02": "第2课_工具调用"}[a.lesson]
    cmd = [
        sys.executable,
        "-B",
        "-u",
        str(ROOT / name / "server.py"),
        "--fixture-lifecycle",
        a.fixture,
    ]
    if a.extended:
        cmd.append("--extended")
    closing = threading.Event()
    t = None
    proc = None
    stdin_lock = threading.Lock()
    rc = 0
    try:
        with (
            (directory / "wire.jsonl").open("x", encoding="utf8") as wire,
            (directory / "server_stderr.log").open("xb") as err,
            (directory / "owned_lifecycle.jsonl").open("x", encoding="utf8") as life,
        ):
            lock = threading.Lock()
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=err,
                cwd=ROOT,
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
            )

            def lifecycle(name, **data):
                with lock:
                    if closing.is_set():
                        return
                    life.write(
                        json.dumps(
                            {
                                "event": name,
                                "server_pid": proc.pid,
                                "launcher_pid": proc.pid,
                                "tap_pid": os.getpid(),
                                "monotonic_ns": time.monotonic_ns(),
                                **data,
                            }
                        )
                        + "\n"
                    )
                    life.flush()

            def capture(direction, line):
                try:
                    value = json.loads(line.decode("utf8"))
                except (UnicodeError, ValueError):
                    value = None
                with lock:
                    if closing.is_set():
                        return
                    wire.write(
                        json.dumps(
                            {
                                "direction": direction,
                                "monotonic_ns": time.monotonic_ns(),
                                "raw_utf8": line.decode("utf8", "replace"),
                                "bytes_base64": base64.b64encode(line).decode("ascii"),
                                "message": value,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    wire.flush()

            def close_owned():
                with stdin_lock:
                    try:
                        if proc.stdin and not proc.stdin.closed:
                            proc.stdin.close()
                    except OSError:
                        pass
                if proc.poll() is not None:
                    return
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    lifecycle("OWNED_SERVER_TERMINATE_ON_EOF")
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        try:
                            proc.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            pass

            def incoming():
                try:
                    for line in iter(sys.stdin.buffer.readline, b""):
                        if closing.is_set():
                            break
                        capture("client_to_server", line)
                        with stdin_lock:
                            if closing.is_set() or not proc.stdin or proc.stdin.closed:
                                break
                            proc.stdin.write(line)
                            proc.stdin.flush()
                except (OSError, ValueError):
                    pass
                finally:
                    close_owned()

            lifecycle("OWNED_SERVER_STARTED", fixture=a.fixture)
            t = threading.Thread(target=incoming, daemon=True)
            t.start()
            try:
                for line in iter(proc.stdout.readline, b""):
                    capture("server_to_client", line)
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
            except OSError:
                pass
            finally:
                if proc.poll() is None:
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        close_owned()
                try:
                    if proc.stdout and not proc.stdout.closed:
                        proc.stdout.close()
                except OSError:
                    pass
                # 打开的 stderr 文件可能位于 Windows venv 的 python 转发进程之后，
                # 这里只读取本进程启动的可执行文件专用 stderr 句柄对应的文件。
                err.flush()
                rows = (
                    (directory / "server_stderr.log")
                    .read_text(encoding="utf8", errors="replace")
                    .splitlines()
                )
                startup = None
                for line in rows:
                    try:
                        entry = json.loads(line)
                        if entry.get("event") == "SERVER_START":
                            startup = entry
                            break
                    except (ValueError, AttributeError):
                        pass
                actual = startup.get("server_pid") if startup is not None else None
                parent = startup.get("parent_pid") if startup is not None else None
                owned = type(actual) is int and (
                    actual == proc.pid or parent == proc.pid
                )
                lifecycle(
                    "OWNED_SERVER_EXITED",
                    returncode=proc.returncode,
                    actual_server_pid=actual,
                    actual_server_parent_pid=parent,
                    actual_identity_verified=owned,
                )
                with lock:
                    closing.set()
    except Exception:
        rc = 1
        traceback.print_exc(file=sys.stderr)
    finally:
        closing.set()
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (OSError, ValueError):
                pass
        if t is not None:
            t.join(timeout=0.15)
            if t.is_alive():
                # 避免 Windows CPython 3.13 在 stdin 线程仍阻塞于 ReadFile 时进入 Py_FinalizeEx 而崩溃。
                os._exit(rc)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
