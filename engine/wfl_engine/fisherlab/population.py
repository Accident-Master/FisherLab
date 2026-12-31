"""Reproducible synthetic population generator (2..1000) with unique behavior fingerprints."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence, Tuple

from ..domain import WflError
from .contracts import (
    ACTION_PREFS,
    BPS_MAX,
    CHANNEL_PREFS,
    MAX_AGENTS,
    MIN_AGENTS,
    deterministic_shuffle,
    require_bps,
    require_int,
    rng_draw,
    rng_int,
    sha256_digest,
)

BEHAVIOR_DIMS: Tuple[str, ...] = (
    "need",
    "time_access",
    "cost_sensitivity",
    "trust_bp",
    "digital_access",
    "verify_tendency",
    "expression_threshold",
    "peer_sensitivity",
)

DIM_LABELS_ZH: Dict[str, str] = {
    "need": "政策需要",
    "time_access": "可支配时间",
    "cost_sensitivity": "成本敏感度",
    "trust_bp": "初始信任",
    "digital_access": "数字便利度",
    "verify_tendency": "求证倾向",
    "expression_threshold": "表达阈值",
    "peer_sensitivity": "同伴敏感度",
}

CHANNEL_PREF_LABELS_ZH = {
    "online": "偏好线上渠道",
    "desk": "偏好服务台",
    "community": "依赖社区转告",
    "mixed": "多渠道混合",
}

ACTION_PREF_LABELS_ZH = {
    "direct": "符合条件即申请",
    "wait_and_see": "偏好先观望",
    "consult_first": "偏好先询问核实",
    "cautious": "对变动较谨慎",
}


def semantic_fingerprint(profile: Dict[str, Any]) -> Tuple[Any, ...]:
    """Behavior-only semantic fingerprint (excludes ID, alias, random salt, exact low bits)."""
    buckets = tuple(min(9, int(profile[d]) // 1000) for d in BEHAVIOR_DIMS)
    return buckets + (str(profile["channel_pref"]), str(profile["action_pref"]))


def _stratified_uniform_values(n: int, seed: int, dim: str) -> List[int]:
    """Stratified uniform draws across [0, 10000] independently shuffled by seed+dim."""
    vals: List[int] = []
    for i in range(n):
        lo = (i * BPS_MAX) // n
        hi = ((i + 1) * BPS_MAX) // n
        span = max(1, hi - lo)
        offset = rng_int(seed, f"pop_dim_{dim}", f"slot-{i:04d}", 0, span)
        v = min(BPS_MAX, lo + offset)
        vals.append(v)
    order = deterministic_shuffle([f"{i:04d}" for i in range(n)], seed, f"pop_shuf_{dim}", 0)
    return [vals[int(idx)] for idx in order]


def _pick_categorical(seed: int, pid: str, purpose: str, options: Sequence[str], weights: Sequence[int]) -> str:
    total = sum(weights)
    u = rng_int(seed, purpose, pid, 0, total)
    acc = 0
    for opt, w in zip(options, weights):
        acc += w
        if u < acc:
            return opt
    return options[-1]


def build_role_summary(profile: Dict[str, Any]) -> str:
    """Assemble role constraint brief from 2 realistic constraints + 1 preference."""
    constraints: List[Tuple[int, str]] = [
        (abs(int(profile["time_access"]) - 5000), "时间较紧张" if int(profile["time_access"]) < 4000 else "时间相对充裕"),
        (abs(int(profile["digital_access"]) - 5000), "线上操作不便" if int(profile["digital_access"]) < 4000 else "习惯线上办理"),
        (abs(int(profile["cost_sensitivity"]) - 5000), "对手续负担较敏感" if int(profile["cost_sensitivity"]) >= 6500 else "能接受一般手续"),
        (abs(int(profile["need"]) - 5000), "对该事项需求较强" if int(profile["need"]) >= 6500 else "目前需求一般"),
    ]
    constraints.sort(key=lambda x: -x[0])
    c1, c2 = constraints[0][1], constraints[1][1]
    pref = f"{CHANNEL_PREF_LABELS_ZH[profile['channel_pref']]}、{ACTION_PREF_LABELS_ZH[profile['action_pref']]}"
    return f"{c1}，{c2}；{pref}。"


def generate_population(
    n: int,
    seed: int,
    *,
    communities: int = 3,
    doc_barrier_bp: int = 1500,
    has_assistance: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Generate N heterogeneous residents with guaranteed unique semantic fingerprints."""
    n = require_int(n, "population.n", MIN_AGENTS, MAX_AGENTS)
    seed = require_int(seed, "seed", 0)
    communities = require_int(communities, "population.communities", 1, min(12, n))
    doc_barrier_bp = require_bps(doc_barrier_bp, "policy.doc_barrier_bp")

    dim_arrays = {d: _stratified_uniform_values(n, seed, d) for d in BEHAVIOR_DIMS}
    # Balanced community assignment with deterministic shuffle
    raw_comms = [f"c{i % communities}" for i in range(n)]
    comm_order = deterministic_shuffle([f"{i:04d}" for i in range(n)], seed, "pop_comm", 0)
    comm_assign = [raw_comms[int(idx)] for idx in comm_order]

    seen_fps: set = set()
    profiles: List[Dict[str, Any]] = []
    resamples = 0

    for i in range(n):
        pid = f"R{i + 1:04d}" if n >= 1000 or n > 999 else f"R{i + 1:03d}"
        if n == 1000:
            pid = f"R{i + 1:04d}"
        family = "林周徐吴王罗李程蒋陈沈路郑许顾宋叶苏张唐郭杨方赵田袁江董黄杜池夏金韩孔谢何胡高冯朱"
        given = "知夏 南星 雨桐 嘉宁 晓川 明哲 青禾 一舟 子墨 嘉树 云舒 宁远 乐平 晨曦 向阳 小满 星野 清和 羽安 思齐 安然 海燕 景文 书言 之遥 若溪 子航 凯文 志远 文静 梓萱 建明 春晓 长青 瑞雪 秋实".split()
        k = (i * 197 + seed) % (len(family)*len(given))
        alias = family[k % len(family)] + given[k//len(family)]
        cand: Dict[str, Any] = {
            "id": pid,
            "alias": alias,
            "community_id": comm_assign[i],
            "channel_pref": _pick_categorical(seed, pid, "pop_chan", CHANNEL_PREFS, (35, 25, 20, 20)),
            "action_pref": _pick_categorical(seed, pid, "pop_act", ACTION_PREFS, (30, 30, 20, 20)),
        }
        for d in BEHAVIOR_DIMS:
            cand[d] = int(dim_arrays[d][i])

        fp = semantic_fingerprint(cand)
        attempt = 0
        while fp in seen_fps:
            attempt += 1
            resamples += 1
            if attempt > 100:
                raise WflError(
                    "INTERNAL",
                    f"failed to generate unique behavior fingerprint for {pid} after 100 resamples",
                )
            sub_seed = seed + attempt * 7919
            for d in BEHAVIOR_DIMS:
                cand[d] = rng_draw(sub_seed, pid, attempt, f"resamp_{d}", 0)
            cand["channel_pref"] = _pick_categorical(sub_seed, pid, f"resamp_chan_{attempt}", CHANNEL_PREFS, (25, 25, 25, 25))
            cand["action_pref"] = _pick_categorical(sub_seed, pid, f"resamp_act_{attempt}", ACTION_PREFS, (25, 25, 25, 25))
            fp = semantic_fingerprint(cand)
        seen_fps.add(fp)

        # Deterministic doc readiness & optional assistance exposure
        doc_draw = rng_draw(seed, pid, 0, "doc_ready", 0)
        cand["has_docs"] = doc_draw >= doc_barrier_bp
        cand["has_assistance"] = bool(has_assistance)
        cand["role"] = "社区志愿者 店员 退休职工 夜班护士 研究生 教师 设计师 外卖骑手 工程师 个体户 自由职业者 行政助理".split()[rng_draw(seed,pid,0,"role")%12]
        cand["role_summary"] = cand["role"] + "，" + build_role_summary(cand)

        # Derived defaults for the 6 operationalized mechanisms (documented in MECHANISMS.md)
        cand["threshold_tau"] = cand["expression_threshold"]  # individual peer threshold proxy
        cand["isolation_sensitivity"] = max(1000, min(9000, cand["peer_sensitivity"]))
        cand["source_credibility"] = max(2000, min(9000, cand["trust_bp"]))
        profiles.append(cand)

    audit = audit_population(profiles)
    audit["resamples_for_uniqueness"] = resamples
    audit["population_hash"] = sha256_digest(
        [{k: p[k] for k in ("id", "community_id", "channel_pref", "action_pref", "has_docs") + BEHAVIOR_DIMS} for p in profiles]
    )
    return profiles, audit


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0.0 or dy == 0.0:
        return 0.0
    return round(num / (dx * dy), 4)


def audit_population(profiles: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute uniqueness, marginal summaries, and pairwise correlations."""
    n = len(profiles)
    fps = [semantic_fingerprint(p) for p in profiles]
    unique_n = len(set(fps))
    dup_rate = 0.0 if n == 0 else round((n - unique_n) / n, 6)

    dist: Dict[str, Dict[str, float]] = {}
    for d in BEHAVIOR_DIMS:
        vals = sorted(int(p[d]) for p in profiles)
        if not vals:
            continue
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        dist[d] = {
            "min": vals[0],
            "p25": vals[len(vals) // 4],
            "median": vals[len(vals) // 2],
            "p75": vals[(3 * len(vals)) // 4],
            "max": vals[-1],
            "mean": round(mean, 1),
            "std": round(math.sqrt(var), 1),
        }

    corr: Dict[str, float] = {}
    for idx, d1 in enumerate(BEHAVIOR_DIMS):
        xs = [float(p[d1]) for p in profiles]
        for d2 in BEHAVIOR_DIMS[idx + 1 :]:
            ys = [float(p[d2]) for p in profiles]
            corr[f"{d1}~{d2}"] = _pearson(xs, ys)

    chan_counts: Dict[str, int] = {}
    for p in profiles:
        c = str(p["channel_pref"])
        chan_counts[c] = chan_counts.get(c, 0) + 1

    return {
        "n": n,
        "unique_fingerprints": unique_n,
        "duplicate_rate": dup_rate,
        "distributions": dist,
        "channel_counts": chan_counts,
        "pairwise_correlations": corr,
    }
