"""Directed asymmetric degree regimes, bounded confidence & Latané dilution (V3.4.1).

Grounded in the user's computational social science survey (`模拟建议.txt`):
- community (Dunbar cap, absolute max 150, alpha=1.0) — V3.4.1 default
- social_media (Barabasi-Albert scale-free hub, m=4, k_out <= m*sqrt(N), alpha=0.35)
- broadcast (centralized push, forced bounded confidence, alpha=0.25)
- AI sensing in-degree strictly capped in [5, 20] + aggregate public summary
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Dict, List, Sequence, Tuple

from .commands import FisherLabError

REGIMES: Dict[str, Dict[str, Any]] = {
    "community": {
        "id": "community",
        "label_zh": "线下社群型（邓巴约束）",
        "desc_zh": "受邓巴数约束，单人影响出度绝对封顶 150；一对一精力守恒稀释 (α=1.0)。",
        "topology": "sbm",
        "ba_m": 0,
        "k_in_default": 10,
        "alpha_bp": 10000,
        "epsilon_bp": 3000,
        "reject_bp": 6500,
        "bounded_confidence": True,
        "allow_reject": False,
    },
    "social_media": {
        "id": "social_media",
        "label_zh": "社交媒体 Hub 型（BA 无标度）",
        "desc_zh": "无标度网络，k_out ≈ 4√N；轻度权重稀释 (α=0.35)，AI 感知反馈限 5–20 人。",
        "topology": "ba",
        "ba_m": 4,
        "k_in_default": 12,
        "alpha_bp": 3500,
        "epsilon_bp": 2600,
        "reject_bp": 6000,
        "bounded_confidence": True,
        "allow_reject": True,
    },
    "broadcast": {
        "id": "broadcast",
        "label_zh": "平台推流 / 大 V 型（必开过滤）",
        "desc_zh": "头部覆盖 15%–60%（小规模高覆盖），强制启用有界信任过滤防瞬间趋同 (α=0.25)。",
        "topology": "ba_hub",
        "ba_m": 5,
        "k_in_default": 15,
        "alpha_bp": 2500,
        "epsilon_bp": 2200,
        "reject_bp": 5500,
        "bounded_confidence": True,
        "allow_reject": True,
    },
}

MIX_PRESETS: Dict[str, Dict[str, Any]] = {
    "abm": {
        "id": "abm",
        "label_zh": "离线规则",
        "badge_zh": "零费用",
        "desc_zh": "全部居民按可复现规则与有界信任演化，适合教学演示与反复试跑。",
        "split": [50, 30, 20],
        "mode": "abm",
    },
    "leaders": {
        "id": "leaders",
        "label_zh": "核心领袖",
        "badge_zh": "省钱推荐",
        "desc_zh": "约 12% 居民由 AI 扮演（优先高影响与跨圈桥梁），其余按公式+过滤演化。",
        "split": [70, 20, 10],
        "ratio": 0.12,
        "max_auto_k": 25,
        "mode": "hybrid",
    },
    "balanced": {
        "id": "balanced",
        "label_zh": "均衡混合",
        "badge_zh": "科研推荐",
        "desc_zh": "约 25% 居民由 AI 扮演（固定核心 50% / 动态补充 30% / 随机轮换 20%）。",
        "split": [50, 30, 20],
        "ratio": 0.25,
        "max_auto_k": 40,
        "mode": "hybrid",
    },
    "full": {
        "id": "full",
        "label_zh": "全员 AI",
        "badge_zh": "高保真",
        "desc_zh": "100% 居民每轮由 AI 决策，建议 60 人以内小规模深度实验使用。",
        "split": [50, 30, 20],
        "mode": "hybrid",
    },
}

DEFAULT_REGIME = "community"


def _draw(*parts: Any) -> int:
    return int.from_bytes(hashlib.blake2s(str(parts).encode("utf8"), digest_size=4).digest(), "big") % 10000


def _int_in(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
        raise FisherLabError("INVALID_INPUT", f"{name} 必须是 [{lo}, {hi}] 的整数。")
    return val


def k_out_cap(regime_id: str, n: int) -> int:
    if n <= 1:
        return 0
    if regime_id == "community":
        if n <= 100:
            return min(n - 1, min(30, max(8, round(0.25 * n))))
        return min(n - 1, 150, max(30, round(50 + (n - 100) * 100 / 900)))
    if regime_id == "social_media":
        return min(n - 1, max(6, round(4.0 * math.sqrt(n))))
    if regime_id == "broadcast":
        frac = 0.60 - 0.30 * min(1.0, max(0, n - 100) / 900.0)
        return min(n - 1, max(6, round(n * frac)))
    raise FisherLabError("INVALID_INPUT", f"未知网络体制：{regime_id}")


def mix_preset_slots(preset_id: str, n: int) -> int:
    if preset_id == "abm":
        return 0
    if preset_id == "full":
        return int(n)
    spec = MIX_PRESETS.get(preset_id)
    if not spec:
        raise FisherLabError("INVALID_INPUT", f"未知混合模式预设：{preset_id}")
    raw = max(1, round(n * spec["ratio"]))
    cap = min(n - 1, spec.get("max_auto_k", n - 1))
    return max(1, min(cap, raw)) if n >= 2 else 1


def normalize_regime(raw: Any, n: int) -> Dict[str, Any]:
    if raw is None or raw == "":
        rid = DEFAULT_REGIME
        overrides: Dict[str, Any] = {}
    elif isinstance(raw, str):
        rid = raw
        overrides = {}
    elif isinstance(raw, dict):
        rid = str(raw.get("id") or DEFAULT_REGIME)
        overrides = raw
    else:
        raise FisherLabError("INVALID_INPUT", "network_regime 必须是字符串或对象。")
    if rid not in REGIMES:
        raise FisherLabError("INVALID_INPUT", f"未知网络体制：{rid}")
    base = dict(REGIMES[rid])
    hard_out_max = min(max(1, n - 1), 150) if rid == "community" else max(1, n - 1)
    default_out = max(1, k_out_cap(rid, n))
    k_out_max = _int_in(
        overrides.get("k_out_max", default_out),
        "network_regime.k_out_max",
        1,
        hard_out_max,
    )
    in_hi = min(20, max(5, n - 1)) if n > 5 else max(1, n - 1)
    in_lo = min(5, in_hi)
    default_in = min(in_hi, max(in_lo, base["k_in_default"]))
    k_in_max = _int_in(
        overrides.get("k_in_max", default_in),
        "network_regime.k_in_max",
        in_lo,
        in_hi,
    )
    alpha_bp = _int_in(overrides.get("alpha_bp", base["alpha_bp"]), "network_regime.alpha_bp", 0, 10000)
    epsilon_bp = _int_in(overrides.get("epsilon_bp", base["epsilon_bp"]), "network_regime.epsilon_bp", 0, 10000)
    reject_bp = _int_in(
        overrides.get("reject_bp", max(epsilon_bp, base["reject_bp"])),
        "network_regime.reject_bp",
        epsilon_bp,
        10000,
    )
    bc = True if rid == "broadcast" else bool(overrides.get("bounded_confidence", base["bounded_confidence"]))
    allow_reject = bool(overrides.get("allow_reject", base["allow_reject"])) if bc else False
    return {
        "id": rid,
        "label_zh": base["label_zh"],
        "desc_zh": base["desc_zh"],
        "topology": base["topology"],
        "ba_m": base["ba_m"],
        "k_out_max": k_out_max,
        "k_in_max": k_in_max,
        "alpha_bp": alpha_bp,
        "epsilon_bp": epsilon_bp,
        "reject_bp": reject_bp,
        "bounded_confidence": bc,
        "allow_reject": allow_reject,
    }


def _weighted_pick(candidates: List[str], weights: List[int], k: int, seed: int, tag: str) -> List[str]:
    pool = list(zip(candidates, weights))
    chosen: List[str] = []
    for step in range(min(k, len(pool))):
        total = sum(max(1, w) for _, w in pool)
        target = int.from_bytes(
            hashlib.blake2s(f"{seed}|{tag}|{step}".encode("utf8"), digest_size=8).digest(),
            "big",
        ) % total
        acc = 0
        pick_idx = 0
        for idx, (_, w) in enumerate(pool):
            acc += max(1, w)
            if target < acc:
                pick_idx = idx
                break
        chosen.append(pool.pop(pick_idx)[0])
    return chosen


def build_asymmetric_ties(
    profiles: Sequence[Dict[str, Any]],
    seed: int,
    regime_cfg: Dict[str, Any],
    circles: Dict[str, List[str]],
) -> Tuple[Dict[str, List[str]], Dict[str, List[str]], Dict[str, Dict[str, Dict[str, Any]]]]:
    """Build TRUE directed asymmetric social graph respecting k_out_max.

    Edge semantics (matching `social.py` and `events.py`):
    - ``out_adj[u]`` = recipients ``v`` that sender ``u`` can directly send/influence (len <= k_out_max).
    - ``in_adj[v]`` = senders ``u`` that recipient ``v`` can receive from.
    - ``ties[v][u]`` = directed assessment of sender ``u`` by recipient ``v`` (fam/trust/count/kind).
    Every edge ``u -> v`` in ``out_adj`` guarantees ``ties[v][u]`` exists.
    """
    ids = sorted(str(p["id"]) for p in profiles)
    groups = {str(p["id"]): str(p["community_id"]) for p in profiles}
    by_comm: Dict[str, List[str]] = {}
    for i in ids:
        by_comm.setdefault(groups[i], []).append(i)
    n = len(ids)
    k_out_max = min(max(1, n - 1), int(regime_cfg["k_out_max"]))
    topo = regime_cfg["topology"]
    out_sets: Dict[str, set[str]] = {i: set() for i in ids}

    if topo == "sbm":
        # Offline community (Dunbar-constrained): ~80% intra-community, ~20% cross-community.
        # Ordinary nodes stay sparse (4..10); local leaders reach up to min(k_out_max, 14..24).
        base_deg = min(k_out_max, max(3, min(10, round(n * 0.14))) if n >= 8 else max(1, n - 1))
        leader_count = max(1, math.ceil(0.12 * n))
        ranked = sorted(ids, key=lambda i: (_draw(seed, i, "leader_slot"), i))
        leaders = set(ranked[:leader_count])
        for u in ids:
            same = [v for v in by_comm[groups[u]] if v != u]
            other = [v for v in ids if v != u and groups[v] != groups[u]]
            if u in leaders:
                target = min(k_out_max, max(base_deg, min(k_out_max, max(base_deg + 3, round(k_out_max * 0.80)))))
            else:
                jitter = (_draw(seed, u, "sbm_j") % 3) - 1
                target = max(1, min(k_out_max, base_deg + jitter))
            if not other:
                k_in, k_out_c = min(target, len(same)), 0
            elif not same:
                k_in, k_out_c = 0, min(target, len(other))
            else:
                cross_frac = 0.28 if u in leaders else 0.18
                k_out_c = min(len(other), max(1 if target >= 4 else 0, round(target * cross_frac)))
                k_in = min(len(same), target - k_out_c)
                rem = target - k_in - k_out_c
                if rem > 0 and k_in < len(same):
                    add = min(rem, len(same) - k_in)
                    k_in += add
                    rem -= add
                if rem > 0 and k_out_c < len(other):
                    k_out_c += min(rem, len(other) - k_out_c)
            if k_in:
                out_sets[u].update(sorted(same, key=lambda v: (_draw(seed, u, v, "sbm_i"), v))[:k_in])
            if k_out_c:
                out_sets[u].update(sorted(other, key=lambda v: (_draw(seed, u, v, "sbm_o"), v))[:k_out_c])
    else:
        # Directed Barabasi-Albert scale-free network (preferential attachment on hub out-degree).
        # Semantics: each newly joining follower `v` chooses `m` existing senders `u` to follow,
        # favoring senders who already have more followers (len(out_sets[u])), strictly capped at k_out_max.
        order = sorted(ids, key=lambda i: (_draw(seed, i, "ba_order"), i))
        m_param = max(1, min(k_out_max, int(regime_cfg.get("ba_m") or 4), max(1, (n - 1) // 2)))
        core_size = min(n, max(m_param + 1, min(6, n)))
        core = order[:core_size]
        # Connected initial core
        for a in core:
            for b in core:
                if a != b and len(out_sets[a]) < k_out_max:
                    out_sets[a].add(b)
        for seen_idx in range(core_size, n):
            v = order[seen_idx]
            prior_nodes = order[:seen_idx]
            cands = [u for u in prior_nodes if len(out_sets[u]) < k_out_max and v not in out_sets[u]]
            # Mild homophily bonus keeps community structure without breaking heavy-tail hubs.
            weights = [
                (1 + len(out_sets[u]) * 2) * (3 if groups[u] == groups[v] else 2)
                for u in cands
            ]
            if cands:
                picked = _weighted_pick(cands, weights, m_param, seed, f"ba_in_{v}")
                for u in picked:
                    out_sets[u].add(v)
            # Also let new node speak to 1..2 peers so it is not a permanent zero-out leaf.
            reply_targets = sorted(
                [x for x in prior_nodes if x != v and x not in out_sets[v]],
                key=lambda x: (groups[x] != groups[v], _draw(seed, v, x, "ba_reply"), x),
            )[: min(2, k_out_max - len(out_sets[v]))]
            out_sets[v].update(reply_targets)

        if topo == "ba_hub":
            # Promote top ~5% (at least 1) hubs toward k_out_max to model algorithmic push / big-V accounts.
            hub_n = max(1, math.ceil(0.05 * n))
            hubs = sorted(ids, key=lambda u: (-len(out_sets[u]), _draw(seed, u, "hub_tie"), u))[:hub_n]
            for h in hubs:
                room = k_out_max - len(out_sets[h])
                if room <= 0:
                    continue
                extra_pool = sorted(
                    [v for v in ids if v != h and v not in out_sets[h]],
                    key=lambda v: (_draw(seed, h, v, "hub_push"), v),
                )
                out_sets[h].update(extra_pool[:room])

    # Enforce hard invariant: every node has out_degree <= k_out_max and no self-loops.
    out_adj: Dict[str, List[str]] = {}
    in_adj: Dict[str, List[str]] = {i: [] for i in ids}
    for u in ids:
        vs = sorted(v for v in out_sets[u] if v != u)[:k_out_max]
        out_adj[u] = vs
        for v in vs:
            in_adj[v].append(u)
    for v in ids:
        in_adj[v].sort()

    # Directed ties[receiver][sender] (never symmetrized!).
    ties: Dict[str, Dict[str, Dict[str, Any]]] = {i: {} for i in ids}
    for u, vs in out_adj.items():
        for v in vs:
            kind = (
                "邻里"
                if groups[v] == groups[u]
                else "共同兴趣"
                if circles[v][1] == circles[u][1]
                else "跨圈活动"
            )
            ties[v][u] = {
                "fam": 2200 + _draw(seed, v, u, "fam") // 2,
                "trust": 2400 + _draw(seed, v, u, "trust") * 6 // 10,
                "count": 0,
                "kind": kind,
            }
    return out_adj, in_adj, ties


def diluted_weight_bp(base_strength_bp: int, k_out: int, alpha_bp: int) -> int:
    """Latané social impact weight dilution: S / max(1, k_out)^(alpha)."""
    if base_strength_bp <= 0:
        return 0
    deg = max(1, int(k_out))
    if alpha_bp <= 0 or deg == 1:
        return max(0, min(10000, int(base_strength_bp)))
    alpha = max(0, min(10000, int(alpha_bp))) / 10000.0
    return max(0, min(10000, round(base_strength_bp / (deg ** alpha))))


def bounded_confidence_delta(
    receiver_att: int,
    sender_att: int,
    weight_bp: int,
    *,
    epsilon_bp: int = 3000,
    reject_bp: int = 6500,
    bounded_confidence: bool = True,
    allow_reject: bool = False,
) -> Tuple[int, str]:
    """HK/DW bounded confidence attitude shift with optional boomerang repulsion.

    Returns ``(delta_bp, outcome)`` where ``outcome`` is one of
    ``'zero' | 'assimilate' | 'ignore' | 'reject'``.
    """
    if weight_bp <= 0:
        return 0, "zero"
    diff = sender_att - receiver_att
    adiff = abs(diff)
    if adiff == 0:
        return 0, "zero"
    if not bounded_confidence or adiff <= epsilon_bp:
        delta = (diff * weight_bp) // 10000
        if delta == 0:
            delta = 1 if diff > 0 else -1
        return delta, "assimilate"
    if allow_reject and adiff >= reject_bp:
        # Mild bounded boomerang: max 40% of weight in opposite direction to prevent blow-up.
        push = (weight_bp * 4) // 10
        mag = max(1, (min(adiff, 4000) * push) // 10000)
        return (-mag if diff > 0 else mag), "reject"
    return 0, "ignore"


def catalog_for_ui() -> Dict[str, Any]:
    return {
        "network_regimes": dict(REGIMES),
        "mix_presets": dict(MIX_PRESETS),
        "default_regime": DEFAULT_REGIME,
    }
