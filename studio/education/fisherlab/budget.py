"""Shared integer micro-CNY budget pool, concurrency-safe reservation, and rate limiter."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from .commands import FisherLabError, now_iso
from .schema import connect_fl, ensure_fl_schema

DEFAULT_MAX_REQUESTS = 30
DEFAULT_MAX_INPUT_TOKENS = 120_000
DEFAULT_MAX_OUTPUT_TOKENS = 24_000
DEFAULT_MAX_COST_MICRO_CNY = 0

MAX_CONCURRENCY_DEFAULT = 2
MAX_CONCURRENCY_HARD = 4
MAX_STARTS_PER_SEC = 2
CONSECUTIVE_ERROR_PAUSE_THRESHOLD = 3


class StartRateLimiter:
    """Thread-safe start-rate limiter (<= 2 starts/sec, injectable clock for deterministic tests)."""

    def __init__(
        self,
        max_per_sec: float = MAX_STARTS_PER_SEC,
        *,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_interval = 1.0 / max(0.1, float(max_per_sec))
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def acquire(self) -> float:
        with self._lock:
            now = self._clock()
            wait = max(0.0, self._next_allowed - now)
            if wait > 0:
                self._sleep(wait)
                now = self._clock()
            self._next_allowed = max(now, self._next_allowed) + self._min_interval
            return wait


class CircuitBreaker:
    """Pause queue after 3 consecutive identical provider errors."""

    def __init__(self, threshold: int = CONSECUTIVE_ERROR_PAUSE_THRESHOLD) -> None:
        self.threshold = max(1, int(threshold))
        self._last_code: str | None = None
        self._streak = 0
        self.tripped = False
        self.tripped_reason: str | None = None

    def record_success(self) -> None:
        self._last_code = None
        self._streak = 0

    def record_error(self, code: str) -> bool:
        if code == self._last_code:
            self._streak += 1
        else:
            self._last_code = code
            self._streak = 1
        if self._streak >= self.threshold:
            self.tripped = True
            self.tripped_reason = code
        return self.tripped


def init_budget_row(
    conn,
    experiment_id: str,
    *,
    max_requests: int = DEFAULT_MAX_REQUESTS,
    max_input_tokens: int = DEFAULT_MAX_INPUT_TOKENS,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    max_cost_micro_cny: int = DEFAULT_MAX_COST_MICRO_CNY,
) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO fl_budget_entries (
            experiment_id, max_requests, max_input_tokens, max_output_tokens, max_cost_micro_cny, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            experiment_id,
            max(0, int(max_requests)),
            max(0, int(max_input_tokens)),
            max(0, int(max_output_tokens)),
            max(0, int(max_cost_micro_cny)),
            now_iso(),
        ),
    )

    if conn.execute("select changes()").fetchone()[0]:
        _record(conn, experiment_id)


def _record(conn, exp):
    conn.execute(
        """insert into fl_cash_versions(experiment_id,micro,used,held,at)
       select experiment_id,max_cost_micro_cny,used_micro_cny,reserved_micro_cny+frozen_unknown_micro_cny,? from fl_budget_entries where experiment_id=?""",
        (now_iso(), exp),
    )


def get_budget_status(db_path: str | Path, experiment_id: str) -> dict[str, Any]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM fl_budget_entries WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()
        if row is None:
            return {
                "experiment_id": experiment_id,
                "max_requests": 0,
                "max_input_tokens": 0,
                "max_output_tokens": 0,
                "max_cost_micro_cny": 0,
                "reserved_requests": 0,
                "reserved_input_tokens": 0,
                "reserved_output_tokens": 0,
                "reserved_micro_cny": 0,
                "used_requests": 0,
                "used_input_tokens": 0,
                "used_output_tokens": 0,
                "used_micro_cny": 0,
                "frozen_unknown_requests": 0,
                "frozen_unknown_micro_cny": 0,
                "emergency_stop": False,
            }
        d = dict(row)
        d["emergency_stop"] = bool(d["emergency_stop"])
        return d
    finally:
        conn.close()


def reserve_job_budget(
    db_path: str | Path,
    *,
    experiment_id: str,
    branch_id: str,
    round_num: int,
    task_id: str,
    task_kind: str,
    person_id: str | None,
    input_digest: str,
    model: str,
    est_input_tokens: int,
    est_output_tokens: int,
    reserve_micro_cny: int,
    attempt=None,
    frozen=None,
    metadata=None,
) -> tuple[str, dict[str, Any] | None]:
    """Atomically reserve the cash amount before sending ANY outbound request.

    Returns `(status, existing_job)` where status is one of:
    - `'PROCEED'`: reserved cleanly; caller may call provider
    - `'REPLAY'`: already validated/applied; reuse `result_json`
    - `'UNKNOWN'`: prior attempt sent without verified response; NEVER auto-retry!
    - `'BUDGET_LIMIT'`: insufficient funds
    - `'EMERGENCY_STOP'`: operator stopped outbound requests
    """
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM fl_jobs WHERE experiment_id = ? AND task_id = ?",
            (experiment_id, task_id),
        ).fetchone()
        from . import recovery

        if existing is not None:
            st = existing["status"]
            if existing["input_digest"] != input_digest:
                return "CONFLICT", dict(existing)
            if st in ("VALIDATED", "APPLIED"):
                return "REPLAY", dict(existing)
            if (
                st not in ("REJECTED", "UNKNOWN")
                or not attempt
                or not recovery.permit(conn, experiment_id, task_id, existing)
            ):
                return ("REJECTED" if st == "REJECTED" else "UNKNOWN"), dict(existing)
            if (
                recovery.pending(conn, experiment_id, task_id)["attempt"] + 1
                != attempt["attempt"]
            ):
                return "CONFLICT", dict(existing)
        bud = conn.execute(
            "SELECT * FROM fl_budget_entries WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        if bud is None or bool(bud["emergency_stop"]):
            conn.execute("COMMIT")
            return "EMERGENCY_STOP", None

        est_in = max(0, int(est_input_tokens))
        est_out = max(0, int(est_output_tokens))
        res_u = max(0, int(reserve_micro_cny))

        remaining = (
            bud["max_cost_micro_cny"]
            - bud["used_micro_cny"]
            - bud["reserved_micro_cny"]
            - bud["frozen_unknown_micro_cny"]
        )
        from ..glm_flash import permits_zero

        if remaining < res_u or (
            res_u <= 0
            and not (reserve_micro_cny == 0 and permits_zero(model, metadata))
        ):
            conn.execute("COMMIT")
            return "BUDGET_LIMIT", dict(remaining=max(remaining, 0), required=res_u,
                                            in_flight=bud["reserved_micro_cny"])

        if existing:
            for table in [
                "fl_jobs",
                "fl_job_usage",
                "fl_provider_log",
                "fl_task_times",
            ]:
                conn.execute(
                    "delete from " + table + " where experiment_id=? and task_id=?",
                    (experiment_id, task_id),
                )
        if attempt:
            recovery.record(
                conn, experiment_id, task_id, "send", attempt, reservation=res_u
            )
            conn.execute(
                "insert or ignore into fl_inputs values(?,?,?)",
                (experiment_id, task_id, frozen),
            )
        now = now_iso()
        conn.execute(
            """
            UPDATE fl_budget_entries SET
                reserved_requests = reserved_requests + 1,
                reserved_input_tokens = reserved_input_tokens + ?,
                reserved_output_tokens = reserved_output_tokens + ?,
                reserved_micro_cny = reserved_micro_cny + ?,
                updated_at = ?
            WHERE experiment_id = ?
            """,
            (est_in, est_out, res_u, now, experiment_id),
        )
        conn.execute(
            """
            INSERT INTO fl_jobs (
                experiment_id, task_id, branch_id, round, task_kind, person_id,
                input_digest, status, origin, model, input_tokens, output_tokens,
                reserved_micro_cny, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'SENDING', 'deepseek', ?, ?, ?, ?, ?, ?)
            """,
            (
                experiment_id,
                task_id,
                branch_id,
                int(round_num),
                task_kind,
                person_id,
                input_digest,
                model,
                est_in,
                est_out,
                res_u,
                now,
                now,
            ),
        )
        if metadata:
            import json

            conn.execute(
                "insert into fl_provider_log values(?,?,?,?,?,?)",
                (
                    experiment_id,
                    task_id,
                    metadata["vendor"],
                    metadata["host"],
                    json.dumps(metadata["price"]),
                    metadata["mode"],
                ),
            )
            conn.execute(
                "update fl_jobs set origin=? where experiment_id=? and task_id=?",
                (metadata["vendor"], experiment_id, task_id),
            )
        conn.execute("COMMIT")
        return "PROCEED", None
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def finalize_job_budget(
    db_path: str | Path,
    *,
    experiment_id: str,
    task_id: str,
    status: str,  # VALIDATED | REJECTED | UNKNOWN | CANCELLED
    origin: str,
    actual_model: str | None,
    reason_code: str | None,
    detail_zh: str,
    input_tokens: int,
    output_tokens: int,
    actual_micro_cny: int,
    usage_estimated: bool,
    result_json: str | None,
    attempt=None,
    cache_hit_tokens: int | None = None,
    tariff: str | None = None,
) -> None:
    """Reconcile reserved budget against actual usage, or freeze on UNKNOWN."""
    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            "SELECT input_tokens, output_tokens, reserved_micro_cny, status FROM fl_jobs WHERE experiment_id = ? AND task_id = ?",
            (experiment_id, task_id),
        ).fetchone()
        from . import recovery

        if attempt:
            latest = conn.execute(
                "select max(attempt) from fl_attempts where experiment_id=? and task_id=?",
                (experiment_id, task_id),
            ).fetchone()[0]
            if attempt["attempt"] != latest or not job or job["status"] != "SENDING":
                conn.execute(
                    "insert or ignore into fl_attempts values(?,?,?,'late',?,?)",
                    (
                        experiment_id,
                        task_id,
                        attempt["attempt"],
                        time.time(),
                        __import__("json").dumps(
                            dict(
                                usage=[input_tokens, output_tokens],
                                cost=actual_micro_cny,
                                returned=actual_model,
                                request_id=attempt.get("request_id"),
                            )
                        ),
                    ),
                )
                conn.commit()
                return False
        if job is None or job["status"] != "SENDING":
            conn.execute("ROLLBACK")
            return
        recovery.terminal(
            conn,
            experiment_id,
            task_id,
            attempt,
            status=status,
            reason=reason_code,
            returned=actual_model,
            usage=[input_tokens, output_tokens],
            cost=actual_micro_cny,
            unknown=status == "UNKNOWN",
            reservation=job["reserved_micro_cny"],
        )
        res_in = int(job["input_tokens"])
        res_out = int(job["output_tokens"])
        res_u = int(job["reserved_micro_cny"])
        now = now_iso()

        conn.execute(
            """
            UPDATE fl_jobs SET
                status=?, origin=?, actual_model=?, reason_code=?, detail_zh=?,
                input_tokens=?, output_tokens=?, actual_micro_cny=?, usage_estimated=?,
                result_json=?, updated_at=?
            WHERE experiment_id=? AND task_id=?
            """,
            (
                status,
                origin,
                actual_model,
                reason_code,
                detail_zh[:240],
                int(input_tokens),
                int(output_tokens),
                int(actual_micro_cny),
                1 if usage_estimated else 0,
                result_json,
                now,
                experiment_id,
                task_id,
            ),
        )

        if tariff in ("peak", "offpeak") or cache_hit_tokens is not None:
            conn.execute(
                "INSERT INTO fl_job_usage VALUES(?,?,?,?)",
                (experiment_id, task_id, cache_hit_tokens, tariff),
            )
        if status == "CANCELLED":
            # Only unsent cancelled jobs release reservation
            conn.execute(
                """
                UPDATE fl_budget_entries SET
                    reserved_requests = MAX(0, reserved_requests - 1),
                    reserved_input_tokens = MAX(0, reserved_input_tokens - ?),
                    reserved_output_tokens = MAX(0, reserved_output_tokens - ?),
                    reserved_micro_cny = MAX(0, reserved_micro_cny - ?),
                    updated_at = ?
                WHERE experiment_id = ?
                """,
                (res_in, res_out, res_u, now, experiment_id),
            )
        elif status == "UNKNOWN":
            # Freeze possible spend permanently until operator explicitly reviews
            conn.execute(
                """
                UPDATE fl_budget_entries SET
                    reserved_requests = MAX(0, reserved_requests - 1),
                    reserved_input_tokens = MAX(0, reserved_input_tokens - ?),
                    reserved_output_tokens = MAX(0, reserved_output_tokens - ?),
                    reserved_micro_cny = MAX(0, reserved_micro_cny - ?),
                    frozen_unknown_requests = frozen_unknown_requests + 1,
                    frozen_unknown_micro_cny = frozen_unknown_micro_cny + ?,
                    used_requests = used_requests + 1,
                    used_input_tokens = used_input_tokens + ?,
                    used_output_tokens = used_output_tokens + ?,
                    updated_at = ?
                WHERE experiment_id = ?
                """,
                (
                    res_in,
                    res_out,
                    res_u,
                    res_u,
                    max(res_in, int(input_tokens)),
                    max(res_out, int(output_tokens)),
                    now,
                    experiment_id,
                ),
            )
        else:
            # VALIDATED or REJECTED -> reconcile exact actuals (or 0 if supplier explicitly refused pre-billing)
            conn.execute(
                """
                UPDATE fl_budget_entries SET
                    reserved_requests = MAX(0, reserved_requests - 1),
                    reserved_input_tokens = MAX(0, reserved_input_tokens - ?),
                    reserved_output_tokens = MAX(0, reserved_output_tokens - ?),
                    reserved_micro_cny = MAX(0, reserved_micro_cny - ?),
                    used_requests = used_requests + 1,
                    used_input_tokens = used_input_tokens + ?,
                    used_output_tokens = used_output_tokens + ?,
                    used_micro_cny = used_micro_cny + ?,
                    updated_at = ?
                WHERE experiment_id = ?
                """,
                (
                    res_in,
                    res_out,
                    res_u,
                    int(input_tokens),
                    int(output_tokens),
                    int(actual_micro_cny),
                    now,
                    experiment_id,
                ),
            )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def update_budget_limits(
    db_path: str | Path,
    experiment_id: str,
    *,
    max_cost_micro_cny: int,
    emergency_stop: bool | None = None,
    max_requests=None,
    max_input_tokens=None,
    max_output_tokens=None,
) -> None:
    if type(max_cost_micro_cny) != int or max_cost_micro_cny < 0:
        raise FisherLabError("INVALID_INPUT", "预算上限不得为负数。")
    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        init_budget_row(conn, experiment_id)
        cur = conn.execute(
            "update fl_budget_entries set max_cost_micro_cny=?,updated_at=? where experiment_id=? and max_cost_micro_cny!=?",
            (max_cost_micro_cny, now_iso(), experiment_id, max_cost_micro_cny),
        )
        if cur.rowcount:
            _record(conn, experiment_id)
        if emergency_stop is not None:
            conn.execute(
                "update fl_budget_entries set emergency_stop=? where experiment_id=?",
                (int(emergency_stop), experiment_id),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()
