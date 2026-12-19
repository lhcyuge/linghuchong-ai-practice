"""只允许百炼北京 Chat。无系统代理查找、无跳转、无原始诊断外传。"""

from dataclasses import dataclass
import http.client
import json
from queue import Queue, Empty
import ssl
import threading
import time

import student_config as config
from diagnostics import Failure


@dataclass
class Reply:
    status: int
    data: object = None
    retry_after: str | None = None
    portal: bool = False
    request_id: str | None = None


def strict(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("INVALID_CONSTANT")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=constant)


def send(
    body,
    key,
    *,
    deadline,
    connect_timeout,
    read_timeout,
    connection_factory=http.client.HTTPSConnection,
):
    config.permitted_destination()
    encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    result = Queue()
    lock = threading.Lock()
    cancelled = threading.Event()
    started = threading.Event()
    connected = threading.Event()
    connect_by = min(deadline, time.monotonic() + connect_timeout)

    def exchange():
        conn = None
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs()
            conn = connection_factory(
                "dashscope.aliyuncs.com",
                context=context,
                timeout=max(0.001, connect_by - time.monotonic()),
            )
            conn.connect()
            with lock:
                if cancelled.is_set() or time.monotonic() >= connect_by:
                    raise TimeoutError
                # 从 request 之前起一律保守地视作可能已发。
                conn.sock.settimeout(min(read_timeout, deadline - time.monotonic()))
                started.set()
                connected.set()
            conn.request(
                "POST",
                "/compatible-mode/v1/chat/completions",
                body=encoded,
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                },
            )
            response = conn.getresponse()
            status = response.status
            if 300 <= status < 400:
                return Reply(status)
            limit = 1024 * 1024
            expected = response.length
            raw = response.read(limit + 1)
            if len(raw) > limit or (expected is not None and len(raw) != expected):
                return Failure("POST-UNCERTAIN")
            portal = (
                response.headers.get_content_type() == "text/html"
                or raw.lstrip().startswith(b"<")
            )
            try:
                data = strict(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                data = None
            return Reply(
                status,
                data,
                response.getheader("Retry-After"),
                portal,
                response.getheader("x-request-id"),
            )
        except ssl.SSLError:
            return Failure("POST-UNCERTAIN" if started.is_set() else "NET-TLS")
        except Exception:
            return Failure("POST-UNCERTAIN" if started.is_set() else "NET-CONNECT")
        finally:
            if conn:
                conn.close()

    def worker():
        try:
            result.put(exchange())
        except Exception:
            result.put(Failure("POST-UNCERTAIN"))
        finally:
            connected.set()

    # socket 超时管不到系统 DNS，也挡不住持续滴流。外层独立计时，
    # 超时后即使解析才返回，也不能再开始请求。
    threading.Thread(target=worker, daemon=True).start()
    connected.wait(max(0, connect_by - time.monotonic()))
    with lock:
        if not connected.is_set():
            cancelled.set()
            raise Failure("NET-CONNECT")
    try:
        response = result.get(
            timeout=max(0, min(read_timeout, deadline - time.monotonic()))
        )
    except Empty:
        cancelled.set()
        raise Failure("POST-UNCERTAIN") from None
    if isinstance(response, Failure):
        raise response
    return response
