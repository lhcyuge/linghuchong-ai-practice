"""首版固定档案、会话秘密与 Windows 当前用户凭据。"""

import base64
from contextlib import contextmanager
import ctypes as ct
import datetime as dt
import getpass
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import quote
import warnings

from diagnostics import Notice

HERE = Path(__file__).resolve().parent
PROVIDER = "bailian/beijing"
HOST = "dashscope.aliyuncs.com"
CHAT = "/compatible-mode/v1/chat/completions"
MODEL = "qwen3.8-flash"
SEED = 20261203
MODELS_CHECK_MODE = "POST_AUTHORITATIVE"
PROFILE_ID = (
    f"{PROVIDER}/A={MODEL}/B={MODEL}/t0-s{SEED}-noThink-noStream-noTools/"
    f"caps280-280-220-260-32/schema1/{MODELS_CHECK_MODE}-v1"
)
PROMPT = "请复制平台 API Key，粘贴一次并回车；粘贴不显示文字以保护 Key；暂无 Key 可直接回车先做离线练习。"
FEES = """关于费用的说明（必读）
课程免费，不经运营方服务器，实时练习消耗你本人账号 API 额度。
首次配置验证也会发 1 次小请求；免费额度可用性、有效期及耗尽扣费规则以控制台为准。
按本版模型（2026-12-13 公开价）规划估算，跑完四课约几分钱；重跑、长文本与调价影响实费。
内置字数限制、有界重试与单次/单日护栏（本地防误操作保护，非平台封顶）。暂不想付费可选离线练习。
实时练习将把练习文本与必要上游结果直发本版指定服务商（阿里云百炼北京：https://dashscope.aliyuncs.com），运营方不收 Key 与内容。平台按服务协议处理，请只用虚构材料。
本机 Key 可经菜单或 reset-key 删除；疑泄须立即登录控制台作废原 Key。
别把 Key 发给任何人或截图。请留意系统剪贴板历史与云同步，本程序不读写剪贴板。"""


def data_dir():
    root = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    return (Path(root) if root else Path.home() / ".local" / "share") / "F03_MultiAgent"


def permitted_destination():
    # 换供应商必须先发布重新确认流程，旧档案及环境变量均不能自动沿用。
    if (PROVIDER, HOST, CHAT) != (
        "bailian/beijing",
        "dashscope.aliyuncs.com",
        "/compatible-mode/v1/chat/completions",
    ):
        raise Notice("服务商或目的地已更换。已阻止外发，请重新确认服务商与凭据。")


def child_env(env):
    """辅助命令只可继承系统路径等必要变量。调课本身不启动子进程。"""
    allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "PATHEXT"}
    return {k: v for k, v in env.items() if k.upper() in allowed}


def preflight(raw):
    if not isinstance(raw, str) or not raw or not re.fullmatch(r"[ -~]+", raw):
        raise Notice("请只粘贴单行完整 Key，不能有换行、控制符或非英文字符。")
    key = raw
    quoted = wrapped = False
    for _ in range(2):
        if not quoted and len(key) >= 2 and key[0] in "\"'" and key[-1] == key[0]:
            key = key[1:-1]
            quoted = True
        elif not wrapped and key.startswith(("Bearer ", "API_KEY=")):
            key = key[7:] if key.startswith("Bearer ") else key[8:]
            wrapped = True
        else:
            break
    if key.startswith("LTAI"):
        raise Notice(
            "这是 AccessKey 标识，请到百炼北京创建普通 API Key。无法识别所有访问密钥。"
        )
    if key.startswith("sk-sp-"):
        raise Notice("这是套餐专用 Key，请改用北京普通按量 Key。")
    if (
        key.count("sk-") > 1
        or "Bearer " in key
        or "API_KEY=" in key
        or re.fullmatch(r"(.{8,})\1", key)
    ):
        raise Notice("疑似重复粘贴或多个前缀。已暂停，请完整重贴一次。")
    if not key.startswith("sk-") or len(key) <= 3 or any(ch in key for ch in " \"'"):
        raise Notice("请使用北京站普通 sk- 开头的完整 Key，不要夹带空格或引号。")
    return key


def mask(key):
    return ("****" + (key[-4:] if len(key) >= 12 else "")) + f"（长度 {len(key)}）"


def redact(value, key=None):
    if isinstance(value, dict):
        return {redact(k, key): redact(v, key) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    if isinstance(value, str):
        if key:
            encoded = quote(key, safe="")
            for token in (
                encoded,
                re.sub(r"%[0-9A-F]{2}", lambda m: m[0].lower(), encoded),
                quote(key),
                key,
            ):
                value = value.replace(token, "[已隐藏]")
        # 人审和离线不访问凭据，也不导出疑似普通 Key。
        return re.sub(r"(?<![A-Za-z0-9])sk-[a-zA-Z0-9._~%+/=-]+", "[已隐藏]", value)
    return value


def drain_paste():
    """隐藏输入结束后丢弃同一批粘贴中的余行；绝不读取为菜单选择。"""
    time.sleep(0.08)
    if os.name == "nt":
        import msvcrt

        tail = []
        while msvcrt.kbhit():
            tail.append(msvcrt.getwch())
        return bool("".join(tail).strip("\r\n"))
    import select
    import termios

    pending = bool(select.select([sys.stdin], [], [], 0)[0])
    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    return pending


class HiddenInputUnavailable(Notice):
    """隐藏输入失败后直接结束交互，不能继续读菜单。"""


def hidden_key():
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            raw = getpass.getpass(PROMPT)
            extra = drain_paste()
    except (Exception, KeyboardInterrupt):
        raise HiddenInputUnavailable(
            "隐藏输入不可用，已停止。请在本机交互终端重试，切勿明文输入。"
        ) from None
    if extra:
        raise Notice("发现多行粘贴，已丢弃。请只复制一行。")
    return preflight(raw) if raw else None


def now_utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def dpapi(data, decrypt=False):
    class Blob(ct.Structure):
        _fields_ = [("size", ct.c_uint32), ("ptr", ct.c_void_p)]

    def blob(buf):
        return Blob(len(buf) - 1, ct.addressof(buf))

    buf = ct.create_string_buffer(data)
    salt = ct.create_string_buffer(PROFILE_ID.encode())
    result = Blob()
    lib = ct.windll.crypt32
    fn = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN。未指定 LOCAL_MACHINE。
    if not fn(
        ct.byref(blob(buf)), None, ct.byref(blob(salt)), None, None, 1, ct.byref(result)
    ):
        raise OSError
    try:
        return ct.string_at(result.ptr, result.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.ptr))


def protected_directory(path):
    """拒绝空 DACL、重解析点及允许普通用户组读写的目录。"""
    if os.name != "nt" or not os.environ.get("LOCALAPPDATA"):
        return False
    try:
        if path.lstat().st_file_attributes & 0x400:
            return False
    except (OSError, ValueError):
        return False
    api = ct.windll.advapi32
    descriptor, acl = ct.c_void_p(), ct.c_void_p()
    if api.GetNamedSecurityInfoW(
        str(path), 1, 4, None, None, ct.byref(acl), None, ct.byref(descriptor)
    ):
        return False
    try:
        if not acl.value:
            return False
        count = ct.c_ushort.from_address(acl.value + 4).value
        for i in range(count):
            ace = ct.c_void_p()
            if not api.GetAce(acl, i, ct.byref(ace)):
                return False
            if ct.c_ubyte.from_address(ace.value).value == 0:
                sid = ct.c_void_p(ace.value + 8)
                if any(api.IsWellKnownSid(sid, x) for x in (1, 11, 13, 17, 27, 28)):
                    return False
        return count > 0
    finally:
        ct.windll.kernel32.LocalFree(descriptor)


def credential_path(directory):
    return directory / "credential.bin"


def load_key(directory):
    permitted_destination()
    path = credential_path(directory)
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_bytes())
        if data["profile_id"] != PROFILE_ID:
            raise Notice("本机凭据属于其他档案，已阻止外发。请重新确认并配置。")
        if data["schema_version"] != 1 or not protected_directory(directory):
            raise ValueError
        stamp = data["verified_at_utc"]
        if not re.fullmatch(r"[0-9T:+.-]+", stamp) or dt.datetime.fromisoformat(
            stamp
        ).utcoffset() != dt.timedelta(0):
            raise ValueError
        key = preflight(
            dpapi(base64.b64decode(data["ciphertext"], validate=True), True).decode(
                "ascii"
            )
        )
        return key, stamp
    except Notice:
        raise
    except Exception:
        raise Notice("本机凭据损坏或当前用户无法解密，请重新配置。") from None


@contextmanager
def credential_lock():
    """跨窗口串行化最后的比较替换与删除，不在联网期间持锁。"""
    if os.name != "nt":
        yield
        return
    kernel = ct.windll.kernel32
    create = kernel.CreateMutexW
    create.restype = ct.c_void_p
    handle = ct.c_void_p(create(None, False, r"Local\F03_MultiAgent_Credential_v1"))
    if not handle:
        raise OSError
    try:
        if kernel.WaitForSingleObject(handle, 5000) not in (0, 128):
            raise OSError
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


def credential_version(directory):
    try:
        info = credential_path(directory).stat()
        return info.st_ino, info.st_mtime_ns, info.st_size
    except FileNotFoundError:
        return None


def remove_key(directory):
    with credential_lock():
        credential_path(directory).unlink(missing_ok=True)


def save_key(directory, key, stamp, *, expected=None):
    if os.name != "nt":
        return False
    tmp = None
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not protected_directory(directory):
            return False
        cipher = dpapi(key.encode("ascii"))
        if not cipher:
            return False
        data = dict(
            schema_version=1,
            profile_id=PROFILE_ID,
            verified_at_utc=stamp,
            ciphertext=base64.b64encode(cipher).decode("ascii"),
        )
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
            tmp = Path(f.name)
            f.write(json.dumps(data).encode())
            f.flush()
            os.fsync(f.fileno())
        with credential_lock():
            if credential_version(directory) != expected:
                return False
            os.replace(tmp, credential_path(directory))
        return True
    except Exception:
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
