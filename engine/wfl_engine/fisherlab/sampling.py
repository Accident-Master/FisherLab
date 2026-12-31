"""Reproducible survey sampling (`srs`, `stratified`, `active`, `census`, `public`).

Enforces FisherLab V3 §6.2:
- Stratified proportional allocation uses largest remainder with deterministic tie-break
  and guarantees non-empty strata get >= 1 slot when sample size allows.
- Stratified equal allocation redistributes overflow from small strata deterministically.
- Convenience (`active`) and `public` comparisons carry NO inclusion probabilities and
  disable population design inference / confidence intervals.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..domain import WflError, bad_request, out_of_range
from .contracts import (
    deterministic_shuffle,
    require_enum,
    require_int,
    sha256_digest,
)

SAMPLING_METHODS = ("srs", "stratified", "active", "census", "public")
STRAT_ALLOCATIONS = ("proportional", "equal")
TARGET_SCOPES = ("all", "aware", "completed", "not_completed", "community")


def _filter_frame_ids(
    profiles: Sequence[Dict[str, Any]],
    states: Dict[str, Dict[str, Any]],
    *,
    scope: str = "all",
    community_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    scope = require_enum(scope, "survey_design.target_scope", TARGET_SCOPES)
    out: List[Dict[str, Any]] = []
    for p in sorted(profiles, key=lambda x: str(x["id"])):
        pid = str(p["id"])
        st = states.get(pid, {})
        if scope == "aware" and st.get("aware_at") is None:
            continue
        if scope == "completed" and st.get("service_state") != "completed":
            continue
        if scope == "not_completed" and st.get("service_state") == "completed":
            continue
        if scope == "community" and str(p.get("community_id")) != str(community_id or ""):
            continue
        out.append(p)
    return out


def allocate_proportional(strata_sizes: Dict[str, int], target_n: int) -> Tuple[Dict[str, int], List[str]]:
    """Largest-remainder allocation with non-empty guarantee when `target_n >= len(non_empty)`."""
    warnings: List[str] = []
    keys = sorted(k for k, sz in strata_sizes.items() if sz > 0)
    total_N = sum(strata_sizes[k] for k in keys)
    if total_N == 0 or target_n <= 0:
        return {k: 0 for k in sorted(strata_sizes)}, warnings

    alloc: Dict[str, int] = {k: 0 for k in sorted(strata_sizes)}
    if target_n >= total_N:
        for k in keys:
            alloc[k] = strata_sizes[k]
        return alloc, warnings

    if target_n < len(keys):
        warnings.append(f"样本量 n={target_n} 小于非空层数 {len(keys)}，部分层无法分配名额；建议提高 n。")

    exact = {k: (strata_sizes[k] * target_n) / total_N for k in keys}
    remainders: List[Tuple[float, str]] = []
    assigned = 0
    for k in keys:
        base = int(exact[k])
        if target_n >= len(keys) and base == 0:
            base = 1
        base = min(base, strata_sizes[k])
        alloc[k] = base
        assigned += base
        remainders.append((exact[k] - int(exact[k]), k))

    # If non-empty floor exceeded target_n, trim from strata with largest allocation > 1 & smallest remainder
    while assigned > target_n:
        candidates = sorted(
            [k for k in keys if alloc[k] > 1],
            key=lambda k: (exact[k] - alloc[k], k),
        )
        if not candidates:
            break
        alloc[candidates[0]] -= 1
        assigned -= 1

    # Distribute remaining seats by largest remainder, tie-break by fixed stratum ID
    rem_sorted = sorted(remainders, key=lambda x: (-x[0], x[1]))
    while assigned < target_n:
        progressed = False
        for _, k in rem_sorted:
            if alloc[k] < strata_sizes[k]:
                alloc[k] += 1
                assigned += 1
                progressed = True
                if assigned >= target_n:
                    break
        if not progressed:
            break
    return alloc, warnings


def allocate_equal(strata_sizes: Dict[str, int], target_n: int) -> Tuple[Dict[str, int], List[str]]:
    """Equal allocation across non-empty strata with deterministic overflow redistribution."""
    warnings: List[str] = []
    keys = sorted(k for k, sz in strata_sizes.items() if sz > 0)
    total_N = sum(strata_sizes[k] for k in keys)
    alloc: Dict[str, int] = {k: 0 for k in sorted(strata_sizes)}
    if total_N == 0 or target_n <= 0:
        return alloc, warnings
    if target_n >= total_N:
        for k in keys:
            alloc[k] = strata_sizes[k]
        return alloc, warnings

    remaining = target_n
    active = list(keys)
    while remaining > 0 and active:
        share = max(1, remaining // len(active))
        next_active: List[str] = []
        moved = False
        for k in active:
            if remaining <= 0:
                break
            room = strata_sizes[k] - alloc[k]
            take = min(share, room, remaining)
            if take > 0:
                alloc[k] += take
                remaining -= take
                moved = True
            if alloc[k] < strata_sizes[k]:
                next_active.append(k)
        if not moved:
            break
        if remaining > 0 and remaining < len(next_active):
            for k in sorted(next_active)[:remaining]:
                alloc[k] += 1
                remaining -= 1
            break
        active = next_active
    if any(alloc[k] == strata_sizes[k] and strata_sizes[k] < target_n // max(1, len(keys)) for k in keys):
        warnings.append("部分小层人数不足，溢出名额已按固定层序重分配至其余层。")
    return alloc, warnings


def fl_sample(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Execute `fl_sample` against a frozen frame and return reproducible sample manifest."""
    if not isinstance(payload, dict):
        raise bad_request("payload must be an object")
    frame = payload.get("frozen_frame")
    design = payload.get("survey_design")
    if not isinstance(frame, dict) or not isinstance(design, dict):
        raise bad_request("frozen_frame and survey_design are required")

    seed = require_int(payload.get("seed", design.get("seed", 42)), "seed", 0)
    method = require_enum(str(design.get("method", "srs")), "survey_design.method", SAMPLING_METHODS)
    scope = require_enum(str(design.get("target_scope", "all")), "survey_design.target_scope", TARGET_SCOPES)
    comm_filter = design.get("community_id")
    strata_field = str(design.get("strata_field", "community_id"))
    if strata_field not in ("community_id", "channel_pref"):
        raise bad_request(f"unsupported strata_field {strata_field!r}; allowed: community_id, channel_pref")
    allocation = require_enum(str(design.get("allocation", "proportional")), "survey_design.allocation", STRAT_ALLOCATIONS)

    profiles: List[Dict[str, Any]] = list(frame.get("profiles") or [])
    states: Dict[str, Dict[str, Any]] = dict(frame.get("states") or {})
    round_num = int(frame.get("round", 0))

    target_profiles = _filter_frame_ids(profiles, states, scope=scope, community_id=comm_filter)
    frame_n = len(target_profiles)
    warnings: List[str] = []

    if scope != "all":
        warnings.append(f"目标总体已限定为 {scope}（N={frame_n}），严禁将本调查结果称为“全体居民”。")

    if frame_n == 0:
        return {
            "frame_n": 0,
            "target_scope": scope,
            "method": method,
            "round": round_num,
            "strata": {},
            "invited": [],
            "inclusion_probabilities": {},
            "design_inference_allowed": False,
            "warnings": warnings + ["目标总体为空，无受访者可抽样。"],
            "manifest_hash": sha256_digest({"empty": True, "scope": scope, "round": round_num}),
        }

    if method == "census":
        target_n = frame_n
    elif method == "public":
        # Public expression comparison uses all speakers in target frame
        target_n = frame_n
    else:
        raw_n = design.get("n", min(100, frame_n))
        target_n = require_int(raw_n, "survey_design.n", 1)
        if target_n > frame_n:
            raise out_of_range(f"sample size n={target_n} exceeds frame size N={frame_n}")
        if target_n == frame_n:
            warnings.append("样本量等于总体规模（n=N），本次抽样等价于普查。")

    # Build strata map
    strata_members: Dict[str, List[str]] = {}
    for p in target_profiles:
        key = str(p.get(strata_field, "default"))
        strata_members.setdefault(key, []).append(str(p["id"]))
    for k in strata_members:
        strata_members[k].sort()
    strata_sizes = {k: len(v) for k, v in sorted(strata_members.items())}

    invited: List[str] = []
    incl_probs: Dict[str, Optional[float]] = {}
    strata_report: Dict[str, Dict[str, Any]] = {}
    design_inference_allowed = True

    if method == "census":
        invited = deterministic_shuffle([str(p["id"]) for p in target_profiles], seed, "sample_census", round_num)
        incl_probs = {pid: 1.0 for pid in invited}
        for k, members in sorted(strata_members.items()):
            strata_report[k] = {"N_h": len(members), "n_h": len(members), "prob": 1.0}

    elif method == "srs":
        order = deterministic_shuffle([str(p["id"]) for p in target_profiles], seed, "sample_srs", round_num)
        invited = order[:target_n]
        prob = target_n / frame_n
        incl_probs = {pid: round(prob, 8) for pid in invited}
        inv_set = set(invited)
        for k, members in sorted(strata_members.items()):
            strata_report[k] = {
                "N_h": len(members),
                "n_h": sum(1 for m in members if m in inv_set),
                "prob": round(prob, 8),
            }

    elif method == "stratified":
        # Allow explicit custom_strata_n override for deterministic textbook tests (e.g. 80/20 draw 10/10)
        custom_n = design.get("custom_strata_n")
        if isinstance(custom_n, dict) and custom_n:
            alloc = {}
            for k in sorted(strata_sizes):
                req_k = require_int(custom_n.get(k, 0), f"custom_strata_n.{k}", 0, strata_sizes[k])
                alloc[k] = req_k
            if sum(alloc.values()) == 0:
                raise bad_request("custom_strata_n allocates zero respondents")
        elif allocation == "proportional":
            alloc, w_list = allocate_proportional(strata_sizes, target_n)
            warnings.extend(w_list)
        else:
            alloc, w_list = allocate_equal(strata_sizes, target_n)
            warnings.extend(w_list)

        for k in sorted(strata_members):
            members = strata_members[k]
            n_h = alloc.get(k, 0)
            shuffled = deterministic_shuffle(members, seed, f"sample_strat_{k}", round_num)
            picked = shuffled[:n_h]
            prob_h = (n_h / len(members)) if len(members) > 0 and n_h > 0 else 0.0
            for pid in picked:
                invited.append(pid)
                incl_probs[pid] = round(prob_h, 8) if n_h > 0 else None
            strata_report[k] = {"N_h": len(members), "n_h": n_h, "prob": round(prob_h, 8) if n_h > 0 else None}
        # Re-shuffle final invite dispatch queue deterministically
        invited = deterministic_shuffle(invited, seed, "sample_queue_order", round_num)

    elif method == "active":
        design_inference_allowed = False
        warnings.append("活跃便利样本无设计入选概率，禁用总体推断与设计置信区间。")
        # Rank strictly by observable expression activity (spoke first, then relay count, deterministic tie)
        ranked = sorted(
            [str(p["id"]) for p in target_profiles],
            key=lambda pid: (
                0 if states.get(pid, {}).get("expressed_at") is not None else 1,
                -int(states.get(pid, {}).get("relay_count", 0)),
                -int(states.get(pid, {}).get("receipt_count", 0)),
                deterministic_shuffle([pid], seed, "active_tie", round_num)[0],
                pid,
            ),
        )
        invited = ranked[:target_n]
        incl_probs = {pid: None for pid in invited}
        inv_set = set(invited)
        for k, members in sorted(strata_members.items()):
            strata_report[k] = {"N_h": len(members), "n_h": sum(1 for m in members if m in inv_set), "prob": None}

    else:  # public baseline comparison
        design_inference_allowed = False
        warnings.append("公开表达对照仅覆盖公开发言者，不能直接代表全体居民（须区分按条数与按发言者最后一次态度）。")
        speakers = [str(p["id"]) for p in target_profiles if states.get(str(p["id"]), {}).get("expressed_at") is not None]
        invited = sorted(speakers)
        incl_probs = {pid: None for pid in invited}
        inv_set = set(invited)
        for k, members in sorted(strata_members.items()):
            strata_report[k] = {"N_h": len(members), "n_h": sum(1 for m in members if m in inv_set), "prob": None}

    manifest_hash = sha256_digest({
        "frame_n": frame_n,
        "scope": scope,
        "method": method,
        "allocation": allocation,
        "seed": seed,
        "round": round_num,
        "invited": invited,
        "strata": strata_report,
    })

    silent_n = sum(1 for p in target_profiles if states.get(str(p["id"]), {}).get("expressed_at") is None)
    aware_n = sum(1 for p in target_profiles if states.get(str(p["id"]), {}).get("aware_at") is not None)

    return {
        "frame_n": frame_n,
        "aware_n": aware_n,
        "silent_n": silent_n,
        "target_scope": scope,
        "community_id": comm_filter,
        "strata_field": strata_field,
        "allocation": allocation,
        "method": method,
        "seed": seed,
        "round": round_num,
        "strata": strata_report,
        "invited": invited,
        "inclusion_probabilities": incl_probs,
        "design_inference_allowed": design_inference_allowed,
        "snapshot_digest": frame.get("digest"),
        "manifest_hash": manifest_hash,
        "warnings": warnings,
    }
