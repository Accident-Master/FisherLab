"""Single dispatch layer. The current slot is mutable, receipts are insert-only."""

import threading, time, random, json, hashlib, os


def jitter():
    return random.uniform(2, 4)


from collections import deque
from .commands import FisherLabError, payload_digest

POLICY = dict(version="strict-1", attempts=3, repair=1, window=120, connect=10, read=60)
SOCIAL_POLICY = dict(POLICY, version="proposal-2", repair=2)
SAFE = {"connect_refused", "rate_limit"}
REPAIR = {"invalid_output"}
HARD = {
    "auth_error",
    "bad_request",
    "permission_denied",
    "insufficient_balance",
    "model_not_found",
    "unsafe_finish",
    "model_mismatch",
    "usage_bounds",
}
TARGETS = {}
LOCK = threading.Lock()


class Gate:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.limit = 2
        self.burst_limit = 8
        self.cool = 0
        self.bad = deque()
        self.success = 0
        self.half = False
        self.events = deque()
        self.next = 0
        self.blocked = None

    def enter(self, tokens, p, deadline, stop, burst=False):
        while True:
            check(p, stop)
            with self.lock:
                now = time.time()
                if self.blocked:
                    raise FisherLabError("REJECTED", self.blocked)
                if now >= deadline:
                    raise FisherLabError("REJECTED", "自动等待结束，已保存进度。")
                while self.events and self.events[0][0] <= now - 60:
                    self.events.popleft()
                if self.cool > deadline:
                    raise FisherLabError(
                        "REJECTED",
                        f"服务冷却中，至少等待 {int(self.cool - now) + 1} 秒。",
                    )
                if (
                    self.active < (1 if self.half else self.burst_limit if burst else self.limit)
                    and now >= max(self.cool, self.next)
                    and len(self.events) < (360 if burst else 120)
                    and (
                        not self.events
                        or sum(t for _, t in self.events) + tokens <= (1800000 if burst else 500000)
                    )
                ):
                    self.active += 1
                    if (
                        not getattr(p, "fast_fixture", False)
                        or os.getenv("FISHERLAB_PROFILE") != "qa"
                    ):
                        self.events.append((now, tokens))
                        # The free GLM endpoint can reject sequential bursts (1305).
                        self.next = now + (6 if getattr(p, "fixed_glm", False) else 0.06 if burst else 0.5)
                    return
            time.sleep(0.05)

    def leave(self, reason=None, after=0, detail="", success=False, burst=False):
        with self.lock:
            now = time.time()
            self.active -= 1
            if reason in HARD:
                self.blocked = detail
            if burst and reason in ("timeout","server_error","connect_refused","rate_limit"):
                self.burst_limit = max(1, self.burst_limit // 2)
                self.success = 0
                # Only Retry-After pauses a whole account. Unknown usage still needs explicit approval.
            if reason == "rate_limit":
                self.success = 0
                self.bad.append(now)
                while self.bad and self.bad[0] < now - 30:
                    self.bad.popleft()
                self.cool = max(self.cool, now + after)
                if len(self.bad) >= 3 or self.half:
                    self.limit = 1
                    self.cool = max(self.cool, now + (60 if self.half else 30))
                    self.half = True
            elif success and now >= self.cool:
                self.half = False
                self.success += 1
                if self.success >= 10:
                    self.limit = 2
                    if burst:
                        self.burst_limit = min(8,self.burst_limit+1)
                    self.success = 0
                    self.bad.clear()


def gate(p):
    with LOCK:
        account = hashlib.sha256(str(getattr(p, "_api_key", "")).encode()).digest()
        return TARGETS.setdefault(
            (getattr(p, "endpoint", ""), p.model, account), Gate()
        )


def check(p, stop):
    if (stop and stop.is_set()) or getattr(p, "revoked", lambda: False)():
        raise FisherLabError("INVALID_INPUT", "已暂停或撤回授权，已完成结果保留。")


def record(c, exp, key, event, ctx=None, **more):
    c.execute(
        "INSERT INTO fl_attempts VALUES(?,?,?,?,?,?)",
        (
            exp,
            key,
            ctx["attempt"],
            event,
            time.time(),
            json.dumps({**ctx, **more}, ensure_ascii=False),
        ),
    )


def terminal(c, exp, key, ctx, **more):
    if ctx is None:
        row = c.execute(
            "select meta from fl_attempts where experiment_id=? and task_id=? and event='send' order by attempt desc limit 1",
            (exp, key),
        ).fetchone()
        if not row:
            return
        ctx = json.loads(row[0])
    record(c, exp, key, "finish", ctx, **more)


def pending(c, exp, key):
    return c.execute(
        "select * from fl_attempts where experiment_id=? and task_id=? and event='finish' order by attempt desc limit 1",
        (exp, key),
    ).fetchone()


def permit(c, exp, key, prior):
    r = pending(c, exp, key)
    if not r:
        return False
    meta = json.loads(r["meta"])
    if time.time() < meta.get("due", 0):
        return False
    return bool(
        meta.get("auto")
        or c.execute(
            "select 1 from fl_attempts where experiment_id=? and task_id=? and attempt=? and event='authorize'",
            (exp, key, r["attempt"]),
        ).fetchone()
    )


def authorize(c, exp, b, key, attempt, unknown):
    row = c.execute(
        "select * from fl_jobs where experiment_id=? and branch_id=? and task_id=?",
        (exp, b, key),
    ).fetchone()
    last = pending(c, exp, key)
    if (
        not row
        or not last
        or last["attempt"] != attempt
        or row["status"] not in ("REJECTED", "UNKNOWN")
    ):
        raise FisherLabError("INVALID_INPUT", "任务已变化。")
    if row["status"] == "UNKNOWN" and unknown is not True:
        raise FisherLabError("INVALID_INPUT", "先核对账单，可能重复收费。")
    if row["reason_code"] in ("model_mismatch", "unsafe_finish", "usage_bounds"):
        raise FisherLabError("INVALID_INPUT", "型号或安全状态异常，请停止该任务。")
    c.execute(
        "insert or ignore into fl_attempts values(?,?,?,'authorize',?,?)",
        (
            exp,
            key,
            attempt,
            time.time(),
            json.dumps(dict(unknown=unknown, reservation=row["reserved_micro_cny"])),
        ),
    )


def inspect(c, exp, b):
    return [
        dict(x)
        for x in c.execute(
            """select j.task_id,task_kind,branch_id,round,person_id,status,reason_code,detail_zh,reserved_micro_cny,model,coalesce(max(a.attempt),0) attempts
        from fl_jobs j left join fl_attempts a using(experiment_id,task_id)
        where j.experiment_id=? and branch_id=? and status in ('REJECTED','UNKNOWN','SENDING') group by j.task_id""",
            (exp, b),
        )
    ]


def ledger(c, exp, b):
    return [
        dict(dict(x), meta=json.loads(x["meta"]))
        for x in c.execute(
            """select a.*,branch_id,round,task_kind,person_id,model from fl_attempts a join fl_jobs j using(experiment_id,task_id) where a.experiment_id=? and branch_id=? order by at""",
            (exp, b),
        )
    ]


def pause(until, deadline, p, stop, stream, pid):
    if until > deadline:
        raise FisherLabError(
            "REJECTED", f"服务冷却中，最早 {int(until - time.time()) + 1} 秒后续跑。"
        )
    while time.time() < until:
        check(p, stop)
        if stream:
            stream.emit("retry", pid, seconds=max(1, int(until - time.time() + 1)))
        time.sleep(min(1, max(0, until - time.time())))
    if stream:
        stream.emit("retry", pid, seconds=0)


def decision_blocks(c, exp, b, r):
    """Only expose known, settled format failures for one-click repair."""
    pending_formats = []
    blocked = False
    for row in c.execute(
        "select task_id,status,reason_code from fl_jobs where experiment_id=? "
        "and branch_id=? and round=? and task_kind='decision' "
        "and status in ('REJECTED','SENDING','UNKNOWN') order by task_id",
        (exp, b, r),
    ):
        key = row["task_id"]
        last = pending(c, exp, key)
        if not last or row["status"] == "SENDING":
            blocked = True
            continue
        meta = json.loads(last["meta"])
        if c.execute(
            "select 1 from fl_attempts where experiment_id=? and task_id=? "
            "and attempt=? and event='authorize'", (exp, key, last["attempt"])
        ).fetchone():
            continue
        if row["status"] == "UNKNOWN" or meta.get("unknown"):
            blocked = True
        elif meta.get("auto"):
            continue
        elif (row["reason_code"] == meta.get("reason") == "invalid_output"
              and meta.get("http") == 200):
            pending_formats.append([key, last["attempt"]])
        else:
            blocked = True
    return blocked, [] if blocked else pending_formats


def public_receipts(c, exp, b):
    tasks = inspect(c, exp, b)
    attempts = ledger(c, exp, b)
    for item in tasks + attempts:
        if item["task_kind"] == "survey":
            item["task_id"] = payload_digest([exp, "questionnaire", item["task_id"]])
            item["person_id"] = None
            for k in ("pid", "slot"):
                item.get("meta", {}).pop(k, None)
    return dict(tasks=tasks, ledger=attempts)


def authorize_public(c, exp, b, key, attempt, unknown):
    for a in inspect(c, exp, b):
        if (
            a["task_kind"] == "survey"
            and payload_digest([exp, "questionnaire", a["task_id"]]) == key
        ):
            key = a["task_id"]
            break
    return authorize(c, exp, b, key, attempt, unknown)
