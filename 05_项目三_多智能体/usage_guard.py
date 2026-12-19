"""按当地日期事务预占。确认、计数和回退使用同一个独立账本。"""

from contextlib import closing, contextmanager
from datetime import date
import sqlite3
import sys
import threading
import time

from diagnostics import Failure


def confirm(message):
    print(message + " 输入“确认”继续，直接回车取消：", file=sys.stderr, flush=True)
    return input().strip() == "确认"


class Guard:
    def __init__(self, directory, ask=confirm, today=date.today, clock=time.monotonic):
        self.path = directory / "usage_guard.db"
        self.ask = ask
        self.today = today
        self.clock = clock
        self._reserve_lock = threading.Lock()

    @contextmanager
    def transaction(self, deadline=None):
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            wait = 5 if deadline is None else min(5, max(0, deadline - self.clock()))
            with closing(
                sqlite3.connect(self.path, timeout=wait, isolation_level=None)
            ) as db:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("""CREATE TABLE IF NOT EXISTS daily(
                                day TEXT PRIMARY KEY, n INTEGER NOT NULL CHECK(n BETWEEN 0 AND 120),
                                confirmed INTEGER NOT NULL CHECK(confirmed IN (0,1)))""")
                    yield db
        except (sqlite3.Error, OSError):
            raise Failure("GUARD-DB") from None

    def reserve(self, deadline):
        # 只让同一窗口的线程排队。等待输入时，其他窗口仍能写账本。
        with self._reserve_lock:
            day = self.today().isoformat()
            number = self._try_reserve(day, deadline, approved=False)
            if number is None:
                if not self.ask(
                    "今日将达到 60 次，继续可能计费。此为本地防误操作保护，非平台封顶。"
                ):
                    raise Failure("GUARD-DAILY", "今日 60 次提醒未确认，已暂停。")
                number = self._try_reserve(day, deadline, approved=True)
            return day, number

    def _try_reserve(self, day, deadline, *, approved):
        with self.transaction(deadline) as db:
            if not approved:
                db.execute("INSERT OR IGNORE INTO daily VALUES (?,0,0)", (day,))
            row = db.execute(
                "SELECT n,confirmed FROM daily WHERE day=?", (day,)
            ).fetchone()
            if row is None:
                raise Failure("GUARD-DB")
            n, confirmed = row
            if (
                type(n) is not int
                or not 0 <= n <= 120
                or type(confirmed) is not int
                or confirmed not in (0, 1)
            ):
                raise Failure("GUARD-DB")
            if self.clock() >= deadline or self.today().isoformat() != day:
                raise Failure("DEADLINE")
            if n >= 120:
                raise Failure("GUARD-DAILY")
            if n >= 59 and not confirmed and not approved:
                return None
            if approved and not confirmed:
                db.execute("UPDATE daily SET n=n+1,confirmed=1 WHERE day=?", (day,))
            else:
                db.execute("UPDATE daily SET n=n+1 WHERE day=?", (day,))
            return n + 1

    def unsent(self, day):
        with self.transaction() as db:
            if (
                db.execute(
                    "UPDATE daily SET n=n-1 WHERE day=? AND n>0", (day,)
                ).rowcount
                != 1
            ):
                raise Failure("GUARD-DB")
