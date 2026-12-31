"""Sparse directed social networks (`sbm`, `small_world`, `random`) and fixed layout."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence, Tuple

from .contracts import (
    MAX_DEGREE,
    NETWORK_KINDS,
    require_enum,
    require_int,
    rng_bytes,
    rng_draw,
    rng_int,
    sha256_digest,
)


def build_network(
    profiles: Sequence[Dict[str, Any]],
    *,
    kind: str = "sbm",
    avg_degree: int = 8,
    seed: int = 42,
    layout_seed: int | None = None,
) -> Dict[str, Any]:
    """Build directed observation graph with forward/reverse adjacency lists & fixed layout.

    Edge semantics: ``u -> v`` means resident ``u`` can relay/send information to ``v``
    (i.e. ``v`` follows/subscribes to ``u``). Broker status = initial in-degree / follower
    count (actually *out-degree* = how many residents subscribe to ``u``; we store both and
    explicitly define ``subscriber_count[u] = len(out_adj[u])``!).
    No self-loops, no duplicate directed edges, max out-degree <= min(24, N-1).
    """
    kind = require_enum(kind, "network.kind", NETWORK_KINDS)
    n = len(profiles)
    if n < 2:
        raise ValueError("network requires at least 2 profiles")
    max_deg = min(MAX_DEGREE, n - 1)
    avg_deg = require_int(avg_degree, "network.avg_degree", 1, max_deg)
    seed = require_int(seed, "seed", 0)
    l_seed = seed + 9973 if layout_seed is None else require_int(layout_seed, "layout_seed", 0)

    ids = [str(p["id"]) for p in profiles]
    comm_of = {str(p["id"]): str(p["community_id"]) for p in profiles}
    by_comm: Dict[str, List[str]] = {}
    for p in profiles:
        by_comm.setdefault(str(p["community_id"]), []).append(str(p["id"]))
    for c in by_comm:
        by_comm[c].sort()

    # out_adj[u] = list of recipients v that u can send to (i.e. v subscribes to u)
    out_sets: Dict[str, set] = {pid: set() for pid in ids}

    if kind == "sbm":
        for u in ids:
            same = [v for v in by_comm[comm_of[u]] if v != u]
            other = [v for v in ids if v != u and comm_of[v] != comm_of[u]]
            # Mild variance around avg_deg, strictly capped at max_deg
            jitter = rng_int(seed, "net_deg", u, 0, 3) - 1
            target_k = max(1, min(max_deg, avg_deg + jitter))
            # ~80% intra-community, ~20% cross-community
            if not other:
                k_in, k_out = min(target_k, len(same)), 0
            elif not same:
                k_in, k_out = 0, min(target_k, len(other))
            else:
                k_out = min(len(other), max(1 if target_k >= 4 else 0, round(target_k * 0.20)))
                k_in = min(len(same), target_k - k_out)
                # Fill remainder from whichever pool has capacity
                rem = target_k - (k_in + k_out)
                if rem > 0 and k_in < len(same):
                    add = min(rem, len(same) - k_in)
                    k_in += add
                    rem -= add
                if rem > 0 and k_out < len(other):
                    k_out += min(rem, len(other) - k_out)
            if k_in > 0:
                picked_in = sorted(same, key=lambda v: (rng_bytes(seed, f"{u}>{v}", 0, "sbm_in"), v))[:k_in]
                out_sets[u].update(picked_in)
            if k_out > 0:
                picked_out = sorted(other, key=lambda v: (rng_bytes(seed, f"{u}>{v}", 0, "sbm_out"), v))[:k_out]
                out_sets[u].update(picked_out)

    elif kind == "small_world":
        # Directed Watts-Strogatz ring with deterministic rewiring (p=0.15)
        k_half = max(1, min((n - 1) // 2, max(1, avg_deg // 2)))
        rewire_bp = 1500
        for idx, u in enumerate(ids):
            for offset in range(1, k_half + 1):
                for sign in (-1, 1):
                    v = ids[(idx + sign * offset) % n]
                    if v == u:
                        continue
                    if rng_draw(seed, u, offset, f"sw_{sign}") < rewire_bp and n > 2 * k_half + 1:
                        # Pick deterministic replacement not self and not already connected
                        for attempt in range(8):
                            cand = ids[rng_int(seed, "sw_cand", f"{u}_{offset}_{sign}", attempt, n)]
                            if cand != u and cand not in out_sets[u]:
                                v = cand
                                break
                    if len(out_sets[u]) < max_deg:
                        out_sets[u].add(v)
        # Ensure at least avg_deg if small_world rounded slightly low and n allows
        if avg_deg % 2 == 1 and avg_deg <= max_deg:
            for idx, u in enumerate(ids):
                if len(out_sets[u]) < avg_deg:
                    v = ids[(idx + k_half + 1) % n]
                    if v != u:
                        out_sets[u].add(v)

    else:  # random
        for u in ids:
            others = [v for v in ids if v != u]
            k = min(avg_deg, len(others), max_deg)
            picked = sorted(others, key=lambda v: (rng_bytes(seed, f"{u}>{v}", 0, "rand_edge"), v))[:k]
            out_sets[u].update(picked)

    # Sort adjacency lists & build reverse adjacency (who u subscribes to)
    out_adj: Dict[str, List[str]] = {u: sorted(vs) for u, vs in sorted(out_sets.items())}
    in_adj: Dict[str, List[str]] = {u: [] for u in ids}
    total_edges = 0
    for u, vs in out_adj.items():
        total_edges += len(vs)
        for v in vs:
            in_adj[v].append(u)
    for v in in_adj:
        in_adj[v].sort()

    # Brokers = top 10% by subscriber count (len(out_adj[u]), i.e., "被多少人订阅"), tie-break stable ID
    broker_k = max(1, math.ceil(0.10 * n))
    broker_rank = sorted(ids, key=lambda u: (-len(out_adj[u]), u))
    brokers = sorted(broker_rank[:broker_k])

    layout = compute_fixed_layout(profiles, l_seed)
    graph_hash = sha256_digest({"kind": kind, "out_adj": out_adj, "brokers": brokers})

    return {
        "kind": kind,
        "avg_degree_target": avg_deg,
        "avg_degree_actual": round(total_edges / n, 3),
        "edge_count": total_edges,
        "communities": sorted(by_comm.keys()),
        "community_sizes": {c: len(vs) for c, vs in sorted(by_comm.items())},
        "out_adj": out_adj,
        "in_adj": in_adj,
        "brokers": brokers,
        "broker_rule": "initial_subscriber_count_top_10pct_tie_id",
        "layout_seed": l_seed,
        "layout": layout,
        "graph_hash": graph_hash,
    }


def compute_fixed_layout(profiles: Sequence[Dict[str, Any]], layout_seed: int) -> Dict[str, Tuple[float, float]]:
    """Deterministic fixed coordinates in normalized [0, 808] x [0, 425] canvas space (matches V3 design)."""
    by_comm: Dict[str, List[Dict[str, Any]]] = {}
    for p in profiles:
        by_comm.setdefault(str(p["community_id"]), []).append(p)
    comms = sorted(by_comm.keys())
    k_comm = max(1, len(comms))

    # Community centroids matching the clean FisherLab-Views horizontal spread for K=3
    centroids: Dict[str, Tuple[float, float]] = {}
    if k_comm == 1:
        centroids[comms[0]] = (404.0, 230.0)
    elif k_comm == 2:
        centroids[comms[0]] = (240.0, 228.0)
        centroids[comms[1]] = (568.0, 228.0)
    elif k_comm == 3:
        centroids[comms[0]] = (168.0, 212.0)
        centroids[comms[1]] = (404.0, 260.0)
        centroids[comms[2]] = (640.0, 198.0)
    else:
        cols = min(4, math.ceil(math.sqrt(k_comm)))
        rows = math.ceil(k_comm / cols)
        for idx, c in enumerate(comms):
            r = idx // cols
            col = idx % cols
            cx = 130.0 + (col + 0.5) * (548.0 / max(1, cols))
            cy = 115.0 + (r + 0.5) * (260.0 / max(1, rows))
            centroids[c] = (cx, cy)

    coords: Dict[str, Tuple[float, float]] = {}
    for c in comms:
        members = sorted(by_comm[c], key=lambda p: (rng_bytes(layout_seed, str(p["id"]), 0, "layout"), str(p["id"])))
        cx, cy = centroids[c]
        m = len(members)
        radius_scale = min(30.0, 96.0 / max(1.0, math.sqrt(max(1, m))))
        for idx, p in enumerate(members):
            ang = idx * 2.399963 + (comms.index(c) * 1.1)  # golden angle spiral
            rad = radius_scale * math.sqrt(idx + 0.6)
            x = max(24.0, min(784.0, cx + rad * math.cos(ang)))
            y = max(78.0, min(382.0, cy + rad * math.sin(ang)))
            coords[str(p["id"])] = (round(x, 1), round(y, 1))
    return coords


def make_fixture_network(
    person_ids: Sequence[str],
    out_edges: Sequence[Tuple[str, str]],
    *,
    community_map: Dict[str, str] | None = None,
    brokers: Sequence[str] | None = None,
) -> Dict[str, Any]:
    """Explicit test-fixture network builder (strictly for deterministic unit/integration tests)."""
    ids = list(person_ids)
    cmap = community_map or {pid: "c0" for pid in ids}
    out_adj: Dict[str, List[str]] = {pid: [] for pid in ids}
    in_adj: Dict[str, List[str]] = {pid: [] for pid in ids}
    for u, v in out_edges:
        if u == v or u not in out_adj or v not in out_adj:
            continue
        if v not in out_adj[u]:
            out_adj[u].append(v)
            in_adj[v].append(u)
    for pid in ids:
        out_adj[pid].sort()
        in_adj[pid].sort()
    coords: Dict[str, Tuple[float, float]] = {}
    for i, pid in enumerate(ids):
        x = 160.0 + (i * (488.0 / max(1, len(ids) - 1))) if len(ids) > 1 else 404.0
        coords[pid] = (round(x, 1), 220.0)
    return {
        "kind": "random",
        "avg_degree_target": 1,
        "avg_degree_actual": round(sum(len(v) for v in out_adj.values()) / max(1, len(ids)), 3),
        "edge_count": sum(len(v) for v in out_adj.values()),
        "communities": sorted(set(cmap.values())),
        "community_sizes": {c: sum(1 for v in cmap.values() if v == c) for c in sorted(set(cmap.values()))},
        "out_adj": out_adj,
        "in_adj": in_adj,
        "brokers": sorted(brokers) if brokers is not None else [],
        "broker_rule": "fixture_explicit",
        "layout_seed": 0,
        "layout": coords,
        "graph_hash": sha256_digest({"kind": "fixture", "out_adj": out_adj}),
    }
