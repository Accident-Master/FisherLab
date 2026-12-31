"""Unified command envelope, idempotency checks, revision locking, and user-safe errors."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .schema import connect_fl, ensure_fl_schema

FL_ERROR_CODES = frozenset(
    {
        "INVALID_INPUT",
        "ACCESS_DENIED",
        "IDEMPOTENCY_CONFLICT",
        "STALE_REVISION",
        "PLAN_MISMATCH",
        "CAPABILITY_MISSING",
        "FORMAL_UNAVAILABLE",
        "INVALID_PROOF",
        "BUDGET_LIMIT",
        "PROVIDER_UNKNOWN",
        "INVALID_EVIDENCE",
        "REJECTED",
        "CONFLICT",
        "EMERGENCY_STOP",
        "PAUSED",
    }
)


class FisherLabError(RuntimeError):
    def __init__(
        self,
        code: str,
        message_zh: str,
        *,
        retryable: bool = False,
        next_step_zh: str = "",
    ) -> None:
        super().__init__(message_zh)
        self.code = code if code in FL_ERROR_CODES else "INVALID_INPUT"
        self.message_zh = message_zh
        self.retryable = bool(retryable)
        self.next_step_zh = next_step_zh or "请检查输入后重试。"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message_zh": self.message_zh,
            "retryable": self.retryable,
            "next_step_zh": self.next_step_zh,
        }


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def canon_json(obj: Any) -> str:
    def _chk(v: Any) -> None:
        if isinstance(v, float) and not math.isfinite(v):
            raise FisherLabError("INVALID_INPUT", "禁止使用 NaN 或无穷数值。")
        if isinstance(v, dict):
            for kk, vv in v.items():
                if not isinstance(kk, str):
                    raise FisherLabError("INVALID_INPUT", "JSON 键必须是字符串。")
                _chk(vv)
        elif isinstance(v, (list, tuple)):
            for item in v:
                _chk(item)

    _chk(obj)
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def payload_digest(obj: Any) -> str:
    return hashlib.sha256(canon_json(obj).encode("utf-8")).hexdigest()


def assert_qa_db_isolated(db_path: str | Path) -> None:
    """When FISHERLAB_PROFILE=qa, block access to production databases (`studio.db`, `v21_preview.db`)."""
    if os.environ.get("FISHERLAB_PROFILE", "").lower() != "qa":
        return
    resolved = Path(db_path).resolve()
    name = resolved.name.lower()
    import tempfile

    allowed = (
        Path(tempfile.gettempdir()).resolve(),
        Path(__file__).resolve().parents[2] / "runtime" / "qa-v31",
        Path(__file__).resolve().parents[2] / "runtime" / "qa-v332",
    )
    if name in ("studio.db", "v21_preview.db") or not any(
        resolved.is_relative_to(x) for x in allowed
    ):
        raise FisherLabError(
            "ACCESS_DENIED",
            f"QA 模式禁止访问生产数据库：{resolved.name}。",
            next_step_zh="请将 WFL_STUDIO_DB 指向临时 QA 数据库。",
        )


def verify_world_owner(
    conn: sqlite3.Connection,
    experiment_id: str,
    branch_id: str,
    owner_token: str,
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM fl_worlds WHERE experiment_id = ? AND branch_id = ?",
        (experiment_id, branch_id),
    ).fetchone()
    if row is None:
        raise FisherLabError(
            "ACCESS_DENIED",
            "实验或分支不存在，或无权访问。",
            next_step_zh="请返回政策页新建或恢复实验。",
        )
    if not owner_token or hash_token(owner_token) != row["owner_token_hash"]:
        raise FisherLabError(
            "ACCESS_DENIED",
            "会话凭证无效，无法访问该实验。",
            next_step_zh="请使用原会话或本机恢复入口。",
        )
    return row


def execute_command(
    db_path: str | Path,
    owner_token: str,
    envelope: dict[str, Any],
    handler: Callable[
        [sqlite3.Connection, sqlite3.Row, dict[str, Any]], dict[str, Any]
    ],
    *,
    require_world: bool = True,
) -> dict[str, Any]:
    """Execute one write command atomically with idempotency & revision checks."""
    assert_qa_db_isolated(db_path)
    ensure_fl_schema(db_path)
    command_id = str(envelope.get("command_id", "")).strip()
    experiment_id = str(envelope.get("experiment_id", "")).strip()
    branch_id = str(envelope.get("branch_id", "main")).strip() or "main"
    expected_rev = envelope.get("expected_revision", 0)
    kind = str(envelope.get("kind", "")).strip()
    payload = envelope.get("payload")
    if not command_id or not kind or not isinstance(payload, dict):
        raise FisherLabError(
            "INVALID_INPUT", "命令信封缺少 command_id、kind 或 payload。"
        )
    if (
        isinstance(expected_rev, bool)
        or not isinstance(expected_rev, int)
        or expected_rev < 0
    ):
        raise FisherLabError("INVALID_INPUT", "expected_revision 必须是非负整数。")

    owner_scope = hash_token(owner_token) if owner_token else "anon"
    digest = payload_digest(
        {
            "experiment_id": experiment_id,
            "branch_id": branch_id,
            "expected_revision": expected_rev,
            "kind": kind,
            "payload": payload,
        }
    )

    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT payload_digest, result_json FROM fl_commands WHERE owner_scope = ? AND command_id = ?",
            (owner_scope, command_id),
        ).fetchone()
        if existing is not None:
            if existing["payload_digest"] != digest:
                conn.execute("ROLLBACK")
                raise FisherLabError(
                    "IDEMPOTENCY_CONFLICT",
                    "同一 command_id 对应了不同的命令内容，已拒绝执行。",
                    next_step_zh="请生成新的 command_id 后重试。",
                )
            conn.execute("COMMIT")
            cached = json.loads(existing["result_json"])
            if isinstance(cached, dict):
                cached["replayed"] = True
                if kind == "fl_create":
                    cached["owner_token"] = owner_token
            return cached

        world_row = None
        if require_world:
            world_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
            if int(world_row["revision"]) != expected_rev:
                conn.execute("ROLLBACK")
                raise FisherLabError(
                    "STALE_REVISION",
                    f"世界版本已更新（期望 {expected_rev}，当前 {world_row['revision']}），已阻止覆盖写入。",
                    retryable=True,
                    next_step_zh="请刷新当前视图后再执行操作。",
                )

        result = handler(conn, world_row, payload)
        conn.execute(
            """
            INSERT INTO fl_commands (
                owner_scope, command_id, experiment_id, branch_id, expected_revision,
                kind, payload_digest, result_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                owner_scope,
                command_id,
                experiment_id,
                branch_id,
                expected_rev,
                kind,
                digest,
                canon_json({k: v for k, v in result.items() if k != "owner_token"}),
                now_iso(),
            ),
        )
        conn.execute("COMMIT")
        return result
    except FisherLabError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except Exception as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise FisherLabError(
            "INVALID_INPUT",
            f"命令执行失败：{type(exc).__name__}",
            next_step_zh="请检查输入并重试，或查看本地诊断状态。",
        ) from exc
    finally:
        conn.close()
