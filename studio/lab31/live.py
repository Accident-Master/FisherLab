"""Per-owner, per-run transient results. Nothing in this buffer is fed into decisions."""

import asyncio, json, secrets, threading, time
from datetime import datetime, timezone
from starlette.responses import StreamingResponse


class Channel:
    def __init__(self, exp, branch, r, rev):
        self.run = secrets.token_hex(12)
        self.base = dict(
            experiment_id=exp, branch_id=branch, run_id=self.run, round=r, revision=rev
        )
        self.rows = []
        self.lock = threading.Lock()
        self.done = set()
        self.closed = False
        self.total = 0
        self.updated = time.monotonic()

    def emit(self, kind, pid=None, source="rule", **data):
        with self.lock:
            if self.closed:
                return
            if kind == "round_started":
                self.total = data["total"]
            if kind == "decision_validated":
                if pid in self.done:
                    return
                self.done.add(pid)
            if kind == "preview_retracted":
                self.done.clear()
            self.updated = time.monotonic()
            task = f"{self.base['branch_id']}/{self.base['round']}/{pid}" if pid else ""
            seq = len(self.rows) + 1
            event_id = task if kind == "feed_item" else f"{self.run}/{seq}"
            self.rows.append(
                dict(
                    self.base,
                    seq=seq,
                    kind=kind,
                    person_id=pid,
                    task_id=data.pop("task_id", task),
                    status=data.pop("status", "preview"),
                    source=source,
                    event_id=event_id,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    done=len(self.done),
                    total=self.total,
                    data=data,
                )
            )
            self.closed = kind in ("paused", "failed", "round_committed")

    def batch(self, cursor, run):
        with self.lock:
            reset = run != self.run or cursor > len(self.rows) or cursor < 0
            if reset:
                cursor = 0
            out = self.rows[cursor : cursor + 256]
            return dict(
                run=self.run,
                reset=reset,
                events=out,
                closed=self.closed and cursor + len(out) >= len(self.rows),
            )

    def stream(self, cursor, run):
        async def body():
            nonlocal cursor, run
            last = 0
            while True:
                batch = self.batch(cursor, run)
                if (
                    batch["reset"]
                    or batch["events"]
                    or batch["closed"]
                    or time.monotonic() - last > 5
                ):
                    yield (
                        "data: "
                        + json.dumps(batch, ensure_ascii=False, separators=(",", ":"))
                        + "\n\n"
                    )
                    cursor = (
                        batch["events"][-1]["seq"]
                        if batch["events"]
                        else 0
                        if batch["reset"]
                        else cursor
                    )
                    run = self.run
                    last = time.monotonic()
                if batch["closed"]:
                    return
                await asyncio.sleep(0.035)

        return StreamingResponse(
            body(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
