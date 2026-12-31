"""Core FisherLab V3 policy simulation engine (`fl_create`, `fl_prepare`, `fl_commit`, `fl_graph`).

Strict invariants:
- Pure / explicit-state functions: zero DB, zero network, zero API keys, zero Streamlit.
- Single source of truth for diffusion edges: EVERY information edge comes from an actual `receipt`.
- Unreached residents (`aware_at is None`) cannot cite policy content, relay, or apply.
- Public silence and service completion are independent (silent residents may apply & complete).
- Service queue processes FIFO up to `capacity_per_round`; capacity=0 -> zero completions.
- Exact basis-point calculus (`0..10000`) clipped ONCE per round per channel: `clip(p0 + sum(delta))`.
- Formal modes (`formal_abm`, `formal_hybrid`) strictly require verified Lean 4 `formal_outputs`.
- Compact scalable frames support 1000 agents x 30 rounds with sub-second rounds & small graph payloads.
"""

from __future__ import annotations

import math
from contextvars import ContextVar

# Set only in the studio process, never deserialized from a WFL request.
formal_runner = ContextVar("formal_runner", default=None)

from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ..domain import WflError, bad_request, out_of_range
from .contracts import (
    BPS_MAX,
    COMM_ACTIONS,
    MAX_AGENTS,
    MAX_COMM_INBOX,
    MAX_GRAPH_EDGES,
    MAX_GRAPH_NODES,
    MAX_ROUNDS,
    MIN_AGENTS,
    MIN_ROUNDS,
    SERVICE_ACTIONS,
    SIM_MODES,
    attitude_tier,
    blake_id,
    clip_bp,
    deterministic_shuffle,
    fire_gate,
    mul_bp,
    require_enum,
    require_int,
    rng_draw,
    sha256_digest,
    share_bp,
    validate_model_decision,
)
from .network import build_network
from .policy import (
    BUILTIN_MECHANISMS,
    base_channel_probs,
    channel_fit_bp,
    eval_custom_expr,
    eval_mechanism_delta,
    initial_attitude_bp,
    normalize_policy,
    validate_mechanism_plan,
)
from .population import generate_population
from .society import synthesize, resident_context

GRAPH_SCOPES = ("round", "cumulative", "person")
GRAPH_FILTERS = ("all", "unreached", "aware_silent", "applied", "blocked", "completed")


def _init_person_state(profile: Dict[str, Any], seed: int) -> Dict[str, Any]:
    return {
        "aware_at": None,
        "attitude_bp": initial_attitude_bp(profile, seed),
        "expressed_at": None,
        "last_action": "none",
        "service_state": "none",
        "blocked_reason": None,
        "applied_at": None,
        "completed_at": None,
        "trust_bp": int(profile["trust_bp"]),
        "last_stance_dir": 0,  # -1 oppose, 0 neutral/unknown, +1 support
        "relay_count": 0,
        "receipt_count": 0,
        "model_decision_count": 0,
    }


def _compute_metrics(
    states: Dict[str, Dict[str, Any]],
    *,
    round_num: int,
    n: int,
    new_aware_n: int = 0,
    new_completed_n: int = 0,
    model_n: int = 0,
    silent_model_n: int = 0,
    rule_n: int = 0,
    fallback_n: int = 0,
    capacity_saturated: bool = False,
    prob_clipped: bool = False,
) -> Dict[str, Any]:
    aware_n = 0
    applied_n = 0
    blocked_n = 0
    completed_n = 0
    expressed_n = 0
    aware_silent_n = 0
    support_n = 0
    oppose_n = 0
    neutral_n = 0
    att_sum = 0
    trust_sum = 0
    for st in states.values():
        is_aw = st.get("aware_at") is not None
        svc = st.get("service_state", "none")
        is_ex = st.get("expressed_at") is not None
        if is_aw:
            aware_n += 1
            if not is_ex:
                aware_silent_n += 1
        if svc == "applied":
            applied_n += 1
        elif svc == "blocked":
            blocked_n += 1
        elif svc == "completed":
            completed_n += 1
        if is_ex:
            expressed_n += 1
        att = int(st.get("attitude_bp", 5000))
        att_sum += att
        trust_sum += int(st.get("trust_bp", 5000))
        tier = attitude_tier(att)
        if tier == "support":
            support_n += 1
        elif tier == "oppose":
            oppose_n += 1
        else:
            neutral_n += 1
    pending_n = applied_n + blocked_n
    unreached_n = max(0, n - aware_n)
    return {
        "round": round_num,
        "total_n": n,
        "aware_n": aware_n,
        "unreached_n": unreached_n,
        "new_aware_n": new_aware_n,
        "applied_n": applied_n,
        "blocked_n": blocked_n,
        "pending_n": pending_n,
        "completed_n": completed_n,
        "new_completed_n": new_completed_n,
        "expressed_n": expressed_n,
        "aware_silent_n": aware_silent_n,
        "completed_rate_bp": share_bp(completed_n, n) or 0,
        "aware_rate_bp": share_bp(aware_n, n) or 0,
        "support_n": support_n,
        "oppose_n": oppose_n,
        "neutral_n": neutral_n,
        "attitude_mean_bp": (att_sum // n) if n > 0 else 5000,
        "trust_mean_bp": (trust_sum // n) if n > 0 else 5000,
        "model_n": model_n,
        "silent_model_n": silent_model_n,
        "rule_n": rule_n,
        "fallback_n": fallback_n,
        "capacity_saturated": bool(capacity_saturated),
        "prob_clipped": bool(prob_clipped),
    }


def _frame_digest(
    round_num: int,
    states: Dict[str, Dict[str, Any]],
    queue: Sequence[str],
    pending_messages_digest: str,
    policy_digest: str,
) -> str:
    compact_states = [
        [
            pid,
            st.get("aware_at"),
            int(st.get("attitude_bp", 5000)),
            st.get("expressed_at"),
            st.get("service_state", "none"),
            st.get("blocked_reason"),
            int(st.get("trust_bp", 5000)),
            int(st.get("receipt_count", 0)),
        ]
        for pid, st in sorted(states.items())
    ]
    return sha256_digest(
        {
            "round": round_num,
            "states": compact_states,
            "queue": list(queue),
            "pending_msg": pending_messages_digest,
            "policy": policy_digest,
        }
    )


def _compact_receipt_digest(messages: Sequence[Dict[str, Any]]) -> str:
    return sha256_digest(
        [
            [
                m.get("event_id"),
                m.get("sender_id"),
                m.get("round"),
                m.get("kind"),
                m.get("target_id"),
            ]
            for m in messages
        ]
    )


def fl_create(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Create initial Round-0 FisherLab policy simulation world (`fl_create`)."""
    if not isinstance(payload, dict):
        raise bad_request("payload must be a JSON object")

    pop_cfg = payload.get("population") or {}
    if not isinstance(pop_cfg, dict):
        raise bad_request("population must be an object")
    n = require_int(pop_cfg.get("n", 60), "population.n", MIN_AGENTS, MAX_AGENTS)
    communities = require_int(
        pop_cfg.get("communities", 3 if n >= 3 else 1),
        "population.communities",
        1,
        min(12, n),
    )
    seed = require_int(payload.get("seed", 42), "seed", 0)
    rounds = require_int(payload.get("rounds", 6), "rounds", MIN_ROUNDS, MAX_ROUNDS)
    mode = require_enum(str(payload.get("mode", "abm")), "mode", SIM_MODES)
    policy = normalize_policy(payload.get("policy") or {}, n)

    net_cfg = payload.get("network") or {}
    if not isinstance(net_cfg, dict):
        raise bad_request("network must be an object")
    net_kind = str(net_cfg.get("kind", "sbm"))
    max_deg = min(24, max(1, n - 1))
    avg_degree = require_int(
        net_cfg.get("avg_degree", min(8, max_deg)), "network.avg_degree", 1, max_deg
    )
    layout_seed = net_cfg.get("layout_seed")

    locked_plan = list(payload.get("locked_plan") or [])
    ok_plan, plan_errs, plan_warns = validate_mechanism_plan(locked_plan)
    if not ok_plan:
        raise WflError("INVALID_INPUT", "机制方案无效：" + "；".join(plan_errs))

    frozen_sources = list(payload.get("frozen_sources") or [])
    profiles, pop_audit = generate_population(
        n,
        seed,
        communities=communities,
        doc_barrier_bp=policy["doc_barrier_bp"],
        has_assistance=policy["has_assistance"],
    )
    source = pop_cfg.get("source", "legacy")
    if source == "CSS2023_RECORDS":
        rows = pop_cfg["backgrounds"]
        if len(rows) != n:
            raise WflError("INVALID_INPUT", "实录人口数量不符")
        for p, record in zip(profiles, rows):
            p.update(record, role="虚拟居民")
        pop_audit = synthesize(profiles, seed, policy, "baseline")
        pop_audit.update(source=source, version="css2023-record-v1")
    elif source in ("css", "baseline"):
        pop_audit = synthesize(profiles, seed, policy, source)
    network = build_network(
        profiles,
        kind=net_kind,
        avg_degree=avg_degree,
        seed=seed,
        layout_seed=layout_seed,
    )
    return _assemble_initial_world(
        profiles=profiles,
        pop_audit=pop_audit,
        network=network,
        policy=policy,
        seed=seed,
        rounds=rounds,
        mode=mode,
        locked_plan=locked_plan,
        frozen_sources=frozen_sources,
        warnings=plan_warns,
    )


def build_fixture_world(
    *,
    profiles: List[Dict[str, Any]],
    network: Dict[str, Any],
    policy: Dict[str, Any],
    seed: int = 42,
    rounds: int = 6,
    mode: str = "abm",
    locked_plan: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Deterministic fixture helper for unit tests (e.g. 4-person A/B/C/D script)."""
    norm_pol = normalize_policy(policy, len(profiles))
    pop_audit = {
        "n": len(profiles),
        "unique_fingerprints": len(profiles),
        "duplicate_rate": 0.0,
        "population_hash": sha256_digest(
            [
                {k: p.get(k) for k in ("id", "community_id", "has_docs")}
                for p in profiles
            ]
        ),
    }
    return _assemble_initial_world(
        profiles=profiles,
        pop_audit=pop_audit,
        network=network,
        policy=norm_pol,
        seed=seed,
        rounds=rounds,
        mode=mode,
        locked_plan=locked_plan or [],
        frozen_sources=[],
        warnings=[],
    )


def _assemble_initial_world(
    *,
    profiles: List[Dict[str, Any]],
    pop_audit: Dict[str, Any],
    network: Dict[str, Any],
    policy: Dict[str, Any],
    seed: int,
    rounds: int,
    mode: str,
    locked_plan: List[Dict[str, Any]],
    frozen_sources: List[Dict[str, Any]],
    warnings: List[str],
) -> Dict[str, Any]:
    n = len(profiles)
    states = {str(p["id"]): _init_person_state(p, seed) for p in profiles}
    locked_plan = sorted(locked_plan, key=lambda x: x["id"])
    for card in locked_plan:
        if card["id"] == "zealot" and card.get("enabled", True):
            params = card.get("params", {})
            count = n * params.get("share", 1000) // 10000
            for who in deterministic_shuffle(sorted(states), seed, "zealot_v1", 0)[
                :count
            ]:
                states[who].update(
                    fixed_stance=True,
                    attitude_bp=1500 if params.get("against") else 8500,
                )
    policy_digest = (
        sha256_digest([policy, locked_plan]) if locked_plan else sha256_digest(policy)
    )
    world_id = blake_id(
        "flw",
        {
            "policy": policy_digest,
            "pop": pop_audit["population_hash"],
            "graph": network["graph_hash"],
            "seed": seed,
            "rounds": rounds,
            "mode": mode,
            "plan": locked_plan,
        },
    )
    digest0 = _frame_digest(0, states, [], _compact_receipt_digest([]), policy_digest)
    metrics0 = _compute_metrics(states, round_num=0, n=n)

    initial_frame: Dict[str, Any] = {
        "schema": "fl-frame-1",
        "world_id": world_id,
        "round": 0,
        "max_rounds": rounds,
        "seed": seed,
        "mode": mode,
        "policy": policy,
        "policy_digest": policy_digest,
        "locked_plan": locked_plan,
        "frozen_sources": frozen_sources,
        "profiles": profiles,
        "network": network,
        "states": states,
        "queue": [],  # FIFO queue of person_ids with service_state=="applied"
        "pending_messages": [],  # Messages emitted in round t, eligible for delivery in round t+1
        "recent_public_reports": [],  # Last 2 rounds observable self-reported outcomes/stances per speaker
        "receipt_log_tail": [],  # Compact rolling slice for active context; full ledger stored in Studio SQLite
        "metrics": metrics0,
        "digest": digest0,
        "population_hash": pop_audit["population_hash"],
        "graph_hash": network["graph_hash"],
        "population_audit": pop_audit,
        "warnings": list(warnings),
    }

    return {
        "world_id": world_id,
        "initial_frame": initial_frame,
        "population_hash": pop_audit["population_hash"],
        "graph_hash": network["graph_hash"],
        "population_audit": pop_audit,
        "warnings": list(warnings),
    }


def _select_model_agents(
    eligible_ids: Sequence[str],
    states: Dict[str, Dict[str, Any]],
    profiles_by_id: Dict[str, Dict[str, Any]],
    limit: int,
    seed: int,
    round_num: int,
    explicit_ids: Optional[Sequence[str]] = None,
) -> List[str]:
    """Balanced round-robin model rotation prioritizing least-previously-selected agents."""
    if limit <= 0 or not eligible_ids:
        return []
    elig_set = set(eligible_ids)
    if explicit_ids is not None:
        return [pid for pid in explicit_ids if pid in elig_set][:limit]
    # Sort by (times selected before, deterministic shuffle within community, stable id)
    ranked = sorted(
        eligible_ids,
        key=lambda pid: (
            int(states[pid].get("model_decision_count", 0)),
            rng_draw(seed, pid, round_num, "model_rot_v2", 0),
            pid,
        ),
    )
    return sorted(ranked[:limit])


def _index_recent_reports(
    recent_reports: Sequence[Dict[str, Any]],
    round_num: int,
) -> Tuple[Dict[str, bool], Dict[str, int]]:
    """Pre-index latest observable self-reported completion & stance per sender ONCE per round."""
    comp_by_sender: Dict[str, bool] = {}
    stance_by_sender: Dict[str, int] = {}
    lo = round_num - 2
    for rep in recent_reports:
        r_rnd = int(rep.get("round", -1))
        if r_rnd < lo or r_rnd >= round_num:
            continue
        sender = str(rep.get("person_id", ""))
        if not sender:
            continue
        if rep.get("reported_completed") is not None:
            comp_by_sender[sender] = bool(rep["reported_completed"])
        s_dir = int(rep.get("stance_dir", 0))
        if s_dir != 0:
            stance_by_sender[sender] = s_dir
    return comp_by_sender, stance_by_sender


def _obs_for_person(
    profile: Dict[str, Any],
    st: Dict[str, Any],
    *,
    channels: Sequence[str],
    comp_by_sender: Dict[str, bool],
    stance_by_sender: Dict[str, int],
    neighbor_list: Sequence[str],
    is_direct_inst: bool = False,
    sender_is_broker: bool = False,
    has_upstream_receipt: bool = False,
) -> Dict[str, Any]:
    """Build strictly local observable DTO for one resident (O(deg), NEVER scans full reports)."""
    cfit = channel_fit_bp(profile, channels)
    att = int(st.get("attitude_bp", 5000))
    own_dir = 1 if att > 6000 else (-1 if att < 4000 else 0)
    self_id = str(profile["id"])

    comp_tot = 0
    comp_hit = 0
    opp_tot = 0
    opp_hit = 0
    for nb in neighbor_list:
        if nb == self_id:
            continue
        c_val = comp_by_sender.get(nb)
        if c_val is not None:
            comp_tot += 1
            if c_val:
                comp_hit += 1
        if own_dir != 0:
            s_val = stance_by_sender.get(nb)
            if s_val is not None and s_val != 0:
                opp_tot += 1
                if s_val == -own_dir:
                    opp_hit += 1

    obs_completed_share = share_bp(comp_hit, comp_tot) if comp_tot > 0 else None
    obs_oppose_share = (
        share_bp(opp_hit, opp_tot) if (own_dir != 0 and opp_tot > 0) else None
    )

    return {
        "need": int(profile["need"]),
        "time_access": int(profile["time_access"]),
        "cost_sensitivity": int(profile["cost_sensitivity"]),
        "trust_bp": int(st.get("trust_bp", profile["trust_bp"])),
        "digital_access": int(profile["digital_access"]),
        "verify_tendency": int(profile["verify_tendency"]),
        "expression_threshold": int(profile["expression_threshold"]),
        "peer_sensitivity": int(profile["peer_sensitivity"]),
        "channel_fit": cfit,
        "has_assistance": bool(profile.get("has_assistance", False)),
        "has_docs": bool(profile.get("has_docs", True)),
        "is_direct_inst": bool(is_direct_inst),
        "sender_is_broker": bool(sender_is_broker),
        "has_upstream_receipt": bool(has_upstream_receipt),
        "source_credibility": int(profile.get("source_credibility", 6000)),
        "isolation_sensitivity": int(profile.get("isolation_sensitivity", 5000)),
        "threshold_tau": int(profile.get("threshold_tau", 5000)),
        "own_stance_dir": own_dir,
        "obs_completed_share": obs_completed_share,
        "obs_oppose_share": obs_oppose_share,
    }


def _aggregate_mechanisms(
    locked_plan: Sequence[Dict[str, Any]],
    obs: Dict[str, Any],
    *,
    stage: str,  # "deliver" | "decide"
) -> Tuple[Dict[str, int], List[Dict[str, Any]], bool]:
    """Compute base probs + single-clip mechanism deltas. Returns (final_bp, contribs, clipped)."""
    base = base_channel_probs(obs)
    sums = {"reach": 0, "speak": 0, "apply": 0, "relay": 0}
    contribs: List[Dict[str, Any]] = []
    allowed_channels = {"reach"} if stage == "deliver" else {"speak", "apply", "relay"}

    for card in locked_plan:
        if not card.get("enabled", True):
            continue
        mid = str(card.get("id", ""))
        if mid in ("polarization", "zealot"):
            continue
        params = dict(card.get("params") or {})
        if mid in BUILTIN_MECHANISMS:
            ch, delta = eval_mechanism_delta(mid, params, obs)
        else:
            ch = str(card.get("channel", "apply"))
            delta = int(eval_custom_expr(card["expr"], params, obs))
        if ch not in allowed_channels:
            continue
        sums[ch] += delta
        contribs.append({"id": mid, "channel": ch, "delta": delta})

    final_bp = dict(base)
    clipped = False
    for ch in allowed_channels:
        raw_sum = base[ch] + sums[ch]
        if raw_sum < 0 or raw_sum > BPS_MAX:
            clipped = True
        final_bp[ch] = clip_bp(raw_sum)
    return final_bp, contribs, clipped


def fl_prepare(payload: Dict[str, Any], *, _delivery=None) -> Dict[str, Any]:
    """Prepare one simulation round: deliveries, frozen obs, eligible actions, model tasks, formal inputs."""
    if not isinstance(payload, dict):
        raise bad_request("payload must be an object")
    frame = payload.get("frame")
    if not isinstance(frame, dict) or frame.get("schema") != "fl-frame-1":
        raise bad_request("valid fl-frame-1 frame is required")

    cur_round = int(frame["round"])
    next_round = require_int(
        payload.get("next_round", cur_round + 1),
        "next_round",
        cur_round + 1,
        int(frame["max_rounds"]),
    )
    seed = int(frame["seed"])
    mode = str(frame["mode"])
    policy = dict(frame["policy"])
    profiles: List[Dict[str, Any]] = list(frame["profiles"])
    profiles_by_id = {str(p["id"]): p for p in profiles}
    all_ids = sorted(profiles_by_id.keys())
    network = frame["network"]
    out_adj: Dict[str, List[str]] = network["out_adj"]
    in_adj: Dict[str, List[str]] = network["in_adj"]
    brokers: Set[str] = set(network.get("brokers") or [])
    states: Dict[str, Dict[str, Any]] = frame["states"]
    locked_plan: List[Dict[str, Any]] = list(frame.get("locked_plan") or [])
    recent_reports: List[Dict[str, Any]] = list(
        frame.get("recent_public_reports") or []
    )
    interventions: List[Dict[str, Any]] = list(
        payload.get("effective_interventions") or []
    )
    model_limit = int(payload.get("model_limit", 0))
    explicit_model_ids = payload.get("model_person_ids")

    # Apply non-destructive round policy overrides / interventions into plan metadata
    effective_capacity = int(policy["capacity_per_round"])
    effective_assistance = bool(policy.get("has_assistance", False))
    fix_docs_ids: Set[str] = set()
    targeted_inst: List[Dict[str, Any]] = []
    for iv in interventions:
        if not isinstance(iv, dict):
            continue
        iv_r = int(iv.get("round", next_round))
        if iv_r != next_round:
            continue
        kind = str(iv.get("kind", ""))
        if kind == "capacity":
            effective_capacity = max(0, int(iv.get("value", effective_capacity)))
        elif kind == "assistance":
            effective_assistance = bool(iv.get("value", True))
        elif kind == "fix_docs":
            fix_docs_ids.update(str(x) for x in iv.get("target_ids") or [])
        elif kind in ("inst_broadcast", "inst_targeted"):
            targeted_inst.append(iv)

    # 1. Construct candidate deliveries (direct inst + previous round pending messages)
    deliveries: List[Dict[str, Any]] = []
    deferred_deliveries: List[Dict[str, Any]] = []
    formal_deliver_rows: List[Dict[str, Any]] = []
    channels = list(policy.get("channels") or ["online", "desk"])

    # Round 1 default institutional broadcast (strictly deterministic without replacement)
    explicit_targets = payload.get("fixture_initial_targets")
    if next_round == 1:
        if explicit_targets is not None:
            init_targets = [pid for pid in explicit_targets if pid in profiles_by_id]
        else:
            reach_bp = int(policy["initial_reach_bp"])
            k_init = (
                0
                if reach_bp == 0
                else max(1, math.ceil((len(all_ids) * reach_bp) / BPS_MAX))
            )
            k_init = min(len(all_ids), k_init)
            init_targets = deterministic_shuffle(all_ids, seed, "init_inst_reach", 1)[
                :k_init
            ]
        if init_targets:
            ev_id = f"ev-r01-inst-001"
            for pid in sorted(init_targets):
                deliveries.append(
                    {
                        "receipt_id": blake_id(
                            "rc", {"r": 1, "ev": ev_id, "to": pid, "ch": "institution"}
                        ),
                        "event_id": ev_id,
                        "round": 1,
                        "source_id": "institution",
                        "source_label": f"{policy.get('region') or '服务中心'}通知",
                        "recipient_id": pid,
                        "channel": "institution",
                        "kind": "inst_broadcast",
                        "text": policy["text"][:320],
                        "upstream_receipt_id": None,
                        "stance_dir": 0,
                        "reported_completed": None,
                    }
                )

    # Additional exogenous institutional broadcasts/targeted notices scheduled for next_round
    for idx_iv, iv in enumerate(targeted_inst):
        ev_id = f"ev-r{next_round:02d}-iv-{idx_iv + 1:03d}"
        if iv.get("target_ids"):
            t_list = [pid for pid in iv["target_ids"] if pid in profiles_by_id]
        elif iv.get("kind") == "inst_broadcast":
            reach_bp = int(iv.get("reach_bp", 2000))
            if iv.get("only_unreached"):
                pool = [pid for pid in all_ids if states[pid].get("aware_at") is None]
            else:
                pool = all_ids
            k_t = (
                0
                if (reach_bp == 0 or not pool)
                else max(1, math.ceil((len(pool) * reach_bp) / BPS_MAX))
            )
            t_list = deterministic_shuffle(
                pool, seed, f"iv_reach_{idx_iv}", next_round
            )[:k_t]
        else:
            t_list = []
        txt = str(iv.get("text") or policy["text"])[:320]
        ch = str(iv.get("channel") or "institution")
        for pid in sorted(t_list):
            deliveries.append(
                {
                    "receipt_id": blake_id(
                        "rc", {"r": next_round, "ev": ev_id, "to": pid, "ch": ch}
                    ),
                    "event_id": ev_id,
                    "round": next_round,
                    "source_id": "institution",
                    "source_label": str(iv.get("source_label") or "补充说明"),
                    "recipient_id": pid,
                    "channel": ch,
                    "kind": str(iv.get("kind")),
                    "text": txt,
                    "upstream_receipt_id": None,
                    "stance_dir": 0,
                    "reported_completed": None,
                }
            )

    # Pre-index recent public reports once per round: O(N) instead of O(E * N)!
    # A connection is not evidence of exposure. Only delivered reports count.
    local_reports = {}
    for report in recent_reports:
        local_reports.setdefault(report.get("recipient_id"), []).append(report)
    local_views = {
        pid: _index_recent_reports(local_reports.get(pid, []), next_round)
        for pid in all_ids
    }

    # Social candidate deliveries from previous round's pending_messages
    inbox_candidates: Dict[str, List[Dict[str, Any]]] = {}
    for msg_idx, msg in enumerate(frame.get("pending_messages") or []):
        sender = str(msg["sender_id"])
        if sender == "institution" or sender not in out_adj:
            continue
        target_id = msg.get("target_id") or ""
        if target_id == "institution":
            continue
        # If targeted to a specific neighbor, deliver only to that neighbor (must be in out_adj or direct)
        if target_id and target_id in profiles_by_id and target_id != sender:
            candidates = [target_id]
        else:
            candidates = list(out_adj.get(sender) or [])
        force_deliver = not mode.startswith("formal_") and bool(
            msg.get("force_deliver", False)
        )
        for rec_id in candidates:
            if rec_id == sender:
                continue
            prof_r = profiles_by_id[rec_id]
            st_r = states[rec_id]
            obs_d = _obs_for_person(
                prof_r,
                st_r,
                channels=channels,
                comp_by_sender=local_views[rec_id][0],
                stance_by_sender=local_views[rec_id][1],
                neighbor_list=in_adj.get(rec_id) or (),
                is_direct_inst=False,
                sender_is_broker=(
                    sender in brokers
                    and msg.get("kind") == "relay"
                    and msg.get("institution_upstream", False)
                ),
                has_upstream_receipt=bool(msg.get("upstream_receipt_id")),
            )
            final_d, contribs_d, clipped_d = _aggregate_mechanisms(
                locked_plan, obs_d, stage="deliver"
            )
            u_reach = rng_draw(seed, rec_id, next_round, f"reach_{sender}", msg_idx)
            formal_deliver_rows.append(
                {
                    "row_id": f"{next_round}:{sender}:{rec_id}:{msg_idx}",
                    "obs": obs_d,
                    "draws": {"reach": u_reach},
                }
            )
            # In non-formal modes evaluate immediately; formal mode overrides with Lean outputs at commit!
            passed = (
                fire_gate(u_reach, final_d["reach"])
                if _delivery is None
                else _delivery[formal_deliver_rows[-1]["row_id"]]["allowed"]["reach"]
            )
            if force_deliver or passed:
                prio = 1 if sender in brokers else 2
                tie = rng_draw(seed, rec_id, next_round, f"inbox_tie_{sender}", msg_idx)
                inbox_candidates.setdefault(rec_id, []).append(
                    {
                        "prio": prio,
                        "tie": tie,
                        "delivery": {
                            "receipt_id": blake_id(
                                "rc",
                                {
                                    "r": next_round,
                                    "ev": msg["event_id"],
                                    "to": rec_id,
                                    "ch": "social",
                                },
                            ),
                            "event_id": msg["event_id"],
                            "round": next_round,
                            "source_id": sender,
                            "source_label": profiles_by_id[sender]["alias"],
                            "recipient_id": rec_id,
                            "channel": "social",
                            "kind": str(msg["kind"]),
                            "text": str(msg["text"])[:320],
                            "upstream_receipt_id": msg.get("upstream_receipt_id"),
                            "stance_dir": int(msg.get("stance_dir", 0)),
                            "reported_completed": msg.get("reported_completed"),
                            "reach_bp_preview": final_d["reach"],
                            "reach_draw": u_reach,
                            "reach_contribs": contribs_d,
                            "reach_clipped": clipped_d,
                        },
                    }
                )

    # Enforce MAX_COMM_INBOX = 6 social deliveries per recipient per round
    for rec_id in sorted(inbox_candidates.keys()):
        cands = sorted(
            inbox_candidates[rec_id],
            key=lambda x: (
                x["prio"],
                x["tie"],
                x["delivery"]["source_id"],
                x["delivery"]["event_id"],
            ),
        )
        for item in cands[:MAX_COMM_INBOX]:
            deliveries.append(item["delivery"])
        for item in cands[MAX_COMM_INBOX:]:
            deferred_deliveries.append(
                {
                    "event_id": item["delivery"]["event_id"],
                    "recipient_id": rec_id,
                    "source_id": item["delivery"]["source_id"],
                    "round": next_round,
                    "reason": "inbox_cap_6",
                }
            )

    # Compute which residents will be aware after this round's deliveries
    new_rc_by_person: Dict[str, List[Dict[str, Any]]] = {}
    for d in deliveries:
        new_rc_by_person.setdefault(d["recipient_id"], []).append(d)

    # 2. Freeze round-start views, compute theoretical inputs, eligible actions, bounds
    eligible_actions: Dict[str, Dict[str, Any]] = {}
    bounds: Dict[str, Dict[str, Any]] = {}
    formal_decide_rows: List[Dict[str, Any]] = []
    aware_after_delivery: List[str] = []

    for pid in all_ids:
        prof = dict(profiles_by_id[pid])
        if effective_assistance:
            prof["has_assistance"] = True
        if pid in fix_docs_ids:
            prof["has_docs"] = True
        st = states[pid]
        was_aware = st.get("aware_at") is not None
        got_new = pid in new_rc_by_person
        is_aware = was_aware or got_new
        if is_aware:
            aware_after_delivery.append(pid)

        svc = str(st.get("service_state", "none"))
        if not is_aware:
            allowed_comm = ["silent"]
            allowed_svc = ["none", "defer"]
        else:
            allowed_comm = list(COMM_ACTIONS)
            if svc == "completed":
                allowed_svc = ["none"]
            elif svc == "applied":
                allowed_svc = ["none", "defer"]
            elif svc == "blocked":
                allowed_svc = ["none", "defer", "retry"]
            else:
                allowed_svc = ["none", "apply", "defer"]

        obs_b = _obs_for_person(
            prof,
            st,
            channels=channels,
            comp_by_sender=local_views[pid][0],
            stance_by_sender=local_views[pid][1],
            neighbor_list=local_views[pid][0].keys() | local_views[pid][1].keys(),
            is_direct_inst=False,
            sender_is_broker=(pid in brokers),
            has_upstream_receipt=bool(was_aware or got_new),
        )
        if policy.get("cost_bp"):
            obs_b["need"] = clip_bp(
                obs_b["need"] - mul_bp(policy["cost_bp"], obs_b["cost_sensitivity"])
            )
        final_b, contribs_b, clipped_b = _aggregate_mechanisms(
            locked_plan, obs_b, stage="decide"
        )
        draws_b = {
            "speak": rng_draw(seed, pid, next_round, "speak", 0),
            "apply": rng_draw(seed, pid, next_round, "apply", 0),
            "relay": rng_draw(seed, pid, next_round, "relay", 0),
        }
        if mode in ("hybrid", "formal_hybrid") and locked_plan:
            for gate, deny in (
                ("speak", None),
                ("apply", {"retry", "apply"}),
                ("relay", {"relay"}),
            ):
                if not any(x["channel"] == gate and x["delta"] for x in contribs_b):
                    continue
                if not fire_gate(draws_b[gate], final_b[gate]):
                    if gate == "speak":
                        allowed_comm = ["silent"]
                    elif gate == "apply":
                        allowed_svc = [a for a in allowed_svc if a not in deny]
                    else:
                        allowed_comm = [a for a in allowed_comm if a not in deny]
        if payload.get("no_service"):
            allowed_svc = ["none"]
        eligible_actions[pid] = {
            "is_aware": is_aware,
            "allowed_comm": allowed_comm,
            "allowed_service": allowed_svc,
            "allowed_targets": sorted(
                {
                    "institution",
                    *out_adj.get(pid, []),
                    *(d["source_id"] for d in new_rc_by_person.get(pid, [])),
                }
            ),
            "new_receipt_ids": [d["receipt_id"] for d in new_rc_by_person.get(pid, [])],
            "has_docs": bool(prof.get("has_docs", True)),
            "has_assistance": bool(prof.get("has_assistance", False)),
        }
        bounds[pid] = {
            "base_bp": base_channel_probs(obs_b),
            "final_bp": final_b,
            "contributions": contribs_b,
            "clipped": clipped_b,
            "draws": draws_b,
            "obs": obs_b,
        }
        formal_decide_rows.append(
            {
                "row_id": pid,
                "obs": obs_b,
                "draws": draws_b,
                "service": svc,
            }
        )

    # Schedule independently of exposure. Unreached people receive no policy fields.
    model_tasks: List[Dict[str, Any]] = []
    if mode in ("hybrid", "formal_hybrid") and model_limit != 0:
        actual_limit = (
            len(all_ids) if model_limit < 0 else min(len(all_ids), model_limit)
        )
        picked_ids = _select_model_agents(
            all_ids,
            states,
            profiles_by_id,
            actual_limit,
            seed,
            next_round,
            explicit_model_ids,
        )
        for pid in picked_ids:
            prof = profiles_by_id[pid]
            st = states[pid]
            rc_list = new_rc_by_person.get(pid, [])
            seen = eligible_actions[pid]["is_aware"]
            model_tasks.append(
                {
                    "persona": resident_context(prof, st),
                    "state": st,
                    "neighbors": out_adj.get(pid, []),
                    "task_id": blake_id(
                        "mt", {"w": frame["world_id"], "r": next_round, "p": pid}
                    ),
                    "person_id": pid,
                    "round": next_round,
                    "role_brief": resident_context(prof, st)["role_brief"],
                    "own_state_brief": f"第 {next_round} 轮 · 当前状态={st['service_state']} · "
                    + ("已知晓" if seen else "未收到任何通知"),
                    "visible_receipts": [
                        {
                            "id": d["receipt_id"],
                            "sender": d["source_id"],
                            "source": d["source_label"],
                            "text": d["text"],
                            "round": d["round"],
                        }
                        for d in rc_list
                    ],
                    "allowed_comm": eligible_actions[pid]["allowed_comm"],
                    "allowed_service": eligible_actions[pid]["allowed_service"],
                    "allowed_targets": eligible_actions[pid]["allowed_targets"],
                    "policy_text": next(
                        (d["text"] for d in rc_list if d["source_id"] == "institution"),
                        "",
                    ),
                    "target_action": policy["target_action"] if seen else "",
                    "proposition": None,
                }
            )

    plan_body = {
        "world_id": frame["world_id"],
        "base_digest": frame["digest"],
        "next_round": next_round,
        "effective_capacity": effective_capacity,
        "effective_assistance": effective_assistance,
        "fix_docs_ids": sorted(fix_docs_ids),
        "deliveries_digest": sha256_digest([d["receipt_id"] for d in deliveries]),
        "locked_plan": locked_plan,
        "model_task_ids": [t["task_id"] for t in model_tasks],
    }
    plan_body.update(
        frame_hash=sha256_digest(frame),
        deliveries=deliveries,
        deferred=deferred_deliveries,
        actions=eligible_actions,
        bounds=bounds,
        tasks=model_tasks,
        deliver=formal_deliver_rows,
        decide=formal_decide_rows,
    )
    plan_id = blake_id("pl", plan_body)
    plan_digest = sha256_digest(plan_body)

    return {
        "request": {
            k: payload[k]
            for k in (
                "next_round",
                "effective_interventions",
                "model_limit",
                "model_person_ids",
                "fixture_initial_targets",
                "no_service",
            )
            if k in payload
        },
        "plan_id": plan_id,
        "plan_digest": plan_digest,
        "base_digest": frame["digest"],
        "next_round": next_round,
        "effective_capacity": effective_capacity,
        "effective_assistance": effective_assistance,
        "fix_docs_ids": sorted(fix_docs_ids),
        "deliveries": deliveries,
        "deferred_deliveries": deferred_deliveries,
        "eligible_actions": eligible_actions,
        "bounds": bounds,
        "model_tasks": model_tasks,
        "formal_inputs": {
            "schema": "fisherlab-formal-1",
            "plan_hash": plan_digest,
            "round": next_round,
            "deliver": {
                "schema": "fisherlab-formal-1",
                "plan_hash": plan_digest,
                "stage": "deliver",
                "round": next_round,
                "locked_plan": locked_plan,
                "rows": formal_deliver_rows,
            },
            "decide": {
                "schema": "fisherlab-formal-1",
                "plan_hash": plan_digest,
                "stage": "decide",
                "round": next_round,
                "locked_plan": locked_plan,
                "rows": formal_decide_rows,
            },
        },
        "warnings": [],
    }


def _choose_rule_decision(
    pid: str,
    prof: Dict[str, Any],
    st: Dict[str, Any],
    elig: Dict[str, Any],
    bound: Dict[str, Any],
    round_num: int,
    policy: Dict[str, Any],
    new_receipts: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Transparent deterministic rule policy sharing exact gates with formal/hybrid mode."""
    if not elig["is_aware"]:
        return {
            "communication": "silent",
            "text": "",
            "target_id": "",
            "service_action": "none",
            "evidence_ids": [],
            "reason_code": "unreached",
        }

    final_bp = bound["final_bp"]
    draws = bound["draws"]
    speak_ok = fire_gate(draws["speak"], final_bp["speak"])
    relay_ok = fire_gate(draws["relay"], final_bp["relay"])
    apply_ok = fire_gate(draws["apply"], final_bp["apply"])

    if "allowed" in bound:
        speak_ok, relay_ok, apply_ok = (
            bound["allowed"][k] for k in ("speak", "relay", "apply")
        )
    ev_ids = [d["receipt_id"] for d in new_receipts[:1]]
    svc_state = str(st.get("service_state", "none"))
    svc_action = "none"
    reason_parts: List[str] = []

    if svc_state == "completed":
        svc_action = "none"
        reason_parts.append("already_completed")
    elif svc_state == "applied":
        svc_action = "none"
        reason_parts.append("waiting_queue")
    elif svc_state == "blocked":
        if elig["has_docs"] and apply_ok:
            svc_action = "retry"
            reason_parts.append("docs_ready_retry")
        else:
            svc_action = "defer"
            reason_parts.append("still_blocked")
    else:
        if apply_ok:
            svc_action = "apply"
            reason_parts.append("apply_gate_passed")
        else:
            svc_action = "defer"
            reason_parts.append("apply_gate_held")

    comm = "silent"
    text = ""
    target = ""
    act_label = policy["target_action"]
    if speak_ok:
        if relay_ok and len(elig["allowed_targets"]) > 1:
            comm = "relay"
            text = f"听说关于“{act_label}”的新安排，大家可以留意通知细节。"
            target = ""
            reason_parts.append("relay_gate_passed")
        elif int(prof["verify_tendency"]) >= 5500 or not elig["has_docs"]:
            comm = "ask"
            text = f"关于“{act_label}”，需要哪些材料或现场窗口步骤？"
            target = "institution"
            reason_parts.append("verify_question")
        elif int(st.get("attitude_bp", 5000)) < 4000:
            comm = "challenge"
            text = f"担心“{act_label}”办理起来不太方便，建议说明替代办法。"
            target = "institution"
            reason_parts.append("low_attitude_challenge")
        else:
            comm = "explain"
            text = f"刚了解到“{act_label}”的安排，按要求准备即可办理。"
            target = "institution"
            reason_parts.append("explain_info")
    else:
        reason_parts.append("speak_gate_silent")

    # Select grounded wording from real constraints, service experience and inbox.
    k = rng_draw(0, pid, round_num, "phrasing", 0)
    concerns = []
    if prof["time_access"] < 4500:
        concerns += ["专门跑一趟我很难挤出时间。", "我平时不太能抽身，想知道要等多久。"]
    if prof["digital_access"] < 4500:
        concerns += ["我用手机办事不太熟练。", "要是只能在网上办，我恐怕得找人帮忙。"]
    if prof["cost_sensitivity"] > 5500:
        concerns += ["我想先把费用算清楚。", "对我来说，值不值这笔开销很重要。"]
    if prof["need"] > 6000:
        concerns += ["最近刚好用得上，我想早点办。", "这对我挺有用，我想试一次。"]
    if not concerns:
        concerns = [
            "我还在比较其他安排。",
            "我想再听听大家的实际经验。",
            "我不急着做决定。",
        ]
    concern = concerns[k % len(concerns)]
    experience = {
        "completed": "我已经办好了。",
        "blocked": "我上次卡在材料这一步了。",
        "applied": "我提交过申请，还在等结果。",
    }.get(svc_state, "")
    partner = next((d for d in new_receipts if d["channel"] == "social"), None)
    if speak_ok and partner and not relay_ok:
        comm, target, ev_ids = "reply", partner["source_id"], [partner["receipt_id"]]
        opposed = partner.get("stance_dir", 0) * (st["attitude_bp"] - 5000) < 0
        lead = (
            "这一点我有不同看法。"
            if opposed
            else "你问的也是我关心的。"
            if partner["kind"] == "ask"
            else "你办成了，我也想了解一下过程。"
            if partner.get("reported_completed")
            else ("我也有类似的顾虑。", "我这边的情况有些不同。", "我也在考虑这件事。")[
                k % 3
            ]
        )
        text = experience + lead + concern
        reason_parts.append("response")
    elif speak_ok:
        if comm == "relay":
            if new_receipts:
                src = new_receipts[0]
                text = (
                    experience
                    + (
                        "通知里写的是"
                        if src["source_id"] == "institution"
                        else "转给大家看看，" + src["source_label"] + "说"
                    )
                    + "「"
                    + src["text"][:84]
                    + "」"
                )
            else:
                comm = "explain"
                text = experience + concern
        elif comm == "ask":
            text = (
                experience
                + concern
                + (
                    "能当面咨询吗？"
                    if prof["digital_access"] < 4500
                    else (
                        "哪里能查到具体条件？",
                        "有人知道需要准备什么吗？",
                        "还有什么限制吗？",
                    )[k % 3]
                )
            )
        else:
            text = (
                experience
                + (
                    "我对这个安排还有疑虑。"
                    if comm == "challenge"
                    else "我支持试一试。"
                    if st["attitude_bp"] > 6000
                    else ""
                )
                + concern
            )
        target = ""
    thought = (
        experience
        + concern
        + ("先听一听，暂时不说了。" if not speak_ok else "想看看别人怎么回应。")
        + {
            "apply": "我打算先提交申请。",
            "retry": "我准备再试一次。",
            "defer": "这次先等等。",
        }.get(svc_action, "")
    )
    return {
        "private_reflection": thought,
        "communication": comm,
        "text": text,
        "target_id": target,
        "service_action": svc_action,
        "evidence_ids": ev_ids,
        "reason_code": "+".join(reason_parts)[:64],
    }


def fl_commit(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Verify plan & formal outputs, commit decisions, settle FIFO service queue, return delta + next_frame."""
    if not isinstance(payload, dict):
        raise bad_request("payload must be an object")
    frame = payload.get("frame")
    plan = payload.get("plan")
    if not isinstance(frame, dict) or not isinstance(plan, dict):
        raise bad_request("frame and plan are required")

    if plan.get("base_digest") != frame.get("digest"):
        raise WflError("PLAN_MISMATCH", "计划摘要与当前世界快照不一致，拒绝提交。")

    mode = str(frame["mode"])
    original = fl_prepare({**plan.get("request", {}), "frame": frame})
    if original != {"warnings": [], **plan}:
        raise WflError("PLAN_MISMATCH", "提交内容与重建计划不符。")
    formal_outputs = payload.get("formal_outputs")
    if formal_outputs is not None:
        raise WflError("INVALID_PROOF", "不接受调用方自填的核验结果。")
    if mode.startswith("formal_"):
        runner = formal_runner.get()
        if runner is None:
            raise WflError("FORMAL_UNAVAILABLE", "当前进程未接入受信任的 Lean 计算器。")
        formal_outputs = {}
        for stage in ("deliver", "decide"):
            result = runner(plan["formal_inputs"][stage])
            formal_outputs[stage] = result
            if stage == "deliver":
                actual = fl_prepare(
                    {**plan["request"], "frame": frame},
                    _delivery={row["row_id"]: row for row in result["rows"]},
                )
                if actual != original:
                    raise WflError("INVALID_PROOF", "实际投递与预演不一致。")
                plan = actual
        if (
            formal_outputs["deliver"]["manifest_hash"]
            != formal_outputs["decide"]["manifest_hash"]
        ):
            raise WflError("INVALID_PROOF", "同轮证据版本不一致。")
    validated_decisions: Dict[str, Dict[str, Any]] = dict(
        payload.get("validated_decisions") or {}
    )
    next_round = int(plan["next_round"])
    seed = int(frame["seed"])
    policy = dict(frame["policy"])
    effective_capacity = int(
        plan.get("effective_capacity", policy["capacity_per_round"])
    )
    effective_assistance = bool(
        plan.get("effective_assistance", policy.get("has_assistance", False))
    )
    fix_docs_ids = set(plan.get("fix_docs_ids") or [])
    locked_plan = list(frame.get("locked_plan") or [])
    profiles = list(frame["profiles"])
    profiles_by_id = {str(p["id"]): p for p in profiles}
    all_ids = sorted(profiles_by_id.keys())
    n = len(all_ids)
    deliveries = list(plan.get("deliveries") or [])
    eligible_actions = dict(plan.get("eligible_actions") or {})
    bounds = dict(plan.get("bounds") or {})

    # Strict Lean 4 verification gate for formal modes
    formal_decide_map: Dict[str, Dict[str, Any]] = {}
    if mode in ("formal_abm", "formal_hybrid"):
        if not isinstance(formal_outputs, dict):
            raise WflError("FORMAL_UNAVAILABLE", "正式模式必须提供 Lean 4 核验输出。")
        dec_out = formal_outputs.get("decide")
        if not isinstance(dec_out, dict):
            raise WflError("INVALID_PROOF", "缺少 decide 阶段的 Lean 4 输出。")
        if dec_out.get("plan_hash") != plan.get("plan_digest"):
            raise WflError(
                "PLAN_MISMATCH", "Lean 输出 plan_hash 与当前计划摘要不一致。"
            )
        if int(dec_out.get("round", -1)) != next_round:
            raise WflError("INVALID_PROOF", "Lean 输出轮次不匹配。")
        rows_out = dec_out.get("rows")
        if not isinstance(rows_out, list):
            raise WflError("INVALID_PROOF", "Lean 输出 rows 格式非法。")
        for row in rows_out:
            rid = str(row.get("row_id", ""))
            fbp = row.get("final_bp")
            if not isinstance(fbp, dict):
                raise WflError("INVALID_PROOF", f"Lean 行 {rid} 缺少 final_bp。")
            for ch in ("speak", "apply", "relay"):
                v = fbp.get(ch)
                if (
                    isinstance(v, bool)
                    or not isinstance(v, int)
                    or v < 0
                    or v > BPS_MAX
                ):
                    raise WflError("INVALID_PROOF", f"Lean 输出越界 {rid}.{ch}={v!r}")
            formal_decide_map[rid] = row
        if set(formal_decide_map.keys()) != set(all_ids):
            raise WflError("INVALID_PROOF", "Lean 输出居民 ID 集合与计划不一致。")

    # Shallow-copy mutable round state
    next_states: Dict[str, Dict[str, Any]] = {
        pid: dict(frame["states"][pid]) for pid in all_ids
    }
    next_queue: List[str] = list(frame.get("queue") or [])
    next_pending_msgs: List[Dict[str, Any]] = []
    next_recent_reports: List[Dict[str, Any]] = [
        r
        for r in (frame.get("recent_public_reports") or [])
        if int(r.get("round", -99)) >= next_round - 2
    ]

    # Step 1: Apply deliveries & mark newly aware residents
    new_rc_by_person: Dict[str, List[Dict[str, Any]]] = {}
    new_aware_n = 0
    round_events: List[Dict[str, Any]] = []
    seen_event_ids: Set[str] = set()
    for d in deliveries:
        rec_id = d["recipient_id"]
        if rec_id not in next_states:
            continue
        st = next_states[rec_id]
        if st.get("aware_at") is None:
            st["aware_at"] = next_round
            new_aware_n += 1
        st["receipt_count"] = int(st.get("receipt_count", 0)) + 1
        new_rc_by_person.setdefault(rec_id, []).append(d)
        if d["channel"] == "social":
            next_recent_reports.append(
                dict(
                    round=next_round,
                    person_id=d["source_id"],
                    recipient_id=rec_id,
                    stance_dir=d.get("stance_dir", 0),
                    reported_completed=d.get("reported_completed"),
                )
            )
        eid = str(d["event_id"])
        if eid not in seen_event_ids:
            seen_event_ids.add(eid)
            round_events.append(
                {
                    "event_id": eid,
                    "round": next_round,
                    "source_id": d["source_id"],
                    "source_label": d["source_label"],
                    "kind": d["kind"],
                    "text": d["text"],
                }
            )

    # Step 2: Settle existing FIFO service queue from PRIOR rounds (strictly before new round applications!)
    completed_this_round: List[str] = []
    blocked_this_round: List[str] = []
    remaining_queue: List[str] = []
    capacity_left = max(0, effective_capacity)
    capacity_saturated = False

    # Deterministic tie-break for same-round applicants
    queue_sorted = sorted(
        next_queue,
        key=lambda pid: (
            int(next_states[pid].get("applied_at") or next_round),
            rng_draw(seed, pid, next_round, "queue_tie", 0),
            pid,
        ),
    )
    service_receipts: List[Dict[str, Any]] = []
    for pid in queue_sorted:
        st = next_states[pid]
        if st.get("service_state") != "applied":
            continue
        has_docs = bool(profiles_by_id[pid].get("has_docs", True)) or (
            pid in fix_docs_ids
        )
        if not has_docs:
            st["service_state"] = "blocked"
            st["blocked_reason"] = "missing_docs"
            blocked_this_round.append(pid)
            service_receipts.append(
                {
                    "receipt_id": blake_id(
                        "rc-svc", {"r": next_round, "p": pid, "k": "blocked"}
                    ),
                    "event_id": f"svc-r{next_round:02d}-{pid}-blocked",
                    "round": next_round,
                    "source_id": "service_desk",
                    "source_label": "服务办理反馈",
                    "recipient_id": pid,
                    "channel": "service",
                    "kind": "service_blocked",
                    "text": f"办理“{policy['target_action']}”受阻：材料不齐，请补交后再试。",
                }
            )
            continue
        if capacity_left > 0:
            capacity_left -= 1
            st["service_state"] = "completed"
            st["completed_at"] = next_round
            st["blocked_reason"] = None
            completed_this_round.append(pid)
            service_receipts.append(
                {
                    "receipt_id": blake_id(
                        "rc-svc", {"r": next_round, "p": pid, "k": "done"}
                    ),
                    "event_id": f"svc-r{next_round:02d}-{pid}-done",
                    "round": next_round,
                    "source_id": "service_desk",
                    "source_label": "服务办理回执",
                    "recipient_id": pid,
                    "channel": "service",
                    "kind": "service_completed",
                    "text": f"已成功{policy['target_action']}。",
                }
            )
        else:
            capacity_saturated = True
            st["blocked_reason"] = "capacity_wait"
            remaining_queue.append(pid)

    # Step 3: Process each resident's decision in deterministic person_id order
    decisions_out: List[Dict[str, Any]] = []
    model_n = 0
    silent_model_n = 0
    rule_n = 0
    fallback_n = 0
    private_cards = {
        x["id"]: x.get("params", {})
        for x in locked_plan
        if x["id"] in ("polarization", "zealot") and x.get("enabled", True)
    }
    prob_clipped_any = False

    for pid in all_ids:
        prof = dict(profiles_by_id[pid])
        if effective_assistance:
            prof["has_assistance"] = True
        if pid in fix_docs_ids:
            prof["has_docs"] = True
        st = next_states[pid]
        before_snap = {
            "aware_at": st.get("aware_at"),
            "service_state": st.get("service_state"),
            "attitude_bp": st.get("attitude_bp"),
            "expressed_at": st.get("expressed_at"),
        }
        elig = eligible_actions[pid]
        bound = dict(bounds[pid])
        if pid in formal_decide_map:
            bound["allowed"] = formal_decide_map[pid]["allowed"]
            bound["final_bp"] = formal_decide_map[pid]["final_bp"]
            bound["contributions"] = formal_decide_map[pid].get(
                "contributions", bound["contributions"]
            )
        if bound.get("clipped"):
            prob_clipped_any = True

        # Determine source & validate proposal if provided
        raw_entry = validated_decisions.get(pid)
        source = "rule"
        chosen: Optional[Dict[str, Any]] = None
        if isinstance(raw_entry, dict):
            entry_source = str(raw_entry.get("source", "deepseek"))
            proposal = (
                raw_entry.get("decision") if "decision" in raw_entry else raw_entry
            )
            vis_ids = list(elig.get("new_receipt_ids") or [])
            ok_dec, dec_err = validate_model_decision(
                proposal,
                visible_receipt_ids=vis_ids,
                allowed_comm=elig["allowed_comm"],
                allowed_service=elig["allowed_service"],
                allowed_targets=elig["allowed_targets"],
            )
            if (
                ok_dec
                and ok_dec["communication"] == "reply"
                and not any(
                    d["source_id"] == ok_dec["target_id"]
                    and d["receipt_id"] in ok_dec["evidence_ids"]
                    for d in new_rc_by_person.get(pid, [])
                )
            ):
                ok_dec = None
            if ok_dec and "allowed" in bound:
                gates = bound["allowed"]
                if (
                    (ok_dec["communication"] != "silent" and not gates["speak"])
                    or (ok_dec["communication"] == "relay" and not gates["relay"])
                    or (
                        ok_dec["service_action"] in ("retry", "apply")
                        and not gates["apply"]
                    )
                ):
                    raise WflError("INVALID_PROOF", "提案不满足核验动作条件。")
            if ok_dec is not None:
                chosen = ok_dec
                source = entry_source
            else:
                fallback_n += 1
                source = "rule_fallback"

        if chosen is None:
            chosen = _choose_rule_decision(
                pid,
                prof,
                st,
                elig,
                bound,
                next_round,
                policy,
                new_rc_by_person.get(pid, []),
            )
            if plan["request"].get("no_service"):
                chosen["service_action"] = "none"
                if chosen["communication"] not in ("silent", "relay"):
                    chosen["text"] = (
                        "我对此持保留意见。"
                        if st["attitude_bp"] < 4000
                        else "我支持这个想法。"
                        if st["attitude_bp"] > 6000
                        else "我还想了解其他观点。"
                    )
                    chosen["communication"] = "explain"
                    chosen["target_id"] = ""
                chosen["private_reflection"] = (
                    "我在考虑自己听到的观点。"
                    if elig["is_aware"]
                    else "我还没有听说这件事。"
                )
            if source == "rule":
                rule_n += 1
        elif source in (
            "deepseek",
            "openai",
            "compatible",
            "qwen",
            "mock",
            "fixture_model",
        ):
            model_n += 1
            st["model_decision_count"] = int(st.get("model_decision_count", 0)) + 1
            if chosen["communication"] == "silent":
                silent_model_n += 1
        elif source == "rule_fallback":
            pass
        else:
            rule_n += 1

        # Apply service action (never allow unreached or already-completed to enter queue!)
        svc_act = chosen["service_action"]
        if elig["is_aware"] and st.get("service_state") != "completed":
            if svc_act == "apply" and st.get("service_state") == "none":
                st["service_state"] = "applied"
                st["applied_at"] = next_round
                st["blocked_reason"] = None
                remaining_queue.append(pid)
                service_receipts.append(
                    {
                        "receipt_id": blake_id(
                            "rc-svc", {"r": next_round, "p": pid, "k": "apply"}
                        ),
                        "event_id": f"svc-r{next_round:02d}-{pid}-apply",
                        "round": next_round,
                        "source_id": "service_desk",
                        "source_label": "申请登记",
                        "recipient_id": pid,
                        "channel": "service",
                        "kind": "service_applied",
                        "text": f"已提交“{policy['target_action']}”申请，等待名额处理。",
                    }
                )
            elif svc_act == "retry" and st.get("service_state") == "blocked":
                st["service_state"] = "applied"
                st["applied_at"] = next_round
                st["blocked_reason"] = None
                remaining_queue.append(pid)
                service_receipts.append(
                    {
                        "receipt_id": blake_id(
                            "rc-svc", {"r": next_round, "p": pid, "k": "retry"}
                        ),
                        "event_id": f"svc-r{next_round:02d}-{pid}-retry",
                        "round": next_round,
                        "source_id": "service_desk",
                        "source_label": "重新提交申请",
                        "recipient_id": pid,
                        "channel": "service",
                        "kind": "service_applied",
                        "text": f"已补交并重新提交“{policy['target_action']}”申请。",
                    }
                )

        # Apply communication action (strictly silent never emits message)
        comm = chosen["communication"]
        st["last_action"] = f"{comm}:{svc_act}"
        if elig["is_aware"] and comm != "silent":
            st["expressed_at"] = next_round
            if comm == "relay":
                st["relay_count"] = int(st.get("relay_count", 0)) + 1
            ev_id = f"ev-r{next_round:02d}-{pid}-{comm}"
            upstream_rc = (
                chosen["evidence_ids"][0]
                if chosen["evidence_ids"]
                else (elig["new_receipt_ids"][0] if elig["new_receipt_ids"] else None)
            )
            # A person's private attitude is never itself a public signal.
            statement = chosen["text"].split("「", 1)[0]
            stance_dir = (
                -1
                if comm == "challenge"
                or any(v in statement for v in ("不支持", "反对", "不赞成"))
                else 1
                if any(v in statement for v in ("我支持", "我赞成", "我同意"))
                else 0
            )
            st["last_stance_dir"] = stance_dir
            msg_obj = {
                "event_id": ev_id,
                "sender_id": pid,
                "round": next_round,
                "kind": comm,
                "text": chosen["text"],
                "target_id": chosen["target_id"],
                "upstream_receipt_id": upstream_rc,
                "institution_upstream": any(
                    x["receipt_id"] == upstream_rc and x["source_id"] == "institution"
                    for x in new_rc_by_person.get(pid, [])
                ),
                "stance_dir": stance_dir,
                "reported_completed": True
                if "我已经办好了" in chosen["text"][:10]
                and st.get("service_state") == "completed"
                else (False if "还没办好" in chosen["text"] else None),
                "force_deliver": bool(raw_entry.get("force_deliver", False))
                if isinstance(raw_entry, dict)
                and source in ("fixture_model", "mock")
                and not mode.startswith("formal_")
                else False,
            }
            next_pending_msgs.append(msg_obj)
            round_events.append(
                {
                    "event_id": ev_id,
                    "round": next_round,
                    "source_id": pid,
                    "source_label": prof["alias"],
                    "kind": comm,
                    "text": chosen["text"],
                    "target_id": chosen["target_id"],
                }
            )

        # Accumulate modest attitude drift strictly from received signals (no forced tier jumps!)
        if new_rc_by_person.get(pid):
            delta_att = 0
            for rc in new_rc_by_person[pid]:
                if rc.get("kind") in ("inst_broadcast", "inst_targeted"):
                    delta_att += 40 if int(prof["trust_bp"]) >= 5000 else -20
                elif rc.get("stance_dir", 0) != 0:
                    delta_att += int(rc["stance_dir"]) * mul_bp(
                        120, int(prof["peer_sensitivity"])
                    )
            st["attitude_bp"] = clip_bp(
                int(st["attitude_bp"]) + max(-300, min(300, delta_att))
            )

        private_input = None
        if private_cards:
            from .dynamics import evolve

            prior = before_snap["attitude_bp"]
            own = 1 if prior > 6000 else -1 if prior < 4000 else 0
            signs = [
                a["stance_dir"]
                for a in new_rc_by_person.get(pid, [])
                if a.get("channel") == "social" and a.get("stance_dir")
            ]
            same = signs.count(own)
            private_input = dict(
                prior=prior,
                trust=int(st["trust_bp"]),
                weight=private_cards["polarization"].get("w", 3000)
                if "polarization" in private_cards
                else 0,
                same=same,
                cross=len(signs) - same,
                base=st["attitude_bp"] - prior,
                fixed=bool(st.get("fixed_stance")),
            )
            moved = evolve(**private_input)
            bound["contributions"] = list(bound.get("contributions", [])) + [
                dict(
                    id=k,
                    channel="private",
                    delta=moved - st["attitude_bp"]
                    if (k == "zealot") == private_input["fixed"]
                    else 0,
                )
                for k in private_cards
            ]
            st["attitude_bp"] = moved
        after_snap = {
            "aware_at": st.get("aware_at"),
            "service_state": st.get("service_state"),
            "attitude_bp": st.get("attitude_bp"),
            "expressed_at": st.get("expressed_at"),
        }
        decisions_out.append(
            {
                "decision_id": blake_id(
                    "dec", {"r": next_round, "p": pid, "pl": plan["plan_id"]}
                ),
                "person_id": pid,
                "round": next_round,
                "available_actions": {
                    "comm": elig["allowed_comm"],
                    "service": elig["allowed_service"],
                },
                "chosen": chosen,
                "source": source,
                "reply_to": next(
                    (
                        d["event_id"]
                        for d in new_rc_by_person.get(pid, [])
                        if chosen["communication"] == "reply"
                        and d["source_id"] == chosen["target_id"]
                        and d["receipt_id"] in chosen["evidence_ids"]
                    ),
                    None,
                ),
                "gates": {
                    "base": bound["base_bp"],
                    "final": bound["final_bp"],
                    "draws": bound["draws"],
                }
                if locked_plan
                else {},
                "contributions": bound.get("contributions", []),
                "relevant_receipt_ids": chosen["evidence_ids"],
                "mechanism_refs": [c["id"] for c in bound.get("contributions", [])],
                "private_input": private_input,
                "before": before_snap,
                "after": after_snap,
                "constraint_codes": [elig["is_aware"] and "aware" or "unreached"]
                + ([st["blocked_reason"]] if st.get("blocked_reason") else []),
                "draw_ref": f"{seed}:{pid}:{next_round}",
                "outcome": st.get("service_state"),
            }
        )

    # Add service receipts to receipt stream
    all_round_receipts = deliveries + service_receipts
    for srec in service_receipts:
        if srec["recipient_id"] in next_states:
            next_states[srec["recipient_id"]]["receipt_count"] = (
                int(next_states[srec["recipient_id"]].get("receipt_count", 0)) + 1
            )

    # Step 4: Build delta, metrics, digest, next_frame
    state_diffs: Dict[str, Dict[str, Any]] = {}
    prev_states = frame["states"]
    for pid in all_ids:
        if next_states[pid] != prev_states[pid]:
            state_diffs[pid] = {
                k: v
                for k, v in next_states[pid].items()
                if prev_states[pid].get(k) != v
            }

    metrics = _compute_metrics(
        next_states,
        round_num=next_round,
        n=n,
        new_aware_n=new_aware_n,
        new_completed_n=len(completed_this_round),
        model_n=model_n,
        silent_model_n=silent_model_n,
        rule_n=rule_n,
        fallback_n=fallback_n,
        capacity_saturated=capacity_saturated,
        prob_clipped=prob_clipped_any,
    )
    next_digest = _frame_digest(
        next_round,
        next_states,
        remaining_queue,
        _compact_receipt_digest(next_pending_msgs),
        frame["policy_digest"],
    )

    next_frame = {
        **frame,
        "round": next_round,
        "states": next_states,
        "queue": remaining_queue,
        "pending_messages": next_pending_msgs,
        "recent_public_reports": next_recent_reports,
        "receipt_log_tail": (
            list(frame.get("receipt_log_tail") or [])
            + [
                {
                    k: d[k]
                    for k in (
                        "receipt_id",
                        "event_id",
                        "round",
                        "source_id",
                        "recipient_id",
                        "channel",
                        "kind",
                    )
                }
                for d in deliveries
            ]
        )[-2000:],
        "metrics": metrics,
        "digest": next_digest,
    }

    delta = {
        "round": next_round,
        "base_digest": frame["digest"],
        "next_digest": next_digest,
        "plan_id": plan["plan_id"],
        "state_diffs": state_diffs,
        "recent_public_reports": next_recent_reports,
        "receipt_log_tail": next_frame["receipt_log_tail"],
        "queue": remaining_queue,
        "pending_messages": next_pending_msgs,
        "completed_this_round": completed_this_round,
        "blocked_this_round": blocked_this_round,
        "deferred_deliveries": list(plan.get("deferred_deliveries") or []),
    }

    return {
        "delta": delta,
        "events": round_events,
        "receipts": all_round_receipts,
        "decisions": decisions_out,
        "metrics": metrics,
        "next_digest": next_digest,
        "next_frame": next_frame,
        **({"proofs": formal_outputs} if formal_outputs else {}),
        "task_usage": {
            "model_n": model_n,
            "silent_model_n": silent_model_n,
            "rule_n": rule_n,
            "fallback_n": fallback_n,
            "delivered_n": len(deliveries),
            "service_receipts_n": len(service_receipts),
            "deferred_n": len(plan.get("deferred_deliveries") or []),
        },
        "warnings": [],
    }


def _display_status(st: Dict[str, Any]) -> str:
    if st.get("aware_at") is None:
        return "unreached"
    svc = st.get("service_state", "none")
    if svc in ("applied", "blocked", "completed"):
        return svc
    return "aware"


def _matches_filter(st: Dict[str, Any], flt: str) -> bool:
    if flt == "all":
        return True
    if flt == "unreached":
        return st.get("aware_at") is None
    if flt == "aware_silent":
        return st.get("aware_at") is not None and st.get("expressed_at") is None
    if flt == "applied":
        return st.get("service_state") == "applied"
    if flt == "blocked":
        return st.get("service_state") == "blocked"
    if flt == "completed":
        return st.get("service_state") == "completed"
    return True


def fl_graph(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Bounded graph projection (`<=150` nodes, `<=300` edges) supporting 1000-agent community aggregation."""
    if not isinstance(payload, dict):
        raise bad_request("payload must be an object")
    frame = payload.get("frame")
    if not isinstance(frame, dict):
        raise bad_request("frame is required")

    delivery_slice: List[Dict[str, Any]] = list(payload.get("delivery_slice") or [])
    group_id = payload.get("group_id")
    person_id = payload.get("person_id")
    scope = require_enum(str(payload.get("scope", "round")), "scope", GRAPH_SCOPES)
    flt = require_enum(str(payload.get("filter", "all")), "filter", GRAPH_FILTERS)
    cursor_raw = payload.get("cursor")
    offset = require_int(int(cursor_raw) if cursor_raw is not None else 0, "cursor", 0)
    page_size = min(
        MAX_GRAPH_NODES, max(1, int(payload.get("page_size", MAX_GRAPH_NODES)))
    )

    profiles = list(frame["profiles"])
    profiles_by_id = {str(p["id"]): p for p in profiles}
    states = frame["states"]
    layout: Dict[str, Any] = frame["network"]["layout"]
    round_num = int(frame["round"])

    # Filter deliveries strictly by scope (never fabricate edges!)
    if scope == "round":
        active_d = [
            d
            for d in delivery_slice
            if int(d.get("round", -1)) == round_num and d.get("channel") != "service"
        ]
    elif scope == "person" and person_id:
        active_d = [
            d
            for d in delivery_slice
            if d.get("channel") != "service"
            and (d.get("recipient_id") == person_id or d.get("source_id") == person_id)
            and int(d.get("round", -1)) <= round_num
        ]
    else:
        active_d = [
            d
            for d in delivery_slice
            if d.get("channel") != "service" and int(d.get("round", -1)) <= round_num
        ]

    total_n = len(profiles)
    # Community aggregation mode for N > 150 when neither group_id nor person_id is zoomed in
    if total_n > MAX_GRAPH_NODES and not group_id and not person_id:
        comm_stats: Dict[str, Dict[str, Any]] = {}
        for p in profiles:
            cid = str(p["community_id"])
            st = states[str(p["id"])]
            entry = comm_stats.setdefault(
                cid,
                {
                    "id": cid,
                    "label": f"社区 {cid.lstrip('c') or cid}",
                    "kind": "community",
                    "size": 0,
                    "aware_n": 0,
                    "completed_n": 0,
                    "pending_n": 0,
                    "silent_n": 0,
                    "xs": [],
                    "ys": [],
                },
            )
            entry["size"] += 1
            if st.get("aware_at") is not None:
                entry["aware_n"] += 1
                if st.get("expressed_at") is None:
                    entry["silent_n"] += 1
            if st.get("service_state") == "completed":
                entry["completed_n"] += 1
            elif st.get("service_state") in ("applied", "blocked"):
                entry["pending_n"] += 1
            xy = layout.get(str(p["id"]), [404.0, 220.0])
            entry["xs"].append(float(xy[0]))
            entry["ys"].append(float(xy[1]))

        nodes_out: List[Dict[str, Any]] = []
        for cid, info in sorted(comm_stats.items()):
            sz = max(1, info["size"])
            nodes_out.append(
                {
                    "id": cid,
                    "label": info["label"],
                    "kind": "community",
                    "size": info["size"],
                    "aware_n": info["aware_n"],
                    "completed_n": info["completed_n"],
                    "pending_n": info["pending_n"],
                    "silent_n": info["silent_n"],
                    "aware_rate_bp": share_bp(info["aware_n"], sz) or 0,
                    "completed_rate_bp": share_bp(info["completed_n"], sz) or 0,
                    "x": round(sum(info["xs"]) / sz, 1),
                    "y": round(sum(info["ys"]) / sz, 1),
                }
            )

        # Aggregate edges between institution/communities
        agg_edges: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for d in active_d:
            src_raw = str(d.get("source_id", "institution"))
            dst_raw = str(d.get("recipient_id", ""))
            src_g = (
                "institution"
                if src_raw == "institution"
                else str(profiles_by_id.get(src_raw, {}).get("community_id", src_raw))
            )
            dst_g = str(profiles_by_id.get(dst_raw, {}).get("community_id", dst_raw))
            if not dst_g or (src_g == dst_g and len(active_d) > 300):
                continue
            key = (src_g, dst_g)
            e = agg_edges.setdefault(
                key,
                {
                    "source": src_g,
                    "target": dst_g,
                    "count": 0,
                    "round": round_num,
                    "channel": str(d.get("channel", "")),
                    "event_ids": [],
                },
            )
            e["count"] += 1
            eid = str(d.get("event_id", ""))
            if eid and len(e["event_ids"]) < 5 and eid not in e["event_ids"]:
                e["event_ids"].append(eid)

        edges_sorted = sorted(
            agg_edges.values(), key=lambda x: (-x["count"], x["source"], x["target"])
        )[:MAX_GRAPH_EDGES]
        return {
            "mode": "community",
            "round": round_num,
            "scope": scope,
            "nodes": nodes_out,
            "edges": edges_sorted,
            "totals": {
                "total_agents": total_n,
                "shown_nodes": len(nodes_out),
                "total_edges": len(agg_edges),
                "shown_edges": len(edges_sorted),
            },
            "next_cursor": None,
            "truncated": len(agg_edges) > len(edges_sorted),
        }

    # Individual node mode (full graph for N<=150, group zoom, or 1-hop person zoom)
    if person_id and person_id in profiles_by_id:
        in_set = set(frame["network"]["in_adj"].get(person_id) or [])
        out_set = set(frame["network"]["out_adj"].get(person_id) or [])
        cand_ids = sorted({person_id} | in_set | out_set)
    elif group_id:
        cand_ids = sorted(
            str(p["id"]) for p in profiles if str(p["community_id"]) == str(group_id)
        )
    else:
        cand_ids = sorted(str(p["id"]) for p in profiles)

    cand_ids = [pid for pid in cand_ids if _matches_filter(states[pid], flt)]
    total_matched = len(cand_ids)
    page_ids = cand_ids[offset : offset + page_size]
    shown_set = set(page_ids)

    nodes_out = []
    for pid in page_ids:
        p = profiles_by_id[pid]
        st = states[pid]
        xy = layout.get(pid, [404.0, 220.0])
        nodes_out.append(
            {
                "id": pid,
                "label": p["alias"],
                "kind": "person",
                "community_id": p["community_id"],
                "status": _display_status(st),
                "aware_at": st.get("aware_at"),
                "service_state": st.get("service_state", "none"),
                "blocked_reason": st.get("blocked_reason"),
                "is_silent": st.get("aware_at") is not None
                and st.get("expressed_at") is None,
                "x": float(xy[0]),
                "y": float(xy[1]),
            }
        )

    # Merge duplicate (source, target) delivery edges strictly for visible targets
    edge_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for d in active_d:
        src = str(d.get("source_id", "institution"))
        dst = str(d.get("recipient_id", ""))
        if dst not in shown_set:
            continue
        if src != "institution" and src not in shown_set:
            continue
        key = (src, dst)
        e = edge_map.setdefault(
            key,
            {
                "source": src,
                "target": dst,
                "count": 0,
                "round": int(d.get("round", round_num)),
                "channel": str(d.get("channel", "")),
                "event_ids": [],
            },
        )
        e["count"] += 1
        eid = str(d.get("event_id", ""))
        if eid and len(e["event_ids"]) < 5 and eid not in e["event_ids"]:
            e["event_ids"].append(eid)

    edges_sorted = sorted(
        edge_map.values(), key=lambda x: (-x["round"], x["source"], x["target"])
    )[:MAX_GRAPH_EDGES]
    next_cursor = offset + page_size if offset + page_size < total_matched else None
    return {
        "mode": "person",
        "round": round_num,
        "scope": scope,
        "group_id": group_id,
        "person_id": person_id,
        "nodes": nodes_out,
        "edges": edges_sorted,
        "totals": {
            "total_agents": total_n,
            "matched_agents": total_matched,
            "shown_nodes": len(nodes_out),
            "total_edges": len(edge_map),
            "shown_edges": len(edges_sorted),
        },
        "next_cursor": next_cursor,
        "truncated": next_cursor is not None or len(edge_map) > len(edges_sorted),
    }
