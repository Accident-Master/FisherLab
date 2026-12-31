"""FisherLab V3 round worker, world creator, branch forker, crash recovery, and 4-world runner."""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import weakref
from functools import wraps
from pathlib import Path
from typing import Any, Callable

from ..deepseek_provider import (
    DeepSeekProvider,
    estimate_cost_micro_cny,
    estimate_tokens,
)
from .budget import (
    CircuitBreaker,
    DEFAULT_MAX_COST_MICRO_CNY,
    StartRateLimiter,
    finalize_job_budget,
    init_budget_row,
    reserve_job_budget,
)
from .commands import (
    FisherLabError,
    assert_qa_db_isolated,
    execute_command,
    hash_token,
    now_iso,
    payload_digest,
    verify_world_owner,
)
from contextlib import closing
from .formal_bridge import probe_formal_status, verified_dispatch
from . import social
from .queries import compress_json, reconstruct_frame
from .schema import connect_fl, ensure_fl_schema

STUDIO_ROOT = Path(__file__).resolve().parents[2]
LAB_ROOT = STUDIO_ROOT.parent


def load_fl_engine_dispatch(
    *, prefer_staged: bool = False
) -> tuple[Callable[[dict[str, Any]], dict[str, Any]], str, bool]:
    """Load `wfl_engine.api.dispatch` declaring `fisherlab.v1`.

    If `prefer_staged=True`, strictly requires a verified staged release with `fisherlab.v1`
    (refusing legacy v0.5.0 with `CAPABILITY_MISSING`).
    Otherwise prefers verified active manifest if it supports `fisherlab.v1`, else loads
    local workspace candidate `engine/wfl_engine` marked honestly as dev/candidate.
    """
    from adapters.engine_backend import EngineBackend, load_active_manifest

    manifest = load_active_manifest()
    if manifest and "fl_create" in (manifest.get("capabilities") or []):
        be = EngineBackend.from_active_manifest()
        if be is not None:
            return be.dispatch, be.build_id, True

    if prefer_staged:
        raise FisherLabError(
            "CAPABILITY_MISSING",
            "当前已激活的发布引擎不支持 fisherlab.v1（兼容回放模式）。",
            next_step_zh="请先发布并切换 FisherLab V3 候选引擎版本。",
        )

    import importlib

    eng_dir = str((LAB_ROOT / "engine").resolve())
    existing = sys.modules.get("wfl_engine")
    if existing is not None:
        ef = getattr(existing, "__file__", "") or ""
        if not str(Path(ef).resolve()).startswith(eng_dir):
            for k in [
                n
                for n in list(sys.modules)
                if n == "wfl_engine" or n.startswith("wfl_engine.")
            ]:
                sys.modules.pop(k, None)
    if eng_dir in sys.path:
        sys.path.remove(eng_dir)
    sys.path.insert(0, eng_dir)
    importlib.invalidate_caches()
    import wfl_engine.api as fl_api

    h = fl_api.dispatch(
        {"protocol": "WFL/1.0", "request_id": "fl-probe", "op": "health", "payload": {}}
    )
    fl_ext = ((h.get("data") or {}).get("extensions") or {}).get("fisherlab.v1") or {}
    if not fl_ext:
        raise FisherLabError("CAPABILITY_MISSING", "当前引擎缺少 fisherlab.v1 扩展。")
    return fl_api.dispatch, str(fl_ext.get("build_id", "fl-v3.0.0-dev")), False


def _persist_round_bundle(
    conn,
    *,
    experiment_id: str,
    branch_id: str,
    round_num: int,
    base_digest: str,
    next_digest: str,
    delta: dict[str, Any],
    next_frame: dict[str, Any],
    events: list[dict[str, Any]],
    receipts: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    metrics: dict[str, Any],
    task_usage: dict[str, Any],
) -> None:
    now = now_iso()
    conn.execute(
        """
        INSERT OR REPLACE INTO fl_round_deltas (
            experiment_id, branch_id, round, base_digest, next_digest, delta_gz, metrics_json, task_usage_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            experiment_id,
            branch_id,
            int(round_num),
            base_digest,
            next_digest,
            compress_json(delta),
            json.dumps(metrics, ensure_ascii=False),
            json.dumps(task_usage, ensure_ascii=False),
            now,
        ),
    )
    # Checkpoints every 5 rounds (plus round 0 stored on create)
    if round_num % 5 == 0:
        slim = {k: v for k, v in next_frame.items() if k not in ("profiles", "network")}
        conn.execute(
            "INSERT OR REPLACE INTO fl_checkpoints (experiment_id, branch_id, round, frame_gz, digest, metrics_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                experiment_id,
                branch_id,
                int(round_num),
                compress_json(slim),
                next_digest,
                json.dumps(metrics, ensure_ascii=False),
                now,
            ),
        )
    for ev in events:
        conn.execute(
            "INSERT OR IGNORE INTO fl_events (experiment_id, branch_id, event_id, round, source_id, source_label, kind, text, target_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                experiment_id,
                branch_id,
                ev["event_id"],
                int(ev["round"]),
                ev["source_id"],
                ev["source_label"],
                ev["kind"],
                ev["text"],
                ev.get("target_id"),
            ),
        )
    for rc in receipts:
        conn.execute(
            """
            INSERT OR IGNORE INTO fl_receipts (
                experiment_id, branch_id, receipt_id, round, event_id, source_id,
                source_label, recipient_id, channel, kind, text, upstream_receipt_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                experiment_id,
                branch_id,
                rc["receipt_id"],
                int(rc["round"]),
                rc["event_id"],
                rc["source_id"],
                rc["source_label"],
                rc["recipient_id"],
                rc["channel"],
                rc["kind"],
                rc["text"],
                rc.get("upstream_receipt_id"),
            ),
        )
    for dec in decisions:
        conn.execute(
            """
            INSERT OR REPLACE INTO fl_choices (
                experiment_id, branch_id, round, person_id, decision_kind,
                decision_id, source, comm, service_action, choice_json
            ) VALUES (?, ?, ?, ?, 'round_step', ?, ?, ?, ?, ?)
            """,
            (
                experiment_id,
                branch_id,
                int(round_num),
                dec["person_id"],
                dec["decision_id"],
                dec["source"],
                dec["chosen"]["communication"],
                dec["chosen"]["service_action"],
                json.dumps(dec, ensure_ascii=False),
            ),
        )


def create_fl_world(
    db_path: str | Path,
    engine_dispatch,
    *,
    engine_build_id: str,
    policy: dict[str, Any],
    n: int = 60,
    communities: int = 3,
    avg_degree: int = 8,
    network_kind: str = "sbm",
    rounds: int = 6,
    seed: int = 42,
    mode: str = "abm",
    model_per_round: int = 4,
    population_source="legacy",
    research=None,
    society=None,
    locked_plan: list[dict[str, Any]] | None = None,
    frozen_sources: list[dict[str, Any]] | None = None,
    budget: dict[str, int] | None = None,
    command_id: str | None = None,
    owner_token: str | None = None,
    formal_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a Round-0 FisherLab V3 world (zero model calls on creation!)."""
    assert_qa_db_isolated(db_path)
    ensure_fl_schema(db_path)
    formal_manifest = None
    if mode.startswith("formal_") or (society and locked_plan):
        checked = probe_formal_status()
        if not checked["available"]:
            raise FisherLabError(checked["status_code"], checked["reason_zh"])
        formal_manifest = {"manifest_hash": checked["manifest_hash"]}
    tok = owner_token or secrets.token_urlsafe(24)
    exp_id = "fl-" + (
        payload_digest([hash_token(tok), command_id])[:20]
        if command_id
        else secrets.token_hex(6)
    )
    cmd_id = command_id or f"cmd-create-{exp_id}"

    selected = []
    if population_source == "CSS2023_RECORDS":
        from . import records

        if mode == "hybrid":
            raise FisherLabError(
                "ACCESS_DENIED", "实录模式仅在本机运行，请切换为校准合成后使用模型。"
            )
        selected = records.sample(n, seed)

    def _create_handler(_conn, _wrow, payload):
        if selected:
            payload = dict(
                payload,
                population=dict(
                    payload["population"],
                    backgrounds=[records.projection(x) for x in selected],
                ),
            )

        if society:
            payload = dict(
                payload,
                policy=dict(title="日常", text="共享生活空间", target_action="日常"),
                locked_plan=[],
            )
        rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": cmd_id,
                "op": "fl_create",
                "payload": payload,
            }
        )
        if not rep.get("ok"):
            err = rep.get("error") or {}
            raise FisherLabError(
                "INVALID_INPUT", f"创建世界失败：{err.get('message', '参数非法')}"
            )
        data = rep["data"]
        f0 = data["initial_frame"]
        now = now_iso()
        locked_cfg = {
            "policy": f0["policy"],
            "n": int(n),
            "communities": int(communities),
            "avg_degree": int(avg_degree),
            "network_kind": network_kind,
            "rounds": int(rounds),
            "seed": int(seed),
            "mode": mode,
            "research": research,
            "model_per_round": int(model_per_round),
            "locked_plan": list(locked_plan or []),
        }
        if society:
            pol_norm = social.normalize_policy(policy, n)
            if society.get("apply_event_defaults"):
                from . import event_profiles as ep

                eprof = ep.normalize_event_profile(
                    society.get("event_profile"),
                    title=pol_norm["title"],
                    text=pol_norm["text"],
                    target_action=pol_norm["target_action"],
                )
                if society.get("auto_reach"):
                    pol_norm["initial_reach_bp"] = eprof["default_initial_reach_bp"]
                if society.get("auto_doc_barrier"):
                    pol_norm["doc_barrier_bp"] = eprof["default_doc_barrier_bp"]
                if society.get("auto_capacity"):
                    pol_norm["capacity_per_round"] = ep.default_capacity_for_profile(eprof, n)
            locked_cfg["policy"] = pol_norm
            social.init(f0, locked_cfg, society, exp_id, budget)
        _conn.execute(
            """
            INSERT INTO fl_worlds (
                experiment_id, branch_id, parent_branch_id, fork_round, world_id,
                owner_token_hash, title, mode, status, revision, head_round, max_rounds,
                seed, population_hash, graph_hash, engine_build_id, locked_config_json,
                formal_manifest_json, last_digest, created_at, updated_at
            ) VALUES (?, 'main', NULL, NULL, ?, ?, ?, ?, 'ready', 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                exp_id,
                data["world_id"],
                hash_token(tok),
                f0["policy"]["title"],
                mode,
                int(rounds),
                int(seed),
                data["population_hash"],
                data["graph_hash"],
                engine_build_id,
                json.dumps(locked_cfg, ensure_ascii=False),
                json.dumps(formal_manifest, ensure_ascii=False)
                if formal_manifest
                else None,
                f0["digest"],
                now,
                now,
            ),
        )
        if selected:
            _conn.executemany(
                "insert into person_static values(?,?,?)",
                [
                    (exp_id, p["id"], json.dumps(row, ensure_ascii=False))
                    for p, row in zip(f0["profiles"], selected)
                ],
            )
        # Store static profiles & adjacency once
        for prof in f0["profiles"]:
            fp = f"{prof['channel_pref']}:{prof['action_pref']}:" + ",".join(
                str(prof[d] // 1000)
                for d in (
                    "need",
                    "time_access",
                    "cost_sensitivity",
                    "trust_bp",
                    "digital_access",
                    "verify_tendency",
                    "expression_threshold",
                    "peer_sensitivity",
                )
            )
            _conn.execute(
                "INSERT INTO fl_profiles (experiment_id, person_id, community_id, alias, profile_json, fingerprint) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    exp_id,
                    prof["id"],
                    prof["community_id"],
                    prof["alias"],
                    json.dumps(prof, ensure_ascii=False),
                    fp,
                ),
            )
        _conn.execute(
            "INSERT INTO fl_ties (experiment_id, network_json) VALUES (?, ?)",
            (exp_id, json.dumps(f0["network"], ensure_ascii=False)),
        )
        slim0 = {k: v for k, v in f0.items() if k not in ("profiles", "network")}
        _conn.execute(
            "INSERT INTO fl_checkpoints (experiment_id, branch_id, round, frame_gz, digest, metrics_json, created_at) VALUES (?, 'main', 0, ?, ?, ?, ?)",
            (
                exp_id,
                compress_json(slim0),
                f0["digest"],
                json.dumps(f0["metrics"], ensure_ascii=False),
                now,
            ),
        )
        for doc in frozen_sources or []:
            if isinstance(doc, dict) and doc.get("doc_id"):
                _conn.execute(
                    "INSERT OR REPLACE INTO fl_rag_sources (experiment_id, doc_id, title, as_of, digest, version, text, delivered_to_json) VALUES (?, ?, ?, ?, ?, ?, ?, '[]')",
                    (
                        exp_id,
                        str(doc["doc_id"]),
                        str(doc.get("title", "")),
                        str(doc.get("as_of", "")),
                        str(doc.get("digest", "")),
                        str(doc.get("version", "1")),
                        str(doc.get("text", "")),
                    ),
                )
        b = budget or {}
        init_budget_row(
            _conn,
            exp_id,
            max_cost_micro_cny=b.get("max_cost_micro_cny", DEFAULT_MAX_COST_MICRO_CNY),
        )
        return {
            "experiment_id": exp_id,
            "branch_id": "main",
            "owner_token": tok,
            "world_id": data["world_id"],
            "round": 0,
            "revision": 0,
            "status": "ready",
            "population_hash": data["population_hash"],
            "graph_hash": data["graph_hash"],
            "warnings": data.get("warnings") or [],
            "message_zh": "世界已创建 · 第 0 轮 · 尚未调用模型",
        }

    return execute_command(
        db_path,
        tok,
        {
            "command_id": cmd_id,
            "experiment_id": exp_id,
            "branch_id": "main",
            "expected_revision": 0,
            "kind": "fl_create",
            "payload": {
                "policy": policy,
                "research": research,
                **({"society": society} if society else {}),
                "population": {
                    "n": int(n),
                    "communities": int(communities),
                    "source": population_source,
                },
                "network": {"kind": network_kind, "avg_degree": int(avg_degree)},
                "seed": int(seed),
                "rounds": int(rounds),
                "mode": mode,
                "locked_plan": list(locked_plan or []),
                "frozen_sources": list(frozen_sources or []),
            },
        },
        _create_handler,
        require_world=False,
    )


def fork_fl_branch(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    source_branch: str = "main",
    fork_round: int,
    new_branch_id: str,
    intervention_note: str = "",
    patch=None,
    mechanisms=None,
) -> dict[str, Any]:
    """Create an isolated child branch sharing immutable ancestor rounds <= fork_round."""
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        src = verify_world_owner(conn, experiment_id, source_branch, owner_token)
        f_rnd = max(0, min(int(fork_round), int(src["head_round"])))
        frame = reconstruct_frame(conn, experiment_id, source_branch, f_rnd)
        exists = conn.execute(
            "SELECT 1 FROM fl_worlds WHERE experiment_id = ? AND branch_id = ?",
            (experiment_id, new_branch_id),
        ).fetchone()
        if exists:
            conn.execute("ROLLBACK")
            raise FisherLabError("INVALID_INPUT", f"分支 {new_branch_id} 已存在。")
        now = now_iso()
        cfg = json.loads(src["locked_config_json"])
        cfg["intervention_note"] = intervention_note
        if patch or mechanisms is not None:
            from wfl_engine.fisherlab.policy import (
                normalize_policy,
                validate_mechanism_plan,
            )
            from wfl_engine.fisherlab.events import (
                sha256_digest,
                _frame_digest,
                _compact_receipt_digest,
            )

            if patch:
                if not set(patch) <= {
                    "text",
                    "channels",
                    "capacity_per_round",
                    "cost_bp",
                    "has_assistance",
                    "initial_reach_bp",
                }:
                    raise FisherLabError("INVALID_INPUT", "分支变更字段不合法。")
                frame["policy"] = normalize_policy(
                    {**frame["policy"], **patch}, len(frame["profiles"])
                )
            if mechanisms is not None:
                ok, err, warn = validate_mechanism_plan(mechanisms)
                if [a for a in mechanisms if a["id"] == "zealot"] != [
                    a for a in frame["locked_plan"] if a["id"] == "zealot"
                ]:
                    raise FisherLabError(
                        "INVALID_INPUT", "坚定者在基线指定，调整比例需另开实验。"
                    )
                if not ok:
                    raise FisherLabError(
                        "INVALID_INPUT", "；".join(err) or "模型组不可混用。"
                    )
                frame.update(
                    locked_plan=sorted(mechanisms, key=lambda x: x["id"]), warnings=warn
                )
            cfg.update(policy=frame["policy"], locked_plan=frame["locked_plan"])
            frame["policy_digest"] = sha256_digest(
                [frame["policy"], frame["locked_plan"]]
            )
            frame["digest"] = _frame_digest(
                f_rnd,
                frame["states"],
                frame["queue"],
                _compact_receipt_digest(frame["pending_messages"]),
                frame["policy_digest"],
            )
        conn.execute(
            """
            INSERT INTO fl_worlds (
                experiment_id, branch_id, parent_branch_id, fork_round, world_id,
                owner_token_hash, title, mode, status, revision, head_round, max_rounds,
                seed, population_hash, graph_hash, engine_build_id, locked_config_json,
                formal_manifest_json, last_digest, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'paused', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                experiment_id,
                new_branch_id,
                source_branch,
                f_rnd,
                f"{src['world_id']}-{new_branch_id}",
                src["owner_token_hash"],
                src["title"],
                src["mode"],
                f_rnd,
                int(src["max_rounds"]),
                int(src["seed"]),
                src["population_hash"],
                src["graph_hash"],
                src["engine_build_id"],
                json.dumps(cfg, ensure_ascii=False),
                src["formal_manifest_json"],
                frame["digest"],
                now,
                now,
            ),
        )
        # Seed checkpoint at fork_round on child branch for clean fast reconstruction
        slim = {k: v for k, v in frame.items() if k not in ("profiles", "network")}
        conn.execute(
            "INSERT INTO fl_checkpoints (experiment_id, branch_id, round, frame_gz, digest, metrics_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                experiment_id,
                new_branch_id,
                f_rnd,
                compress_json(slim),
                frame["digest"],
                json.dumps(frame["metrics"], ensure_ascii=False),
                now,
            ),
        )
        conn.execute("COMMIT")
        return {
            "experiment_id": experiment_id,
            "branch_id": new_branch_id,
            "fork_round": f_rnd,
            "digest": frame["digest"],
        }
    finally:
        conn.close()


# An API activity already serializes a branch. Direct worker clients must also
# share that boundary so that competing schedulers cannot reserve the same turn.
_round_gates = weakref.WeakValueDictionary()
_round_gates_guard = threading.Lock()


def _one_branch_at_a_time(step):
    @wraps(step)
    def protected(db_path, engine_dispatch, experiment_id, owner_token, **options):
        key = (Path(db_path).resolve(), experiment_id, options.get("branch_id", "main"))
        with _round_gates_guard:
            gate = _round_gates.setdefault(key, threading.Lock())
        # No SQLite transaction is held while another caller completes. Its
        # successor rechecks ownership and revision in the usual transaction.
        with gate:
            return step(db_path, engine_dispatch, experiment_id, owner_token, **options)

    return protected


@_one_branch_at_a_time
def step_fl_round(
    db_path: str | Path,
    engine_dispatch,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str = "main",
    expected_revision: int | None = None,
    command_id: str | None = None,
    provider: DeepSeekProvider | None = None,
    use_mock_model: bool = False,
    mock_decision_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    fallback_on_error: bool = False,
    skip_invalid: bool = False,
    interventions: list[dict[str, Any]] | None = None,
    model_limit_override: int | None = None,
    allow_memories_outbound: bool = False,
    allow_sources_outbound: bool = False,
    rate_limiter: StartRateLimiter | None = None,
    formal_dir: Path | None = None,
    progress=None,
    concurrency=1,
    strategy="rotate",
) -> dict[str, Any]:
    """Execute one round with transactional preparation, lock-free model/Lean I/O, and atomic commit."""
    assert_qa_db_isolated(db_path)
    ensure_fl_schema(db_path)

    # Short tx 1: inspect world & prepare plan
    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        w_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        cur_rev = int(w_row["revision"])
        if expected_revision is not None and cur_rev != int(expected_revision):
            conn.execute("ROLLBACK")
            raise FisherLabError(
                "STALE_REVISION",
                f"世界版本已变化（当前 {cur_rev}），请刷新后再推进。",
                retryable=True,
            )
        head_r = int(w_row["head_round"])
        max_r = int(w_row["max_rounds"])
        if head_r >= max_r:
            conn.execute("COMMIT")
            return {
                "experiment_id": experiment_id,
                "branch_id": branch_id,
                "round": head_r,
                "status": "finished",
                "revision": cur_rev,
                "message_zh": "已到达设定末轮。",
            }

        next_r = head_r + 1
        cfg = json.loads(w_row["locked_config_json"])
        mode = str(w_row["mode"])
        model_lim = int(
            model_limit_override
            if model_limit_override is not None
            else cfg.get("model_per_round", 0)
        )
        if mode == "abm":
            model_lim = 0

        frame = reconstruct_frame(conn, experiment_id, branch_id, head_r)
        ids = None
        if (
            model_lim > 0
            and model_lim < len(frame["profiles"])
            and strategy != "rotate"
        ):
            candidates = list(frame["profiles"])
            if strategy == "core":
                candidates.sort(
                    key=lambda x: (
                        x["id"] not in frame["network"]["brokers"],
                        -len(frame["network"]["in_adj"][x["id"]]),
                        x["id"],
                    )
                )
            elif strategy == "community":
                candidates.sort(
                    key=lambda x: (
                        x["community_id"] != "c" + str(head_r % cfg["communities"]),
                        frame["states"][x["id"]]["model_decision_count"],
                        x["id"],
                    )
                )
            ids = [x["id"] for x in candidates[:model_lim]]
        study = cfg.get("research") or {}
        extra = {}
        if study.get("scene") == "opinion":
            extra["no_service"] = True
        if study.get("design") == "random" or study.get("at", 1) > 1:
            if next_r == 1:
                extra["fixture_initial_targets"] = (
                    study["targets"] if study["at"] == 1 else []
                )
            if next_r == study["at"] > 1:
                if study["design"] == "random":
                    if study["targets"]:
                        interventions = [
                            *(interventions or []),
                            dict(kind="inst_targeted", target_ids=study["targets"]),
                        ]
                else:
                    interventions = [
                        *(interventions or []),
                        dict(
                            kind="inst_broadcast",
                            reach_bp=frame["policy"]["initial_reach_bp"],
                        ),
                    ]
        v34 = "social" in frame
        if v34:
            social.need(
                not interventions or next_r >= study["at"], "自然期不能提前投放政策。"
            )
            social.need(
                model_limit_override in (None, cfg["model_per_round"]), "名额已冻结"
            )
            roster = social.pick(
                frame["social"], next_r, model_lim if mode == "hybrid" else 0
            )
            ids = list(roster) or None
            unstaged = frame
            dynamics = social
            if "event_profile" not in frame["social"]["plan"]:
                from . import social_legacy as dynamics
            frame = dynamics.stage(frame, next_r)
            views_policy = unstaged["policy"]
        prep_rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": command_id or f"prep-{experiment_id}-{next_r}",
                "op": "fl_prepare",
                "payload": {
                    "frame": frame,
                    **extra,
                    "next_round": next_r,
                    "effective_interventions": list(interventions or []),
                    "model_limit": model_lim,
                    "model_person_ids": ids,
                },
            }
        )
        if not prep_rep.get("ok"):
            conn.execute("ROLLBACK")
            raise FisherLabError(
                "INVALID_INPUT",
                f"准备第 {next_r} 轮失败：{prep_rep.get('error', {}).get('message', '')}",
            )
        engine_plan = plan = prep_rep["data"]
        if v34:
            views = dynamics.freeze(
                conn, experiment_id, branch_id, frame, engine_plan, roster, next_r
            )
            plan = dict(
                plan,
                views=views,
                plan_digest=payload_digest([plan["plan_digest"], views]),
            )
        formal_required = mode.startswith("formal_") or (
            v34 and bool(cfg["locked_plan"])
        )
        if formal_required and any(
            x.get("force_deliver") for x in frame.get("pending_messages", [])
        ):
            raise FisherLabError("INVALID_PROOF", "正式运行不允许强制社交投递。")
        old = conn.execute(
            "select plan_digest from fl_plans where experiment_id=? and branch_id=? and round=?",
            (experiment_id, branch_id, next_r),
        ).fetchone()
        if old and old[0] != plan["plan_digest"]:
            raise FisherLabError("PLAN_MISMATCH", "已锁定的计划不允许覆盖。")
        now = now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO fl_plans (experiment_id, branch_id, round, plan_id, plan_digest, status, plan_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'prepared', ?, ?, ?)",
            (
                experiment_id,
                branch_id,
                next_r,
                plan["plan_id"],
                plan["plan_digest"],
                json.dumps(plan["request"], ensure_ascii=False),
                now,
                now,
            ),
        )
        conn.execute(
            "UPDATE fl_worlds SET status='waiting_model', updated_at=? WHERE experiment_id=? AND branch_id=?",
            (now, experiment_id, branch_id),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()

    if formal_required:
        checked = probe_formal_status(formal_dir)
        pin = json.loads(w_row["formal_manifest_json"] or "{}").get("manifest_hash")
        if not pin and head_r:
            with closing(connect_fl(db_path)) as audit:
                prior = audit.execute(
                    "select distinct manifest_hash from fl_proofs where experiment_id=? and branch_id=?",
                    (experiment_id, branch_id),
                ).fetchall()
                if len(prior) == 1:
                    pin = prior[0][0]
        if not pin and not head_r:
            pin = checked.get("manifest_hash")
        if not checked["available"] or not pin or checked["manifest_hash"] != pin:
            _set_world_status(db_path, experiment_id, branch_id, "needs_review")
            raise FisherLabError(
                "INVALID_PROOF" if checked["available"] else checked["status_code"],
                "本机证明不可用或版本与建档时不符，已停止。",
            )
    verified = {}
    if formal_required and not mode.startswith("formal_"):
        from .formal_bridge import run_formal_batch

        for stage in ("deliver", "decide"):
            ok, proof = run_formal_batch(
                engine_plan["formal_inputs"][stage], formal_dir=formal_dir
            )
            if not ok or proof.get("manifest_hash") != pin:
                _set_world_status(db_path, experiment_id, branch_id, "needs_review")
                raise FisherLabError(
                    "INVALID_PROOF", proof.get("message_zh", "门槛核验失败")
                )
            verified[stage] = proof
    # Phase 3 (LOCK-FREE): Model tasks (real DeepSeekProvider or explicit QA mock transport)
    from .scheduler import dispatch_tasks

    paused_reason = ""
    try:
        validated_decisions = dispatch_tasks(
            db_path,
            experiment_id,
            branch_id,
            next_r,
            plan,
            provider,
            memories=allow_memories_outbound,
            sources=allow_sources_outbound,
            limiter=rate_limiter,
            progress=progress if progress is not None else {},
            concurrency=concurrency,
            mock=mock_decision_fn if use_mock_model else None,
            allow_fallback=fallback_on_error,
            skip_invalid=skip_invalid,
            frame=unstaged if v34 else frame,
        )
    except FisherLabError as err:
        _set_world_status(
            db_path,
            experiment_id,
            branch_id,
            "needs_review" if err.code == "PROVIDER_UNKNOWN" else "paused",
        )
        raise

    # Short tx 2: commit atomically
    original_proposals = validated_decisions
    if v34 and validated_decisions:
        validated_decisions = social.translate(views, validated_decisions, views_policy)
    commit_rep = verified_dispatch(
        engine_dispatch,
        {
            "protocol": "WFL/1.0",
            "request_id": command_id or f"com-{experiment_id}-{next_r}",
            "op": "fl_commit",
            "payload": {
                "frame": frame,
                "plan": engine_plan,
                "validated_decisions": validated_decisions,
            },
        },
        formal_dir,
    )
    if not commit_rep.get("ok"):
        err = commit_rep.get("error") or {}
        _set_world_status(db_path, experiment_id, branch_id, "needs_review")
        raise FisherLabError(
            str(err.get("code", "INVALID_INPUT")),
            f"提交第 {next_r} 轮失败：{err.get('message', '')}",
        )
    cdata = commit_rep["data"]
    if v34:
        if verified:
            cdata["proofs"] = verified
        dynamics.finalize(frame, views, cdata, original_proposals, next_r, unstaged)
        for key in ("policy", "locked_plan", "network", "profiles"):
            cdata["next_frame"][key] = unstaged[key]
    if formal_required and cdata["decisions"][0].get("private_input"):
        from .formal_bridge import run_formal_batch

        rows = [d["private_input"] for d in cdata["decisions"]]
        ok, private = run_formal_batch(
            dict(
                stage="private",
                round=next_r,
                schema="fisherlab-formal-1",
                plan_hash=plan["plan_digest"],
                rows=rows,
            ),
            formal_dir=formal_dir,
        )
        if not ok or private["rows"] != [
            d["after"]["attitude_bp"] for d in cdata["decisions"]
        ]:
            raise FisherLabError("INVALID_PROOF", "私态更新核对失败。")
        cdata["proofs"]["private"] = private
    if (
        not fallback_on_error
        and not skip_invalid
        and cdata.get("metrics", {}).get("fallback_n")
    ):
        raise FisherLabError("REJECTED", "严格模式禁止用规则替换无效模型结果。")

    conn2 = connect_fl(db_path)
    try:
        conn2.execute("BEGIN IMMEDIATE")
        w2 = verify_world_owner(conn2, experiment_id, branch_id, owner_token)
        if int(w2["revision"]) != cur_rev:
            conn2.execute("ROLLBACK")
            raise FisherLabError(
                "STALE_REVISION",
                "并发提交冲突，已回退至上一已提交状态。",
                retryable=True,
            )
        if (
            conn2.execute(
                "select plan_digest from fl_plans where experiment_id=? and branch_id=? and round=?",
                (experiment_id, branch_id, next_r),
            ).fetchone()[0]
            != plan["plan_digest"]
        ):
            raise FisherLabError("PLAN_MISMATCH", "计划已变化。")
        if formal_required:
            proofs = cdata.get("proofs", {})
            if set(proofs) not in (
                {"deliver", "decide"},
                {"deliver", "decide", "private"},
            ) or any(p.get("manifest_hash") != pin for p in proofs.values()):
                conn2.execute("ROLLBACK")
                _set_world_status(db_path, experiment_id, branch_id, "needs_review")
                raise FisherLabError(
                    "INVALID_PROOF", "双阶段构建版本不一致，拒绝提交。"
                )
            conn2.execute(
                "UPDATE fl_worlds SET formal_manifest_json=? WHERE experiment_id=? AND branch_id=?",
                (json.dumps({"manifest_hash": pin}), experiment_id, branch_id),
            )
        for stage, proof in cdata.get("proofs", {}).items():
            conn2.execute(
                "INSERT INTO fl_proofs VALUES(?,?,?,?,?,1,?,?,?)",
                (
                    experiment_id,
                    branch_id,
                    next_r,
                    plan["plan_digest"],
                    stage,
                    proof["manifest_hash"],
                    json.dumps(proof),
                    now_iso(),
                ),
            )
        conn2.execute(
            "UPDATE fl_jobs SET status='APPLIED' WHERE experiment_id=? AND branch_id=? AND round=? AND task_kind='decision' AND status='VALIDATED'",
            (experiment_id, branch_id, next_r),
        )
        _persist_round_bundle(
            conn2,
            experiment_id=experiment_id,
            branch_id=branch_id,
            round_num=next_r,
            base_digest=frame["digest"],
            next_digest=cdata["next_digest"],
            delta=cdata["delta"],
            next_frame=cdata["next_frame"],
            events=cdata["events"],
            receipts=cdata["receipts"],
            decisions=cdata["decisions"],
            metrics=cdata["metrics"],
            task_usage=cdata["task_usage"],
        )
        from .rag_memory import sync_round_memories

        sync_round_memories(
            conn2,
            experiment_id=experiment_id,
            branch_id=branch_id,
            round_num=next_r,
            profiles=frame["profiles"],
            states=cdata["next_frame"]["states"],
            receipts=cdata["receipts"],
            decisions=cdata["decisions"],
        )
        if next_r % 3 == 0:
            from .queries import get_scoped_receipts
            from wfl_engine.fisherlab.memory import compress_memory_summary

            for pid in frame["states"]:
                rc = get_scoped_receipts(
                    conn2, experiment_id, branch_id, person_id=pid, cutoff_round=next_r
                )
                if not rc:
                    continue
                note = compress_memory_summary(rc, cutoff_round=next_r)
                conn2.execute(
                    "INSERT INTO fl_memory_notes VALUES(?,?,?,?,?,?,?)",
                    (
                        experiment_id,
                        branch_id,
                        pid,
                        next_r,
                        note["text"],
                        json.dumps(note["evidence_ids"]),
                        now_iso(),
                    ),
                )
        for doc in frame["frozen_sources"]:
            ids = [
                x["recipient_id"]
                for x in cdata["receipts"]
                if x["source_id"] == "institution"
                and x["text"] == "资料索引 " + doc["doc_id"]
            ]
            if ids:
                old = json.loads(
                    conn2.execute(
                        "select delivered_to_json from fl_rag_sources where experiment_id=? and doc_id=?",
                        (experiment_id, doc["doc_id"]),
                    ).fetchone()[0]
                )
                old.append({"branch": branch_id, "round": next_r, "ids": ids})
                conn2.execute(
                    "update fl_rag_sources set delivered_to_json=? where experiment_id=? and doc_id=?",
                    (json.dumps(old), experiment_id, doc["doc_id"]),
                )
        new_status = "finished" if next_r >= max_r else "paused"
        now = now_iso()
        conn2.execute(
            "UPDATE fl_worlds SET status=?, revision=revision+1, head_round=?, last_digest=?, updated_at=? WHERE experiment_id=? AND branch_id=?",
            (new_status, next_r, cdata["next_digest"], now, experiment_id, branch_id),
        )
        conn2.execute(
            "UPDATE fl_plans SET status='committed', updated_at=? WHERE experiment_id=? AND branch_id=? AND round=?",
            (now, experiment_id, branch_id, next_r),
        )
        conn2.execute("COMMIT")
    finally:
        conn2.close()

    return {
        "experiment_id": experiment_id,
        "branch_id": branch_id,
        "round": next_r,
        "revision": cur_rev + 1,
        "status": new_status,
        "metrics": cdata["metrics"],
        "task_usage": cdata["task_usage"],
        "next_digest": cdata["next_digest"],
        "paused_note_zh": paused_reason,
    }


def _set_world_status(
    db_path: str | Path, experiment_id: str, branch_id: str, status: str
) -> None:
    conn = connect_fl(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE fl_worlds SET status=?, updated_at=? WHERE experiment_id=? AND branch_id=?",
            (status, now_iso(), experiment_id, branch_id),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


def run_four_world_comparison(
    engine_dispatch,
    *,
    policy: dict[str, Any],
    factor_a: dict[str, Any],
    factor_b: dict[str, Any],
    n: int = 60,
    rounds: int = 6,
    seeds: list[int] | None = None,
    formal_verified: bool = False,
    use_lean=False,
    network="sbm",
    population_source="legacy",
    research=None,
    progress=None,
) -> dict[str, Any]:
    """Deterministic paired 00/10/01/11 runner over pre-registered seeds (zero paid calls)."""
    from wfl_engine.fisherlab.experiments import summarize_paired_seeds

    from wfl_engine.fisherlab.contracts import ENGINE_BUILD_ID

    formal_verified = False
    logs = []

    def get(rep):
        if not rep.get("ok"):
            err = rep.get("error", {})
            raise FisherLabError(
                err.get("code", "INVALID_INPUT"), err.get("message", "核对失败")
            )
        return rep["data"]

    seed_list = (
        list(seeds) if seeds else list(range(101, 121))
    )  # 20 pre-registered paired seeds
    seed_rows: list[dict[str, Any]] = []
    first_detail: dict[str, Any] | None = None

    for sd in seed_list:
        cell_series: dict[str, dict[str, Any]] = {}
        cell_manifests: dict[str, dict[str, Any]] = {}
        for cell, use_a, use_b in (
            ("00", False, False),
            ("10", True, False),
            ("01", False, True),
            ("11", True, True),
        ):
            plan = []
            if use_a:
                plan.append({**factor_a, "enabled": True})
            if use_b:
                plan.append({**factor_b, "enabled": True})
            cr = engine_dispatch(
                {
                    "protocol": "WFL/1.0",
                    "request_id": f"cmp-c-{sd}-{cell}",
                    "op": "fl_create",
                    "payload": {
                        "policy": policy,
                        "population": {
                            "n": n,
                            "source": population_source,
                            "communities": min(n, 3 if n <= 150 else 8),
                        },
                        "network": {"kind": network, "avg_degree": min(8, n - 1)},
                        "seed": sd,
                        "rounds": rounds,
                        "mode": "formal_abm" if use_lean else "abm",
                        "locked_plan": plan,
                    },
                }
            )
            frame = get(cr)["initial_frame"]
            for r in range(1, rounds + 1):
                pr = engine_dispatch(
                    {
                        "protocol": "WFL/1.0",
                        "request_id": f"cmp-p-{sd}-{cell}-{r}",
                        "op": "fl_prepare",
                        "payload": {"frame": frame, "next_round": r},
                    }
                )
                if progress and progress["stop"].is_set():
                    raise FisherLabError("PAUSED", "对照已停止，未发布部分结论。")
                cm = verified_dispatch(
                    engine_dispatch,
                    {
                        "protocol": "WFL/1.0",
                        "request_id": f"cmp-m-{sd}-{cell}-{r}",
                        "op": "fl_commit",
                        "payload": {"frame": frame, "plan": pr["data"]},
                    },
                )
                out = get(cm)
                frame = out["next_frame"]
                if use_lean:
                    for stage in ("deliver", "decide"):
                        proof = out["proofs"][stage]
                        logs.append(
                            dict(
                                seed=sd,
                                cell=cell,
                                **{
                                    k: proof[k]
                                    for k in (
                                        "stage",
                                        "round",
                                        "plan_hash",
                                        "input_hash",
                                        "output_hash",
                                        "manifest_hash",
                                    )
                                },
                            )
                        )
                if progress:
                    progress["done"] += 1
            m = frame["metrics"]
            cell_series[cell] = m
            cell_manifests[cell] = {
                "population_hash": frame["population_hash"],
                "graph_hash": frame["graph_hash"],
                "seed": sd,
                "round": rounds,
                "capacity_per_round": frame["policy"]["capacity_per_round"],
                "mode": frame["mode"],
                "engine_build_id": ENGINE_BUILD_ID,
            }
        cmp_rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": f"cmp-x-{sd}",
                "op": "fl_compare",
                "payload": {
                    "aligned_run_manifests": cell_manifests,
                    "metric_series": cell_series,
                    "design": {"metric": "completed_rate_bp"},
                },
            }
        )
        inter = get(cmp_rep).get("interactions")
        row = {
            "seed": sd,
            "y00_pct": inter["y00_pct"] if inter else None,
            "y10_pct": inter["y10_pct"] if inter else None,
            "y01_pct": inter["y01_pct"] if inter else None,
            "y11_pct": inter["y11_pct"] if inter else None,
            "effect_a_pp": inter["effect_a_pp"] if inter else None,
            "effect_b_pp": inter["effect_b_pp"] if inter else None,
            "interaction_pp": inter["interaction_pp"] if inter else None,
            "warnings": (cmp_rep.get("data") or {}).get("validity_warnings") or [],
        }
        seed_rows.append(row)
        if first_detail is None:
            first_detail = {
                "seed": sd,
                "series": cell_series,
                "comparison": cmp_rep.get("data"),
            }

    formal_verified = (
        use_lean
        and len(logs) == 8 * rounds * len(seed_list)
        and len({l["manifest_hash"] for l in logs}) == 1
    )
    summary = summarize_paired_seeds(seed_rows, expected_direction="positive")
    return {
        "formal_verified": bool(formal_verified),
        "audit": logs,
        "network": network,
        "label_zh": "运行已核对（Lean 4）"
        if formal_verified
        else "未形式核验（透明规则对照）",
        "factor_a": factor_a,
        "factor_b": factor_b,
        "n": n,
        "rounds": rounds,
        "seed_rows": seed_rows,
        "summary": summary,
        "first_detail": first_detail,
    }
