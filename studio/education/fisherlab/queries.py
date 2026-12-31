"""Read-only FisherLab projections: checkpoint+delta frame rebuild, graph, person timeline, telemetry."""

from __future__ import annotations

import gzip
import json
import sqlite3
from pathlib import Path
from typing import Any

from .commands import FisherLabError, verify_world_owner
from .schema import connect_fl, ensure_fl_schema


def compress_json(obj: Any) -> bytes:
    return gzip.compress(
        json.dumps(
            obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8"),
        compresslevel=4,
    )


def decompress_json(blob: bytes) -> Any:
    return json.loads(gzip.decompress(blob).decode("utf-8"))


def lineage(conn, exp, branch, cut):
    seen = set()
    while branch:
        if branch in seen:
            raise FisherLabError("PLAN_MISMATCH", "分支循环")
        seen.add(branch)
        yield branch, cut
        row = conn.execute(
            "select parent_branch_id,fork_round from fl_worlds where experiment_id=? and branch_id=?",
            (exp, branch),
        ).fetchone()
        if not row:
            break
        branch, at = row
        cut = min(cut, at or 0)


def reconstruct_frame(
    conn: sqlite3.Connection,
    experiment_id: str,
    branch_id: str,
    target_round: int,
) -> dict[str, Any]:
    """Reconstruct frozen frame at `target_round` from nearest checkpoint + <=4 deltas (with lineage)."""
    # Resolve static population, network, and world metadata
    w_row = conn.execute(
        "SELECT * FROM fl_worlds WHERE experiment_id = ? AND branch_id = ?",
        (experiment_id, branch_id),
    ).fetchone()
    if w_row is None:
        raise FisherLabError("ACCESS_DENIED", "世界分支不存在。")

    # Find nearest checkpoint <= target_round in target branch or parent branch up to fork_round
    ck = conn.execute(
        "SELECT round, frame_gz, digest FROM fl_checkpoints WHERE experiment_id = ? AND branch_id = ? AND round <= ? ORDER BY round DESC LIMIT 1",
        (experiment_id, branch_id, int(target_round)),
    ).fetchone()
    search_branch = branch_id
    if ck is None and w_row["parent_branch_id"]:
        return reconstruct_frame(
            conn, experiment_id, w_row["parent_branch_id"], target_round
        )
    if ck is None:
        raise FisherLabError(
            "INVALID_INPUT", f"找不到第 {target_round} 轮可用的检查点。"
        )

    ck_round = int(ck["round"])
    frame = decompress_json(ck["frame_gz"])

    # Attach static profiles & network stored once per experiment
    prof_rows = conn.execute(
        "SELECT profile_json FROM fl_profiles WHERE experiment_id = ? ORDER BY person_id ASC",
        (experiment_id,),
    ).fetchall()
    net_row = conn.execute(
        "SELECT network_json FROM fl_ties WHERE experiment_id = ?", (experiment_id,)
    ).fetchone()
    frame["profiles"] = [json.loads(r["profile_json"]) for r in prof_rows]
    if branch_id != "main":
        from wfl_engine.fisherlab.society import fit_policy

        for prof in frame["profiles"]:
            if "prior_need" in prof:
                fit_policy(prof, frame["policy"])
    frame["network"] = (
        json.loads(net_row["network_json"])
        if net_row
        else {"out_adj": {}, "in_adj": {}, "layout": {}, "brokers": []}
    )

    # Replay deltas from ck_round+1 .. target_round
    if target_round > ck_round:
        for r in range(ck_round + 1, int(target_round) + 1):
            d_row = conn.execute(
                "SELECT base_digest, next_digest, delta_gz, metrics_json FROM fl_round_deltas WHERE experiment_id = ? AND branch_id = ? AND round = ?",
                (experiment_id, branch_id, r),
            ).fetchone()
            if (
                d_row is None
                and w_row["parent_branch_id"]
                and r <= int(w_row["fork_round"] or -1)
            ):
                d_row = conn.execute(
                    "SELECT base_digest, next_digest, delta_gz, metrics_json FROM fl_round_deltas WHERE experiment_id = ? AND branch_id = ? AND round = ?",
                    (experiment_id, str(w_row["parent_branch_id"]), r),
                ).fetchone()
            if d_row is None:
                raise FisherLabError(
                    "INVALID_INPUT", f"缺少第 {r} 轮增量记录，无法重建快照。"
                )
            delta = decompress_json(d_row["delta_gz"])
            if frame.get("digest") and d_row["base_digest"] != frame["digest"]:
                raise FisherLabError(
                    "PLAN_MISMATCH",
                    f"第 {r} 轮增量基线摘要不匹配，数据完整性校验失败。",
                )
            if "social" in delta:
                frame["social"] = delta["social"]
            states = frame["states"]
            for pid, changes in (delta.get("state_diffs") or {}).items():
                if pid in states:
                    states[pid] = {**states[pid], **changes}
            frame["round"] = r
            frame["queue"] = list(delta.get("queue") or [])
            frame["pending_messages"] = list(delta.get("pending_messages") or [])
            for key in ("recent_public_reports", "receipt_log_tail"):
                frame[key] = delta.get(key, [])
            frame["metrics"] = json.loads(d_row["metrics_json"])
            frame["digest"] = str(d_row["next_digest"])
    return frame


def get_world_summary(
    db_path: str | Path, experiment_id: str, owner_token: str, branch_id: str = "main"
) -> dict[str, Any]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        d = dict(row)
        d.pop("owner_token_hash", None)
        d["locked_config"] = json.loads(d.pop("locked_config_json"))
        d["formal_manifest"] = (
            json.loads(d.pop("formal_manifest_json"))
            if d.get("formal_manifest_json")
            else None
        )
        series = [
            json.loads(
                conn.execute(
                    "SELECT metrics_json FROM fl_checkpoints WHERE experiment_id=? and branch_id='main' and round=0",
                    (experiment_id,),
                ).fetchone()[0]
            )
        ]
        for br, cap in reversed(
            list(lineage(conn, experiment_id, branch_id, row["head_round"]))
        ):
            series.extend(
                json.loads(m[0])
                for m in conn.execute(
                    "select metrics_json from fl_round_deltas where experiment_id=? and branch_id=? and round<=? order by round",
                    (experiment_id, br, cap),
                )
            )
        d["metrics_series"] = series
        d["latest_metrics"] = series[-1] if series else None
        # Branches list
        brs = conn.execute(
            "SELECT branch_id, parent_branch_id, fork_round, head_round, status, revision FROM fl_worlds WHERE experiment_id = ? AND owner_token_hash = ? ORDER BY created_at ASC",
            (experiment_id, row["owner_token_hash"]),
        ).fetchall()
        d["branches"] = [dict(b) for b in brs]
        return d
    finally:
        conn.close()


def get_scoped_receipts(
    conn: sqlite3.Connection,
    experiment_id: str,
    branch_id: str,
    *,
    person_id: str | None = None,
    cutoff_round: int,
) -> list[dict[str, Any]]:
    """Fetch receipts strictly filtered by branch lineage, person_id (optional), and <= cutoff_round."""
    w_row = conn.execute(
        "SELECT parent_branch_id, fork_round FROM fl_worlds WHERE experiment_id = ? AND branch_id = ?",
        (experiment_id, branch_id),
    ).fetchone()
    clauses = list(lineage(conn, experiment_id, branch_id, cutoff_round))[::-1]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for br, max_r in clauses:
        if person_id:
            rows = conn.execute(
                "SELECT * FROM fl_receipts WHERE experiment_id = ? AND branch_id = ? AND recipient_id = ? AND round <= ? ORDER BY round ASC, receipt_id ASC",
                (experiment_id, br, person_id, max_r),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM fl_receipts WHERE experiment_id = ? AND branch_id = ? AND round <= ? ORDER BY round ASC, receipt_id ASC",
                (experiment_id, br, max_r),
            ).fetchall()
        for r in rows:
            rid = str(r["receipt_id"])
            if rid in seen:
                continue
            seen.add(rid)
            out.append(dict(r))
    return out


def get_person_projection(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    person_id: str,
    view_round: int,
) -> dict[str, Any]:
    """Read-only resident profile, round-scoped state, last 3 receipts, latest choice & full timeline."""
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        w_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        cutoff = max(0, min(int(view_round), int(w_row["head_round"])))
        frame = reconstruct_frame(conn, experiment_id, branch_id, cutoff)
        p_row = conn.execute(
            "SELECT profile_json FROM fl_profiles WHERE experiment_id = ? AND person_id = ?",
            (experiment_id, person_id),
        ).fetchone()
        if p_row is None:
            raise FisherLabError("INVALID_INPUT", f"未找到居民 {person_id}。")
        profile = json.loads(p_row["profile_json"])
        state = dict(frame["states"].get(person_id) or {})
        receipts = get_scoped_receipts(
            conn, experiment_id, branch_id, person_id=person_id, cutoff_round=cutoff
        )

        # Decisions up to cutoff (respecting branch fork boundary)
        choices: list[dict[str, Any]] = []
        clauses = [(branch_id, cutoff)]
        if w_row["parent_branch_id"] and w_row["fork_round"] is not None:
            clauses.insert(
                0,
                (str(w_row["parent_branch_id"]), min(cutoff, int(w_row["fork_round"]))),
            )
        for br, max_r in clauses:
            c_rows = conn.execute(
                "SELECT round, source, comm, service_action, choice_json FROM fl_choices WHERE experiment_id = ? AND branch_id = ? AND person_id = ? AND round <= ? ORDER BY round ASC",
                (experiment_id, br, person_id, max_r),
            ).fetchall()
            for cr in c_rows:
                cj = json.loads(cr["choice_json"])
                choices.append(cj)

        return {
            "person_id": person_id,
            "alias": profile["alias"],
            "community_id": profile["community_id"],
            "role_summary": profile["role_summary"],
            "has_docs": bool(profile.get("has_docs", True)),
            "has_assistance": bool(profile.get("has_assistance", False)),
            "cutoff_round": cutoff,
            "snapshot_digest": frame["digest"],
            "state": state,
            "receipts": receipts,
            "recent_events": receipts[-3:],
            "choices": choices,
            "latest_choice": choices[-1] if choices else None,
        }
    finally:
        conn.close()


def get_model_telemetry(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    view_round: int | None = None,
) -> dict[str, Any]:
    """Return transparent model vs rule telemetry separating simulation, interview, survey, and probes."""
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        w_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        bud = conn.execute(
            "SELECT * FROM fl_budget_entries WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()
        job_rows = conn.execute(
            "SELECT task_kind, status, origin, reason_code, person_id, round, input_tokens, output_tokens, actual_micro_cny, usage_estimated, actual_model FROM fl_jobs WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchall()
        by_kind: dict[str, dict[str, int]] = {}
        unique_model_people: set[str] = set()
        for jr in job_rows:
            k = str(jr["task_kind"])
            d = by_kind.setdefault(
                k,
                {
                    "total": 0,
                    "ok": 0,
                    "rejected": 0,
                    "unknown": 0,
                    "sending": 0,
                    "cancelled": 0,
                },
            )
            d["total"] += 1
            st = str(jr["status"])
            if st in ("VALIDATED", "APPLIED"):
                d["ok"] += 1
                if k == "decision" and jr["person_id"]:
                    unique_model_people.add(str(jr["person_id"]))
            elif st == "REJECTED":
                d["rejected"] += 1
            elif st == "UNKNOWN":
                d["unknown"] += 1
            elif st == "SENDING":
                d["sending"] += 1
            elif st == "CANCELLED":
                d["cancelled"] += 1

        target_r = (
            int(w_row["head_round"])
            if view_round is None
            else min(int(view_round), int(w_row["head_round"]))
        )
        r_row = conn.execute(
            "SELECT metrics_json FROM fl_round_deltas WHERE experiment_id = ? AND branch_id = ? AND round = ?",
            (experiment_id, branch_id, target_r),
        ).fetchone()
        cur_m = (
            json.loads(r_row["metrics_json"])
            if r_row
            else {
                "model_n": 0,
                "silent_model_n": 0,
                "rule_n": 0,
                "fallback_n": 0,
                "total_n": 0,
            }
        )
        return {
            "head_round": int(w_row["head_round"]),
            "view_round": target_r,
            "current_round_model_n": int(cur_m.get("model_n", 0)),
            "current_round_silent_model_n": int(cur_m.get("silent_model_n", 0)),
            "current_round_rule_n": int(cur_m.get("rule_n", 0)),
            "current_round_fallback_n": int(cur_m.get("fallback_n", 0)),
            "current_round_total_n": int(cur_m.get("total_n", 0)),
            "unique_model_covered_people": len(unique_model_people),
            "jobs_by_kind": by_kind,
            "budget": dict(bud) if bud else None,
        }
    finally:
        conn.close()


def list_fl_experiments(db_path: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        rows = conn.execute(
            "SELECT experiment_id, title, mode, status, head_round, max_rounds, engine_build_id, updated_at "
            "FROM fl_worlds WHERE branch_id = 'main' ORDER BY updated_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_fl_experiment_meta_local(
    db_path: str | Path, experiment_id: str
) -> dict[str, Any] | None:
    """Read-only summary without leaking owner_token_hash or private interview content."""
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        row = conn.execute(
            "SELECT experiment_id, branch_id, title, mode, status, head_round, max_rounds, engine_build_id, updated_at "
            "FROM fl_worlds WHERE experiment_id = ? AND branch_id = 'main'",
            (experiment_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def with_delivered_sources(frame, receipts, allowed):
    """Resolve only institutional document receipts, before per-person ranking."""
    if not allowed:
        return receipts
    docs = {
        "资料索引 " + x["doc_id"]: x
        for x in frame.get("frozen_sources", [])
        if x.get("as_of", "") <= frame["policy"]["as_of"]
    }
    out = []
    for x in receipts:
        d = docs.get(x["text"]) if x["source_id"] == "institution" else None
        out.append(
            {**x, "text": x["text"] + " · " + d["title"] + " " + d["text"][:200]}
            if d
            else x
        )
    return out
