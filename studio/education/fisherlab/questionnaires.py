"""Virtual survey lifecycle: draft -> lock -> dispatch/resume -> estimate -> bias reveal -> safe export."""

from __future__ import annotations

import csv
import io
import json
import secrets
from pathlib import Path
from typing import Any

from wfl_engine.fisherlab.society import resident_context
from ..deepseek_provider import (
    DeepSeekProvider,
    estimate_cost_micro_cny,
    estimate_tokens,
)
from .budget import finalize_job_budget, reserve_job_budget
from .commands import FisherLabError, now_iso, payload_digest, verify_world_owner
from .queries import get_scoped_receipts, reconstruct_frame
from .schema import connect_fl, ensure_fl_schema

CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def _csv_safe(val: Any) -> str:
    s = "" if val is None else str(val)
    return ("'" + s) if (s and s[0] in CSV_FORMULA_PREFIXES) else s


def create_or_update_survey_draft(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    survey_id: str | None = None,
    round_num: int,
    design: dict[str, Any],
    questionnaire: dict[str, Any],
    prediction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        w_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        target_r = max(0, min(int(round_num), int(w_row["head_round"])))
        frame = reconstruct_frame(conn, experiment_id, branch_id, target_r)
        sid = survey_id or f"sv-{secrets.token_hex(5)}"
        now = now_iso()
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT status, version FROM fl_surveys WHERE experiment_id = ? AND branch_id = ? AND survey_id = ?",
            (experiment_id, branch_id, sid),
        ).fetchone()
        if existing and existing["status"] != "draft":
            conn.execute("ROLLBACK")
            raise FisherLabError(
                "INVALID_INPUT", "已锁定的问卷版本不可原地修改，请复制为新版本。"
            )
        ver = (
            int(existing["version"])
            if existing
            else max(1, int(questionnaire.get("version", 1)))
        )
        conn.execute(
            """
            INSERT INTO fl_surveys (
                experiment_id, branch_id, survey_id, version, status, round, snapshot_digest,
                design_json, questionnaire_json, prediction_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(experiment_id, branch_id, survey_id) DO UPDATE SET
                round=excluded.round, snapshot_digest=excluded.snapshot_digest,
                design_json=excluded.design_json, questionnaire_json=excluded.questionnaire_json,
                prediction_json=excluded.prediction_json, updated_at=excluded.updated_at
            """,
            (
                experiment_id,
                branch_id,
                sid,
                ver,
                target_r,
                frame["digest"],
                json.dumps(design, ensure_ascii=False),
                json.dumps(questionnaire, ensure_ascii=False),
                json.dumps(prediction, ensure_ascii=False)
                if prediction is not None
                else None,
                now,
                now,
            ),
        )
        conn.execute("COMMIT")
        return {
            "survey_id": sid,
            "version": ver,
            "round": target_r,
            "snapshot_digest": frame["digest"],
            "status": "draft",
        }
    finally:
        conn.close()


def lock_and_sample_survey(
    db_path: str | Path,
    engine_dispatch,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    survey_id: str,
    expected=None,
) -> dict[str, Any]:
    """Freeze questionnaire, snapshot, and invited manifest; populate `fl_survey_invites`."""
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        verify_world_owner(conn, experiment_id, branch_id, owner_token)
        row = conn.execute(
            "SELECT * FROM fl_surveys WHERE experiment_id = ? AND branch_id = ? AND survey_id = ?",
            (experiment_id, branch_id, survey_id),
        ).fetchone()
        if row is None:
            raise FisherLabError("INVALID_INPUT", "未找到该问卷。")
        if row["status"] != "draft":
            return {
                "survey_id": survey_id,
                "status": row["status"],
                "manifest": json.loads(row["manifest_json"] or "{}"),
            }
        design = json.loads(row["design_json"])
        frame = reconstruct_frame(conn, experiment_id, branch_id, int(row["round"]))
        rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": f"sv-samp-{secrets.token_hex(4)}",
                "op": "fl_sample",
                "payload": {
                    "frozen_frame": frame,
                    "survey_design": design,
                    "seed": int(design.get("seed", 42)),
                },
            }
        )
        if not rep.get("ok"):
            raise FisherLabError(
                "INVALID_INPUT", f"抽样失败：{rep.get('error', {}).get('message', '')}"
            )
        manifest = rep["data"]
        if expected:
            from .commands import payload_digest

            if expected != payload_digest(
                [
                    experiment_id,
                    branch_id,
                    row["round"],
                    frame["digest"],
                    manifest["invited"],
                ]
            ):
                raise FisherLabError("INVALID_INPUT", "冻结名单不一致，已停止。")
        now = now_iso()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE fl_surveys SET status='locked', manifest_json=?, snapshot_digest=?, updated_at=? WHERE experiment_id=? AND branch_id=? AND survey_id=?",
            (
                json.dumps(manifest, ensure_ascii=False),
                frame["digest"],
                now,
                experiment_id,
                branch_id,
                survey_id,
            ),
        )
        for seq, pid in enumerate(manifest.get("invited") or []):
            conn.execute(
                "INSERT OR IGNORE INTO fl_survey_invites (survey_id, person_id, seq_no, status, inclusion_prob, source, updated_at) VALUES (?, ?, ?, 'unsent', ?, NULL, ?)",
                (
                    survey_id,
                    pid,
                    seq,
                    manifest["inclusion_probabilities"].get(pid),
                    now,
                ),
            )
        conn.execute("COMMIT")
        return {
            "survey_id": survey_id,
            "status": "locked",
            "manifest": manifest,
            "warnings": rep.get("warnings") or [],
        }
    finally:
        conn.close()


def dispatch_survey_responses(
    db_path: str | Path,
    engine_dispatch,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    survey_id: str,
    response_mode: str = "full",
    model_limit: int = 0,
    provider: DeepSeekProvider | None = None,
    max_batch: int | None = None,
    allow_sources=False,
) -> dict[str, Any]:
    """Send/resume survey invites idempotently (double-click safe, supports pause/resume & anonymous estimates)."""
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        verify_world_owner(conn, experiment_id, branch_id, owner_token)
        row = conn.execute(
            "SELECT * FROM fl_surveys WHERE experiment_id = ? AND branch_id = ? AND survey_id = ?",
            (experiment_id, branch_id, survey_id),
        ).fetchone()
        if row is None:
            raise FisherLabError("INVALID_INPUT", "未找到该问卷。")
        if row["status"] == "draft":
            raise FisherLabError("INVALID_INPUT", "问卷尚未锁定抽样，请先锁定样本。")
        design = json.loads(row["design_json"])
        questionnaire = json.loads(row["questionnaire_json"])
        manifest = json.loads(row["manifest_json"] or "{}")
        round_num = int(row["round"])
        frame = reconstruct_frame(conn, experiment_id, branch_id, round_num)
        profiles_by_id = {str(p["id"]): p for p in frame["profiles"]}
        pending_rows = conn.execute(
            "SELECT person_id, seq_no FROM fl_survey_invites WHERE survey_id = ? AND status IN ('unsent','technical_error') ORDER BY seq_no ASC",
            (survey_id,),
        ).fetchall()
        if max_batch is not None and max_batch > 0:
            pending_rows = pending_rows[:max_batch]
    finally:
        conn.close()

    model_used = 0
    for inv in pending_rows:
        pid = str(inv["person_id"])
        prof = profiles_by_id[pid]
        st = dict(frame["states"][pid])
        st["current_round"] = round_num

        validated_prop = None
        if model_limit > 0 and int(inv["seq_no"]) < model_limit:
            if not provider or not provider.configured:
                raise FisherLabError("INVALID_INPUT", "需要模型凭证。")
            c2 = connect_fl(db_path)
            try:
                scoped_rc = get_scoped_receipts(
                    c2, experiment_id, branch_id, person_id=pid, cutoff_round=round_num
                )
            finally:
                c2.close()
            from .queries import with_delivered_sources

            scoped_rc = with_delivered_sources(frame, scoped_rc, allow_sources)
            mem_rep = engine_dispatch(
                {
                    "protocol": "WFL/1.0",
                    "request_id": f"sv-m-{secrets.token_hex(3)}",
                    "op": "fl_memory",
                    "payload": {
                        "person_state": {"id": pid, **st},
                        "scoped_receipts": scoped_rc,
                        "query": questionnaire.get("title", ""),
                        "cutoff_round": round_num,
                        "limit": 6,
                    },
                }
            )
            mem_items = (mem_rep.get("data") or {}).get("items") or []
            task_id = f"sv-{survey_id}-{pid}"
            from .announcement import brief
            from ..deepseek_provider import input_bound, build_fl_survey_messages
            from .scheduler import metered

            kwargs = dict(
                role_brief=brief(resident_context(prof, st)["role_brief"], st),
                service_state=st["service_state"],
                memory_items=mem_items,
                items=questionnaire["items"],
            )
            msgs = build_fl_survey_messages(**kwargs)
            try:
                validated_prop = metered(
                    db_path,
                    experiment_id,
                    branch_id,
                    round_num,
                    "survey",
                    pid,
                    task_id,
                    provider,
                    (input_bound(msgs), payload_digest(msgs), msgs),
                    lambda: getattr(
                        provider, "answer_survey", provider.generate_fl_survey
                    )(**kwargs),
                )
            except FisherLabError as exc:
                if exc.code not in ("PROVIDER_UNKNOWN", "REJECTED"):
                    raise
                c_err = connect_fl(db_path)
                try:
                    c_err.execute(
                        "UPDATE fl_survey_invites SET status='technical_error',source='provider_error',updated_at=? WHERE survey_id=? AND person_id=? AND status='unsent'",
                        (now_iso(), survey_id, pid),
                    )
                finally:
                    c_err.close()
                raise

        ans_rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": f"sv-a-{secrets.token_hex(4)}",
                "op": "fl_answer",
                "payload": {
                    "frozen_respondent": {"profile": prof, "state": st},
                    "questionnaire": questionnaire,
                    "response_mode": response_mode,
                    "seed": int(design.get("seed", 42)),
                    "round": round_num,
                    "validated_proposals": validated_prop,
                    "visible_receipt_ids": [m["receipt_id"] for m in mem_items]
                    if validated_prop
                    else [],
                },
            }
        )
        if not ans_rep.get("ok"):
            raise FisherLabError("INVALID_INPUT", "问卷答案未通过二次校验。")
        ans = ans_rep["data"]
        if validated_prop:
            ans["source"] = getattr(provider, "vendor", "deepseek")
        if validated_prop and __import__("os").getenv("FISHERLAB_PROFILE") == "qa":
            ans["source"] = "mock"
        c_w = connect_fl(db_path)
        try:
            c_w.execute("BEGIN IMMEDIATE")
            c_w.execute(
                "UPDATE fl_survey_invites SET status=?, source=?, updated_at=? WHERE survey_id=? AND person_id=?",
                (ans["disposition"], ans["source"], now_iso(), survey_id, pid),
            )
            for it in questionnaire["items"]:
                iid = str(it["item_id"])
                val = ans["answers"].get(iid)
                c_w.execute(
                    """
                    INSERT OR REPLACE INTO fl_survey_answers (
                        survey_id, person_id, item_id, value_json, missing_reason, skip_reason, evidence_ids_json, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        survey_id,
                        pid,
                        iid,
                        json.dumps(val, ensure_ascii=False)
                        if val is not None
                        else None,
                        (ans.get("missing_reasons") or {}).get(iid),
                        (ans.get("skip_reasons") or {}).get(iid),
                        json.dumps(ans.get("evidence_ids") or [], ensure_ascii=False),
                        ans["source"],
                    ),
                )
            if validated_prop:
                c_w.execute(
                    "UPDATE fl_jobs SET status='APPLIED' WHERE experiment_id=? AND task_id=? AND status='VALIDATED'",
                    (experiment_id, task_id),
                )
            c_w.execute("COMMIT")
        finally:
            c_w.close()

    return compute_survey_estimate(
        db_path,
        engine_dispatch,
        experiment_id,
        owner_token,
        branch_id=branch_id,
        survey_id=survey_id,
    )


def compute_survey_estimate(
    db_path: str | Path,
    engine_dispatch,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    survey_id: str,
    privacy_mode: str = "public",
    reveal_truth: bool = False,
) -> dict[str, Any]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        verify_world_owner(conn, experiment_id, branch_id, owner_token)
        row = conn.execute(
            "SELECT * FROM fl_surveys WHERE experiment_id = ? AND branch_id = ? AND survey_id = ?",
            (experiment_id, branch_id, survey_id),
        ).fetchone()
        if row is None:
            raise FisherLabError("INVALID_INPUT", "未找到该问卷。")
        manifest = json.loads(row["manifest_json"] or "{}")
        design = json.loads(row["design_json"])
        questionnaire = json.loads(row["questionnaire_json"])
        inv_rows = conn.execute(
            "SELECT * FROM fl_survey_invites WHERE survey_id = ? ORDER BY seq_no ASC",
            (survey_id,),
        ).fetchall()
        ans_rows = conn.execute(
            "SELECT * FROM fl_survey_answers WHERE survey_id = ?", (survey_id,)
        ).fetchall()

        ans_by_p: dict[str, dict[str, Any]] = {}
        for ar in ans_rows:
            pid = str(ar["person_id"])
            entry = ans_by_p.setdefault(
                pid, {"answers": {}, "missing_reasons": {}, "skip_reasons": {}}
            )
            if ar["value_json"] is not None:
                entry["answers"][ar["item_id"]] = json.loads(ar["value_json"])
            if ar["missing_reason"]:
                entry["missing_reasons"][ar["item_id"]] = ar["missing_reason"]
            if ar["skip_reason"]:
                entry["skip_reasons"][ar["item_id"]] = ar["skip_reason"]

        responses = [
            {
                "person_id": str(ir["person_id"]),
                "disposition": str(ir["status"]),
                "source": ir["source"],
                **ans_by_p.get(
                    str(ir["person_id"]),
                    {"answers": {}, "missing_reasons": {}, "skip_reasons": {}},
                ),
            }
            for ir in inv_rows
        ]
        unsent_n = sum(
            1 for ir in inv_rows if ir["status"] in ("unsent", "technical_error")
        )
        new_status = (
            "closed"
            if (len(inv_rows) > 0 and unsent_n == 0)
            else ("paused" if unsent_n < len(inv_rows) else row["status"])
        )

        frame = reconstruct_frame(conn, experiment_id, branch_id, int(row["round"]))
        strata_field = str(manifest.get("strata_field", "community_id"))
        strata_of = {
            str(p["id"]): str(p.get(strata_field, "c0")) for p in frame["profiles"]
        }

        # Optional researcher benchmark reveal on strictly same construct & snapshot (Q3 likert5 or Q2 completed)
        bench = None
        if reveal_truth:
            has_q3 = any(
                it["item_id"] == "Q3" and it.get("binding") == "attitude_support"
                for it in questionnaire["items"]
            )
            if has_q3:

                def _likert(att: int) -> int:
                    return 5 if att >= 8000 else (att // 2000) + 1

                from wfl_engine.fisherlab.sampling import _filter_frame_ids

                all_p = [
                    p["id"]
                    for p in _filter_frame_ids(
                        frame["profiles"],
                        frame["states"],
                        scope=design.get("target_scope", "all"),
                        community_id=design.get("community_id"),
                    )
                ]
                invited_set = list(manifest.get("invited") or [])
                resp_ids = [
                    r["person_id"]
                    for r in responses
                    if r["disposition"] in ("responded", "partial")
                    and r["answers"].get("Q3") is not None
                ]
                if (
                    all_p
                    and invited_set
                    and len(resp_ids) >= (5 if privacy_mode == "public" else 1)
                ):
                    T = sum(
                        _likert(int(frame["states"][pid]["attitude_bp"]))
                        for pid in all_p
                    ) / len(all_p)
                    S = sum(
                        _likert(int(frame["states"][pid]["attitude_bp"]))
                        for pid in invited_set
                    ) / len(invited_set)
                    R = sum(
                        _likert(int(frame["states"][pid]["attitude_bp"]))
                        for pid in resp_ids
                    ) / len(resp_ids)
                    Y = sum(
                        float(ans_by_p[pid]["answers"]["Q3"]) for pid in resp_ids
                    ) / len(resp_ids)
                    bench = {
                        "construct": "Q3 支持程度（1-5 等距分档）",
                        "T": T,
                        "S": S,
                        "R": R,
                        "Y": Y,
                    }

        est_rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": f"sv-est-{secrets.token_hex(4)}",
                "op": "fl_estimate",
                "payload": {
                    "sample_manifest": manifest,
                    "responses": responses,
                    "estimand": {},
                    "open_items": [
                        it["item_id"]
                        for it in questionnaire["items"]
                        if it["type"] == "open_text"
                    ],
                    "privacy_mode": privacy_mode,
                    "strata_of": strata_of,
                    "benchmark_truth": bench,
                },
            }
        )
        if not est_rep.get("ok"):
            raise FisherLabError(
                "INVALID_INPUT",
                f"统计估计失败：{est_rep.get('error', {}).get('message', '')}",
            )
        est_data = est_rep["data"]

        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE fl_surveys SET status=?, estimate_json=?, revealed=?, reveal_json=?, updated_at=? WHERE experiment_id=? AND branch_id=? AND survey_id=?",
            (
                new_status,
                json.dumps(est_data, ensure_ascii=False),
                1 if reveal_truth else int(row["revealed"]),
                json.dumps(est_data.get("optional_benchmark"), ensure_ascii=False)
                if reveal_truth
                else row["reveal_json"],
                now_iso(),
                experiment_id,
                branch_id,
                survey_id,
            ),
        )
        conn.execute("COMMIT")
        return {
            "survey_id": survey_id,
            "status": new_status,
            "manifest": manifest,
            "estimate": est_data,
            "questionnaire": questionnaire,
            "round": int(row["round"]),
        }
    finally:
        conn.close()


def list_surveys(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
) -> list[dict[str, Any]]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        verify_world_owner(conn, experiment_id, branch_id, owner_token)
        rows = conn.execute(
            "SELECT survey_id, version, status, round, snapshot_digest, design_json, questionnaire_json, manifest_json, estimate_json, revealed, reveal_json, updated_at "
            "FROM fl_surveys WHERE experiment_id = ? AND branch_id = ? ORDER BY updated_at DESC",
            (experiment_id, branch_id),
        ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "survey_id": r["survey_id"],
                    "version": int(r["version"]),
                    "status": r["status"],
                    "round": int(r["round"]),
                    "snapshot_digest": r["snapshot_digest"],
                    "design": json.loads(r["design_json"]),
                    "questionnaire": json.loads(r["questionnaire_json"]),
                    "manifest": json.loads(r["manifest_json"])
                    if r["manifest_json"]
                    else None,
                    "estimate": json.loads(r["estimate_json"])
                    if r["estimate_json"]
                    else None,
                    "revealed": bool(r["revealed"]),
                    "reveal": json.loads(r["reveal_json"])
                    if r["reveal_json"]
                    else None,
                    "updated_at": r["updated_at"],
                }
            )
        return out
    finally:
        conn.close()


def export_survey_csv(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    survey_id: str,
    anonymous: bool = True,
) -> str:
    """Export safe CSV with formula-injection protection & zero traceable IDs when anonymous=True."""
    conn = connect_fl(db_path)
    try:
        verify_world_owner(conn, experiment_id, branch_id, owner_token)
        row = conn.execute(
            "SELECT questionnaire_json, round, snapshot_digest, version FROM fl_surveys WHERE experiment_id = ? AND branch_id = ? AND survey_id = ?",
            (experiment_id, branch_id, survey_id),
        ).fetchone()
        if row is None:
            raise FisherLabError("INVALID_INPUT", "未找到该问卷。")
        q = json.loads(row["questionnaire_json"])
        item_ids = [str(it["item_id"]) for it in q["items"]]
        inv_rows = conn.execute(
            "SELECT person_id, seq_no, status, inclusion_prob, source FROM fl_survey_invites WHERE survey_id = ? ORDER BY seq_no ASC",
            (survey_id,),
        ).fetchall()
        ans_rows = conn.execute(
            "SELECT person_id, item_id, value_json, missing_reason FROM fl_survey_answers WHERE survey_id = ?",
            (survey_id,),
        ).fetchall()
        if anonymous or q.get("anonymous") is not False:
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["item_id", "valid_n", "unweighted_mean"])
            for iid in item_ids:
                vals = [
                    json.loads(a["value_json"])
                    for a in ans_rows
                    if a["item_id"] == iid and a["value_json"] is not None
                ]
                if len(vals) < 5:
                    writer.writerow([_csv_safe(iid), "suppressed", ""])
                    continue
                numeric = all(type(x) in (int, float) for x in vals)
                writer.writerow(
                    [
                        _csv_safe(iid),
                        len(vals),
                        round(sum(vals) / len(vals), 6) if numeric else "",
                    ]
                )
            return buf.getvalue()
        ans_map: dict[str, dict[str, str]] = {}
        for ar in ans_rows:
            pid = str(ar["person_id"])
            val = (
                json.loads(ar["value_json"])
                if ar["value_json"] is not None
                else (ar["missing_reason"] or "")
            )
            if isinstance(val, list):
                val = "|".join(str(x) for x in val)
            ans_map.setdefault(pid, {})[ar["item_id"]] = _csv_safe(val)

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["# FisherLab V3 合成社会调查导出 — 不能推断真实居民或真实政策效果"]
        )
        writer.writerow(
            [
                "# survey_id",
                _csv_safe(survey_id),
                "version",
                row["version"],
                "round",
                row["round"],
                "snapshot_digest",
                row["snapshot_digest"],
            ]
        )
        headers = (
            ["person_id"]
            + ["disposition", "base_weight", "source"]
            + [_csv_safe(i) for i in item_ids]
        )
        writer.writerow(headers)
        for idx, ir in enumerate(inv_rows):
            pid = str(ir["person_id"])
            w = (
                round(1.0 / float(ir["inclusion_prob"]), 4)
                if ir["inclusion_prob"]
                else ""
            )
            id_col = _csv_safe(pid)
            r_vals = [id_col, _csv_safe(ir["status"]), w, _csv_safe(ir["source"] or "")]
            for iid in item_ids:
                r_vals.append(ans_map.get(pid, {}).get(iid, ""))
            writer.writerow(r_vals)
        return buf.getvalue()
    finally:
        conn.close()
