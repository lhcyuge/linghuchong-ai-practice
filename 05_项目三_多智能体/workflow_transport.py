"""四课与配置共用的一次运行。每步的重试计数只初始化一次。"""

from email.utils import parsedate_to_datetime
import json
import math
import random
import re
import socket
import ssl
import sys
import time

from diagnostics import Failure, Notice, classify
from local_http import send, strict
import student_config as cfg
from usage_guard import Guard, confirm

PROBE_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
PROBE_MESSAGES = [
    {"role": "user", "content": '虚构课堂连通练习。请仅输出 JSON {"ok":true}。'}
]


def payload(lesson, role, messages):
    schema = None
    if lesson == 0:
        cap, schema = 32, PROBE_SCHEMA
    elif lesson in (1, 2):
        cap = 280
    elif lesson in (3, 4):
        from review_workflow import A_SCHEMA, B_SCHEMA

        cap, schema = (220, A_SCHEMA) if role == "A" else (260, B_SCHEMA)
    else:
        raise Notice("课号无效。")
    if type(cap) is not int or not 1 <= cap <= 768:
        raise Failure("GUARD-LEN")
    body = dict(
        model=cfg.MODEL,
        messages=messages,
        temperature=0,
        seed=cfg.SEED,
        enable_thinking=False,
        stream=False,
        max_tokens=cap,
    )
    if schema:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "f03_probe" if lesson == 0 else "agent_output",
                "strict": True,
                "schema": schema,
            },
        }
    return body


def get_usage(data):
    if data is None:
        return None
    if not isinstance(data, dict):
        raise Failure("OUTPUT-USAGE")
    counts = {}
    for name in (
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "cached_tokens",
        "reasoning_tokens",
    ):
        if name in data:
            if type(data[name]) is not int or data[name] < 0:
                raise Failure("OUTPUT-USAGE")
            counts[name] = data[name]
    for field, name in (
        ("prompt_tokens_details", "cached_tokens"),
        ("completion_tokens_details", "reasoning_tokens"),
    ):
        detail = data.get(field)
        if detail is not None:
            if not isinstance(detail, dict):
                raise Failure("OUTPUT-USAGE")
            if name in detail:
                if name in counts and counts[name] != detail[name]:
                    raise Failure("OUTPUT-USAGE")
                counts[name] = detail[name]
    if any(type(x) is not int or x < 0 for x in counts.values()):
        raise Failure("OUTPUT-USAGE")
    if "prompt_tokens" in counts and "completion_tokens" in counts:
        total = counts["prompt_tokens"] + counts["completion_tokens"]
        if (
            counts.get("total_tokens", total) != total
            or counts.get("cached_tokens", 0) > counts["prompt_tokens"]
            or counts.get("reasoning_tokens", 0) > counts["completion_tokens"]
        ):
            raise Failure("OUTPUT-USAGE")
    return counts or None


def usage_line(usage):
    if not usage or not {"prompt_tokens", "completion_tokens"} <= usage.keys():
        return "本次用量未知：平台未返回（费用未知，以账单为准）"
    a, b = usage["prompt_tokens"], usage["completion_tokens"]
    return f"本次用量：输入 {a:,} / 输出 {b:,} tokens（按 2026-12-13 公开价估算约 ¥{(8 * a + 27 * b) / 10000000:.7f}）"


def answer(data, attempt):
    if not isinstance(data, dict):
        raise Failure("UNKNOWN")
    choices = data.get("choices")
    if (
        not isinstance(choices, list)
        or len(choices) != 1
        or not isinstance(choices[0], dict)
    ):
        raise Failure("UNKNOWN")
    choice = choices[0]
    finish = choice.get("finish_reason")
    attempt["finish_reason"] = (
        finish
        if finish in ("stop", "length", "tool_calls", "content_filter")
        else "other"
    )
    message = choice.get("message")
    if finish == "content_filter" or (
        isinstance(message, dict) and message.get("refusal")
    ):
        raise Failure("CONTENT-FILTER")
    attempt["usage"] = get_usage(data.get("usage"))
    if finish == "length":
        raise Failure("OUTPUT-LENGTH")
    if not isinstance(message, dict):
        raise Failure("OUTPUT-MISSING")
    if (
        finish in ("tool_calls", "function_call")
        or message.get("tool_calls")
        or message.get("function_call")
    ):
        raise Failure("OUTPUT-TOOL")
    if finish != "stop":
        raise Failure("OUTPUT-FINISH")
    raw = message.get("content")
    if not isinstance(raw, str) or not raw.strip():
        raise Failure("OUTPUT-EMPTY")
    if message.get("reasoning_content") not in (None, "") or re.search(
        r"</?(?:think|analysis|reasoning)\b|<\|channel\|>", raw, re.I
    ):
        raise Failure("OUTPUT-REASONING")
    try:
        raw.encode("utf-8")
    except UnicodeError:
        raise Failure("OUTPUT-JSON") from None
    return raw


def probe_check(raw):
    try:
        obj = strict(raw)
        if isinstance(obj, dict) and set(obj) == {"ok"} and obj["ok"] is True:
            return {"ok": True}
    except (ValueError, RecursionError):
        pass
    raise Failure("SCHEMA-INCOMPAT")


def retry_after(value, wall=time.time):
    if not isinstance(value, str):
        return 0
    text = value.strip()
    if re.fullmatch(r"[0-9]+", text):
        return float(text)
    try:
        parsed = parsedate_to_datetime(text)
        return max(0, parsed.timestamp() - wall()) if parsed.tzinfo else 0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def log_attempt(directory, key, a):
    row = dict(
        timestamp=cfg.now_utc(),
        stage=a["stage"],
        profile_id=cfg.PROFILE_ID,
        model_id=cfg.MODEL,
    )
    for field in (
        "error_code",
        "http_status",
        "latency_ms",
        "attempt_index",
        "budget_snapshot",
        "request_id",
    ):
        if field in a:
            row[field] = a[field]
    try:
        folder = directory / "logs"
        folder.mkdir(exist_ok=True, mode=0o700)
        with (folder / "run.log").open("a", encoding="utf-8") as file:
            file.write(json.dumps(cfg.redact(row, key), ensure_ascii=False) + "\n")
    except OSError:
        pass  # 日志不可写也不能再发一次请求。


class Run:
    def __init__(
        self,
        lesson,
        key,
        directory,
        *,
        transport=send,
        ask=confirm,
        clock=time.monotonic,
        sleep=time.sleep,
        jitter=random.uniform,
        wall=time.time,
    ):
        self.lesson, self.key, self.directory = lesson, key, directory
        self.clock, self.sleep, self.jitter, self.wall = clock, sleep, jitter, wall
        self.transport = transport
        self.ask = ask
        self.guard = Guard(directory, ask, clock=clock)
        self.deadline = clock() + (150 if lesson else 60)
        self.attempts = []
        self.physical = 0

    def once(self, role, body, deadline):
        cfg.permitted_destination()
        if self.physical >= 6:
            raise Failure("GUARD-RUN")
        if self.clock() >= deadline:
            raise Failure("DEADLINE")
        day, count = self.guard.reserve(deadline)
        if self.clock() >= deadline:
            self.guard.unsent(day)
            raise Failure("DEADLINE")
        attempt = dict(
            stage=role,
            attempt_index=len(self.attempts) + 1,
            budget_snapshot=count,
            submission="UNCERTAIN",
            usage=None,
            accepted=False,
        )
        self.attempts.append(attempt)
        self.physical += 1
        try:
            try:
                reply = self.transport(
                    body,
                    self.key,
                    deadline=deadline,
                    connect_timeout=10,
                    read_timeout=45 if self.lesson else 25,
                )
            except ssl.SSLError:
                raise Failure("NET-TLS") from None
            except (ConnectionRefusedError, socket.gaierror):
                raise Failure("NET-CONNECT") from None
            except Failure:
                raise
            except Exception:
                raise Failure("POST-UNCERTAIN") from None
        except Failure as failure:
            if failure.kind in ("NET-CONNECT", "NET-TLS"):
                attempt["submission"] = "NOT_SENT"
                self.physical -= 1
                self.guard.unsent(day)
            raise
        attempt.update(submission="SENT", http_status=reply.status)
        if isinstance(reply.request_id, str) and re.fullmatch(
            r"[a-zA-Z0-9_-]{8,80}", reply.request_id
        ):
            if cfg.redact(reply.request_id, self.key) == reply.request_id:
                attempt["request_id"] = reply.request_id
        kind = classify(
            reply.status, reply.data, "chat" if self.lesson else "probe", reply.portal
        )
        if kind:
            if kind == "RATE-429":
                delay = retry_after(reply.retry_after, self.wall)
                if math.isfinite(delay):
                    attempt["retry_after"] = delay
            raise Failure(kind)
        if self.clock() >= deadline:
            raise Failure("DEADLINE")
        raw = answer(reply.data, attempt)
        if not self.lesson and (attempt["usage"] or {}).get("reasoning_tokens", 0):
            raise Failure("OUTPUT-REASONING")
        return cfg.redact(raw, self.key)

    def call(self, role, messages, validate):
        body = payload(self.lesson, role, messages)
        deadline = min(self.deadline, self.clock() + 60)
        connect_retries = rate_retries = business_retries = 0
        while True:
            start, before = self.clock(), len(self.attempts)
            try:
                raw = self.once(role, body, deadline)
                checked = validate(raw)
                if self.clock() >= deadline:
                    raise Failure("DEADLINE")
                a = self.attempts[-1]
                a["accepted"] = True
                return dict(
                    raw=raw,
                    **checked,
                    receipt={
                        "attempt_index": a["attempt_index"],
                        "usage": a["usage"],
                        "finish_reason": "stop",
                    },
                )
            except Failure as exc:
                if before == len(self.attempts):
                    raise
                a = self.attempts[-1]
                if not self.lesson and exc.kind.startswith("OUTPUT-"):
                    exc = Failure("SCHEMA-INCOMPAT")
                a["error_code"] = exc.code
                if exc.kind == "NET-CONNECT" and connect_retries < 1:
                    connect_retries += 1
                    delay = 2
                elif exc.kind == "RATE-429" and rate_retries < 2:
                    delay = max(
                        (2, 5)[rate_retries] * self.jitter(0.8, 1.2),
                        a.get("retry_after", math.inf),
                    )
                    rate_retries += 1
                elif (
                    self.lesson
                    and exc.kind.startswith("OUTPUT-")
                    and exc.kind != "OUTPUT-USAGE"
                    and not business_retries
                ):
                    business_retries += 1
                    delay = 0
                else:
                    raise exc
                if self.clock() + delay >= deadline:
                    raise exc
                if self.physical >= 6:
                    raise Failure("GUARD-RUN")
            finally:
                if before < len(self.attempts):
                    a = self.attempts[-1]
                    a["latency_ms"] = int((self.clock() - start) * 1000)
                    log_attempt(self.directory, self.key, a)
                    if a["submission"] != "NOT_SENT":
                        print(usage_line(a["usage"]), file=sys.stderr, flush=True)
            if delay:
                self.sleep(delay)

    def probe(self):
        if self.lesson:
            raise Notice("请单独执行配置验证。")
        self.call("probe", PROBE_MESSAGES, probe_check)
