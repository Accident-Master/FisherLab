"""Custom social-event worlds (``sandbox.v1`` extension).

A custom world turns an arbitrary user-supplied *topic* into the root post of
a brand-new simulation.  Nothing here may mention the campus gate, a school,
or the fixed 36/60 support split of the first lesson: the topic, the
proposition and the (optional) selected source excerpts are the only content
that enters the world.

Design in one paragraph
-----------------------
``create_custom_world`` builds ``n`` synthetic residents from a dedicated
seed stream, gives each a fixed private stance (support / oppose / neutral)
and an initial trust, a random observation network, a fixed layout, and a
round-0 ``root`` event carrying the topic text.  Agents then act round by
round through one of three modes:

* ``abm``    — fully offline rule simulation; ``step`` advances a round.
* ``hybrid`` — ``prepare_round`` freezes the world, draws which agents get a
  chance to be decided by a model, and records a rule fallback for everyone
  else; the caller fills intents (``submit_action_intents``) and
  ``commit_round`` advances.
* ``agency`` — like hybrid, but the candidate pool is drawn fairly from all
  authorised agents with legal exposure (never pre-filtered by expression
  probability), and agents may propose wider, still bounded, stance/trust
  updates.

Plans (P) and batches (B) are self-contained sealed JSON objects: they embed
the base snapshot, the world revision and a checksum, so the engine keeps no
session state and a plan from another world/branch/round is rejected with
``STALE_PLAN``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import rng
from .domain import (
    OPPOSE,
    PROTOCOL,
    SNAPSHOT_SCHEMA,
    SUPPORT,
    WflError,
    bad_request,
    canon,
    clamp,
    invalid_snapshot,
    num,
    out_of_range,
    seal,
    sigmoid,
    unsupported,
)

# --------------------------------------------------------------------------
# constants and capability declarations
# --------------------------------------------------------------------------

SANDBOX_EXTENSION = "sandbox.v1"
CUSTOM_SCHEMA = "wfl-custom-1"
CUSTOM_MODEL_VERSION = "custom-abm-1"
CUSTOM_SCENARIO = "custom"

MAX_AGENTS = 300
MAX_ROUNDS = 30
MAX_LLM_PER_ROUND = 12
MAX_SOURCES = 5
MAX_TOPIC_LEN = 4000
MAX_TEXT_LEN = 280
MAX_REF_TEXT_LEN = 500
DELTA_LIMIT = 0.1
MIN_TRUST = 0.0
MAX_TRUST = 1.0

ROOT_ACTOR = "root_post"
USER_ACTOR = "user_poster"
MEDIA_ACTOR = "mass_media"

MODES = ("abm", "hybrid", "agency")
DIRECTORS = ("natural", "spiral")
NETWORK_KINDS = ("random", "sbm", "small_world")
ACTIONS = ("silent", "comment", "reply", "like", "repost", "quote")
CUSTOM_OPS = ("survey", "reveal", "interview", "fork", "trace", "memory")

#: Health declaration of the extension.  Only list what is really implemented.
EXTENSION_DECLARATION: Dict[str, Any] = {
    "modes": ["abm", "hybrid", "agency"],
    "directors": ["natural", "spiral"],
    "networks": list(NETWORK_KINDS),
    "actions": ["silent", "comment", "reply", "like", "repost", "quote"],
    "max_agents": MAX_AGENTS,
    "max_rounds": MAX_ROUNDS,
    "max_llm_per_round": MAX_LLM_PER_ROUND,
    "max_sources": MAX_SOURCES,
    "custom_ops": list(CUSTOM_OPS),
}

EVENT_KINDS = ("root", "user_post", "comment", "reply", "like", "repost", "quote")
ORIGINS = ("user", "rule", "deepseek", "mock")

#: Rule-model parameters (teaching assumptions, not estimates).
RULE_BASE_SPEAK = 0.30       # P(speak) at a neutral climate
RULE_PRESSURE = 1.8          # weight of the perceived-climate term
RULE_LIKE_P = 0.30           # P(like a visible speech) if not speaking
RULE_REPOST_P = 0.06         # P(repost a visible speech) if not speaking
RULE_QUOTE_P = 0.03          # P(quote a visible speech) if not speaking
RULE_REPLY_P = 0.45          # given a reply opportunity, reply instead of comment
RULE_DAMPING = 0.5           # hybrid: fraction of the model's suggested delta applied
RULE_AGENCY_DAMPING = 0.8    # agency: wider (still bounded) update
STANCE_STEP = 0.10           # amount one stance change moves along support->neutral->oppose

_CUSTOM_TEXT = {
    "support": [
        "我支持这个方案，它考虑到了大家的实际需要。",
        "总体上我赞成，先把规则说清楚再执行就好。",
        "这个安排有道理，我愿意公开表示支持。",
    ],
    "oppose": [
        "我反对这个方案，它会给不少人带来额外负担。",
        "我不同意，至少应该先充分征求意见再定。",
        "我觉得这个做法不合适，希望重新考虑。",
    ],
    "neutral": [
        "我还在看，想先了解具体细节再表态。",
        "两边说的都有道理，我说不好。",
        "先观望一下，等更多信息出来再说。",
    ],
}


# --------------------------------------------------------------------------
# deterministic helpers
# --------------------------------------------------------------------------


def _digest(obj: Any) -> str:
    return hashlib.blake2b(canon(obj).encode("utf-8"), digest_size=16).hexdigest()


def world_revision(state: Dict[str, Any]) -> str:
    """Stable digest of a snapshot (one-to-one with its content)."""
    body = {k: v for k, v in state.items() if k not in ("checksum", "revision")}
    return "wr-" + hashlib.blake2b(canon(body).encode("utf-8"), digest_size=16).hexdigest()


def is_custom(state: Any) -> bool:
    return isinstance(state, dict) and state.get("scenario") == CUSTOM_SCENARIO


def _seal_custom(state: Dict[str, Any]) -> Dict[str, Any]:
    """Seal a custom snapshot and refresh its ``revision``."""
    state.pop("checksum", None)
    state["revision"] = world_revision(state)
    return seal(state)


def _agent_id(i: int) -> str:
    return f"A{i + 1:03d}"


def _label(i: int) -> str:
    return f"居民{i + 1:03d}"


def _clean_text(value: Any, limit: int, name: str) -> str:
    if not isinstance(value, str):
        raise bad_request(f"{name} must be a string")
    text = value.strip()
    if not text:
        raise bad_request(f"{name} must not be empty")
    if len(text) > limit:
        raise out_of_range(f"{name} must be at most {limit} characters")
    return text


def _finite(v: Any, name: str, lo: float, hi: float) -> float:
    x = num(v)
    if x is None:
        raise bad_request(f"{name} must be a finite number")
    if x < lo or x > hi:
        raise out_of_range(f"{name} must be in [{lo}, {hi}]")
    return x


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise bad_request(f"{name} must be an integer")
    if v < lo or v > hi:
        raise out_of_range(f"{name} must be in [{lo}, {hi}]")
    return v


# --------------------------------------------------------------------------
# config validation
# --------------------------------------------------------------------------


def normalise_ref(raw: Any, index: int, as_of: Optional[str]) -> Dict[str, str]:
    """Validate one selected source excerpt (Ref) and freeze it."""
    if not isinstance(raw, dict):
        raise bad_request(f"sources[{index}] must be a JSON object")
    for key in ("id", "text"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise bad_request(f"sources[{index}].{key} must be a non-empty string")
    date = raw.get("date")
    if not isinstance(date, str) or len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise bad_request(f"sources[{index}].date must be YYYY-MM-DD")
    try:
        import datetime as _dt

        _dt.date.fromisoformat(date)
    except Exception:
        raise bad_request(f"sources[{index}].date is not a valid date")
    if as_of and date > as_of:
        raise out_of_range(
            f"sources[{index}].date {date} is later than as_of {as_of}"
        )
    text = raw["text"]
    if len(text) > MAX_REF_TEXT_LEN:
        raise out_of_range(
            f"sources[{index}].text must be at most {MAX_REF_TEXT_LEN} characters"
        )
    out: Dict[str, str] = {
        "id": raw["id"].strip(),
        "text": text,
        "account": str(raw.get("account") or ""),
        "date": date,
        "url": str(raw.get("url") or ""),
        "source": str(raw.get("source") or "selected"),
    }
    for bad in ("/", "\\"):
        if bad in out["url"] and "://" not in out["url"]:
            raise bad_request(f"sources[{index}].url must not be a filesystem path")
    if any(seg in out["url"] for seg in ("C:", "file:", "\\\\")):
        raise bad_request(f"sources[{index}].url must not be a local path")
    return out


def validate_config(payload: Any) -> Dict[str, Any]:
    """Validate a ``create_custom_world`` payload into an effective config."""
    if not isinstance(payload, dict):
        raise bad_request("payload must be a JSON object")
    topic = _clean_text(payload.get("topic"), MAX_TOPIC_LEN, "topic")
    proposition = payload.get("proposition")
    if proposition is not None:
        if not isinstance(proposition, str):
            raise bad_request("proposition must be a string or null")
        proposition = proposition.strip() or None
        if proposition is not None and len(proposition) > MAX_TOPIC_LEN:
            raise out_of_range("proposition is too long")
    region = payload.get("region")
    if region is not None and not isinstance(region, str):
        raise bad_request("region must be a string or null")
    event_type = payload.get("event_type")
    if event_type is not None and not isinstance(event_type, str):
        raise bad_request("event_type must be a string or null")
    as_of = payload.get("as_of")
    if as_of is not None:
        if not isinstance(as_of, str) or len(as_of) != 10:
            raise bad_request("as_of must be YYYY-MM-DD or null")
        try:
            import datetime as _dt

            _dt.date.fromisoformat(as_of)
        except Exception:
            raise bad_request("as_of is not a valid date")

    seed = payload.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise bad_request("seed must be a non-negative integer")
    n = _int(payload.get("n"), "n", 2, MAX_AGENTS)
    rounds = _int(payload.get("rounds"), "rounds", 1, MAX_ROUNDS)

    mode = payload.get("mode", "abm")
    if mode not in MODES:
        raise bad_request(f"mode must be one of {list(MODES)}, got {mode!r}")

    llm_per_round = payload.get("llm_per_round", 0)
    if isinstance(llm_per_round, bool) or not isinstance(llm_per_round, int):
        raise bad_request("llm_per_round must be an integer")
    if mode == "abm":
        if llm_per_round != 0:
            raise bad_request("llm_per_round must be 0 in abm mode")
    else:
        if llm_per_round < 0 or llm_per_round > min(n, MAX_LLM_PER_ROUND):
            raise out_of_range(
                f"llm_per_round must be in 0..{min(n, MAX_LLM_PER_ROUND)} for mode {mode}"
            )

    network = payload.get("network") or {"kind": "random", "degree": min(8, n - 1)}
    if not isinstance(network, dict):
        raise bad_request("network must be a JSON object")
    net_kind = network.get("kind", "random")
    if net_kind == "random":
        degree = _int(network.get("degree", min(8, n - 1)), "network.degree", 1, n - 1)
        eff_network: Dict[str, Any] = {"kind": "random", "degree": degree}
    elif net_kind == "sbm":
        default_comm = min(3 if n >= 6 else 2, n)
        communities = _int(network.get("communities", default_comm), "network.communities", 2, min(8, n))
        p_in = _finite(network.get("p_in", 0.55), "network.p_in", 0.0, 1.0)
        p_out = _finite(network.get("p_out", 0.06), "network.p_out", 0.0, 1.0)
        eff_network = {
            "kind": "sbm",
            "communities": communities,
            "p_in": p_in,
            "p_out": p_out,
        }
    elif net_kind == "small_world":
        raw_k = network.get("k", network.get("degree", min(6, n - 1)))
        k = _int(raw_k, "network.k", 1, n - 1)
        rewire_p = _finite(network.get("rewire_p", 0.15), "network.rewire_p", 0.0, 1.0)
        eff_network = {"kind": "small_world", "k": k, "rewire_p": rewire_p}
    else:
        raise unsupported(
            f"network.kind={net_kind!r} is not implemented; supported: {list(NETWORK_KINDS)}"
        )

    personas_cfg = payload.get("personas") or {"kind": "synthetic"}
    if not isinstance(personas_cfg, dict):
        raise bad_request("personas must be a JSON object")
    personas_kind = personas_cfg.get("kind", "synthetic")
    if personas_kind not in ("synthetic", "legacy"):
        raise bad_request("personas.kind must be 'synthetic' or 'legacy'")

    director = payload.get("director") or {"kind": "natural", "params": {}}
    if not isinstance(director, dict):
        raise bad_request("director must be a JSON object")
    d_kind = director.get("kind", "natural")
    d_params = director.get("params") or {}
    if not isinstance(d_params, dict):
        raise bad_request("director.params must be a JSON object")
    if d_kind == "natural":
        if d_params:
            raise bad_request("director.kind='natural' takes empty params")
        eff_director: Dict[str, Any] = {"kind": "natural", "params": {}}
    elif d_kind == "spiral":
        pressure = _finite(d_params.get("pressure", 1.5), "director.params.pressure", 0.0, 4.0)
        feedback = d_params.get("feedback", True)
        if not isinstance(feedback, bool):
            raise bad_request("director.params.feedback must be a boolean")
        cooldown = _int(d_params.get("cooldown", 0), "director.params.cooldown", 0, 3)
        eff_director = {
            "kind": "spiral",
            "params": {"pressure": pressure, "feedback": feedback, "cooldown": cooldown},
        }
    else:
        raise unsupported(
            f"director.kind={d_kind!r} is not implemented; supported: {list(DIRECTORS)}"
        )

    sources_raw = payload.get("sources")
    if sources_raw is None:
        sources_raw = []
    if not isinstance(sources_raw, list):
        raise bad_request("sources must be an array")
    if len(sources_raw) > MAX_SOURCES:
        raise out_of_range(f"sources must contain at most {MAX_SOURCES} items")
    sources = [normalise_ref(r, i, as_of) for i, r in enumerate(sources_raw)]
    ids = [s["id"] for s in sources]
    if len(set(ids)) != len(ids):
        raise bad_request("sources[].id values must be unique")

    return {
        "topic": topic,
        "proposition": proposition,
        "region": region,
        "event_type": event_type,
        "as_of": as_of,
        "seed": seed,
        "n": n,
        "rounds": rounds,
        "mode": mode,
        "llm_per_round": llm_per_round,
        "network": eff_network,
        "personas": {"kind": personas_kind},
        "director": eff_director,
        "sources": sources,
    }


# --------------------------------------------------------------------------
# world construction
# --------------------------------------------------------------------------


def _layout(n: int, seed: int) -> List[Dict[str, float]]:
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    w = 1.0 / cols
    h = 1.0 / rows
    out: List[Dict[str, float]] = []
    for i in range(n):
        r, c = divmod(i, cols)
        jx = (rng.uniform01(seed, "custom-layout", i, "x") - 0.5) * 0.6
        jy = (rng.uniform01(seed, "custom-layout", i, "y") - 0.5) * 0.6
        out.append(
            {
                "x": round(clamp((c + 0.5 + jx) * w, 0.02, 0.98), 4),
                "y": round(clamp((r + 0.5 + jy) * h, 0.02, 0.98), 4),
            }
        )
    return out


def _synthetic_stances(n: int, seed: int) -> List[str]:
    """Private stances: ~45% support, ~30% oppose, ~25% neutral, shuffled.

    Deliberately *not* the campus lesson's 60/40 two-way split: a custom
    world has no pre-registered majority.
    """
    s_n = int(round(n * 0.45))
    o_n = int(round(n * 0.30))
    u_n = n - s_n - o_n
    if u_n < 0:
        o_n += u_n
        u_n = 0
    deck = [SUPPORT] * s_n + [OPPOSE] * o_n + ["neutral"] * u_n
    return rng.permutation(deck, seed, "custom-stance")


def _legacy_stances(n: int, seed: int) -> List[str]:
    """Optional legacy-bank initialisation: stance category only, no demographics."""
    from .domain import no_resource

    try:
        from . import personas as personas_mod

        rows = personas_mod.load_raw()
    except WflError as exc:
        if exc.code == "NO_RESOURCE":
            raise no_resource(
                "personas.kind='legacy' needs the read-only legacy persona bank, but it "
                f"is unavailable ({exc.message}); use personas.kind='synthetic' or set "
                "WFL_PERSONA_FILE to the bank path"
            )
        raise
    except Exception as exc:  # noqa: BLE001
        raise no_resource(
            "personas.kind='legacy' needs the read-only legacy persona bank, but it "
            f"could not be loaded ({type(exc).__name__}: {exc}); use "
            "personas.kind='synthetic' or set WFL_PERSONA_FILE to the bank path"
        )
    if not rows:
        raise no_resource(
            "personas.kind='legacy': the legacy persona bank is empty; use "
            "personas.kind='synthetic'"
        )
    cats = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        psy = r.get("psychology") or {}
        cats.append(str(psy.get("stance_type") or "") if isinstance(psy, dict) else "")
    if not any(cats):
        raise no_resource(
            "personas.kind='legacy': the legacy persona bank has no readable "
            "psychology.stance_type values; use personas.kind='synthetic'"
        )
    valid_idx = [i for i, c in enumerate(cats) if c]
    rows_n = len(valid_idx)
    order = rng.sample_without_replacement(valid_idx, min(n, rows_n), seed, "legacy-pick")
    if len(order) < n:
        # fewer distinct records than agents: cycle deterministically
        cycle = list(order)
        while len(order) < n:
            order.extend(cycle[: n - len(order)])
    out: List[str] = []
    for idx in order[:n]:
        c = cats[idx]
        if "支持" in c:
            out.append(SUPPORT)
        elif "挑刺" in c or "冷感" in c:
            out.append(OPPOSE)
        else:
            out.append("neutral")
    return out


def _sbm_layout(n: int, seed: int, comm_labels: Sequence[str], comm_of: Sequence[str]) -> List[Dict[str, float]]:
    """Place each SBM community in its own circular cluster sector."""
    m = max(1, len(comm_labels))
    label_to_idx = {c: i for i, c in enumerate(comm_labels)}
    buckets: Dict[str, List[int]] = {c: [] for c in comm_labels}
    for i, c in enumerate(comm_of):
        buckets[c].append(i)
    outer_r = 0.28 if m >= 3 else 0.25
    inner_r = 0.14 if m >= 3 else 0.16
    out: List[Dict[str, float]] = [{"x": 0.5, "y": 0.5} for _ in range(n)]
    for c in comm_labels:
        ci = label_to_idx[c]
        angle_c = (2.0 * math.pi * ci) / m - math.pi / 2.0
        cx = 0.5 + outer_r * math.cos(angle_c)
        cy = 0.5 + outer_r * math.sin(angle_c)
        members = buckets[c]
        sz = max(1, len(members))
        for pos, idx in enumerate(members):
            a = (2.0 * math.pi * pos) / sz
            rad = inner_r * (0.45 + 0.55 * rng.uniform01(seed, "custom-sbm-layout-r", idx))
            jx = (rng.uniform01(seed, "custom-sbm-layout-x", idx) - 0.5) * 0.03
            jy = (rng.uniform01(seed, "custom-sbm-layout-y", idx) - 0.5) * 0.03
            out[idx] = {
                "x": round(clamp(cx + rad * math.cos(a) + jx, 0.04, 0.96), 4),
                "y": round(clamp(cy + rad * math.sin(a) + jy, 0.04, 0.96), 4),
            }
    return out


def _small_world_layout(n: int, seed: int) -> List[Dict[str, float]]:
    """Ring layout with mild radial jitter so local ties and shortcuts stand out."""
    out: List[Dict[str, float]] = []
    for i in range(n):
        angle = (2.0 * math.pi * i) / max(1, n) - math.pi / 2.0
        rad = 0.36 + (rng.uniform01(seed, "custom-sw-layout", i) - 0.5) * 0.08
        out.append({
            "x": round(clamp(0.5 + rad * math.cos(angle), 0.04, 0.96), 4),
            "y": round(clamp(0.5 + rad * math.sin(angle), 0.04, 0.96), 4),
        })
    return out


def _build_network(ids: Sequence[str], seed: int, net_cfg: Dict[str, Any]) -> Tuple[List[List[str]], List[str]]:
    """Return ``(watch_lists, community_ids)`` for random, sbm, or small_world."""
    n = len(ids)
    kind = net_cfg.get("kind", "random")
    if kind == "random":
        degree = int(net_cfg["degree"])
        watches = [
            rng.sample_without_replacement(
                [ids[j] for j in range(n) if j != i],
                degree, seed, "custom-watch", ids[i],
            )
            for i in range(n)
        ]
        return watches, ["C1"] * n

    if kind == "sbm":
        m = int(net_cfg["communities"])
        p_in = float(net_cfg["p_in"])
        p_out = float(net_cfg["p_out"])
        comm_labels = [f"C{c + 1}" for c in range(m)]
        order = rng.permutation(list(range(n)), seed, "custom-community")
        comm_of = [""] * n
        for pos, idx in enumerate(order):
            comm_of[idx] = comm_labels[pos % m]
        by_comm: Dict[str, List[int]] = {c: [] for c in comm_labels}
        for i, c in enumerate(comm_of):
            by_comm[c].append(i)
        watches: List[List[str]] = []
        for i in range(n):
            ci = comm_of[i]
            w: List[str] = []
            for j in range(n):
                if i == j:
                    continue
                prob = p_in if comm_of[j] == ci else p_out
                if rng.uniform01(seed, "custom-sbm-edge", ids[i], ids[j]) < prob:
                    w.append(ids[j])
            if not w:
                # Guarantee every resident watches at least one neighbor (prefer same community).
                pool = [ids[j] for j in by_comm[ci] if j != i] or [ids[j] for j in range(n) if j != i]
                pick = pool[rng.randint_below(len(pool), seed, "custom-sbm-fallback", ids[i])]
                w.append(pick)
            watches.append(sorted(w))
        return watches, comm_of

    if kind == "small_world":
        k = int(net_cfg["k"])
        rewire_p = float(net_cfg["rewire_p"])
        half_left = k // 2
        half_right = k - half_left
        watches = []
        for i in range(n):
            ring_targets: List[str] = []
            for off in range(1, half_right + 1):
                ring_targets.append(ids[(i + off) % n])
            for off in range(1, half_left + 1):
                t = ids[(i - off) % n]
                if t != ids[i] and t not in ring_targets:
                    ring_targets.append(t)
            chosen = set(ring_targets)
            final_list: List[str] = []
            for t in ring_targets:
                if rng.uniform01(seed, "custom-sw-rewire", ids[i], t) < rewire_p:
                    candidates = [ids[j] for j in range(n) if j != i and ids[j] not in chosen]
                    if candidates:
                        new_t = candidates[rng.randint_below(len(candidates), seed, "custom-sw-target", ids[i], t)]
                        chosen.discard(t)
                        chosen.add(new_t)
                        final_list.append(new_t)
                        continue
                final_list.append(t)
            watches.append(sorted(final_list))
        return watches, ["C1"] * n

    raise unsupported(f"network.kind={kind!r} is not implemented; supported: {list(NETWORK_KINDS)}")


def _network_stats(agents: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Compute non-sensitive per-node structural stats and network summary."""
    comm_of = {a["id"]: str(a.get("community_id") or "C1") for a in agents}
    in_neighbors: Dict[str, set] = {a["id"]: set() for a in agents}
    out_neighbors: Dict[str, set] = {a["id"]: set() for a in agents}
    cross_edges = 0
    total_edges = 0
    for a in agents:
        src = a["id"]
        sc = comm_of[src]
        for tgt in a.get("watch") or []:
            if tgt not in comm_of:
                continue
            out_neighbors[src].add(tgt)
            in_neighbors[tgt].add(src)
            total_edges += 1
            if comm_of[tgt] != sc:
                cross_edges += 1
    node_stats: Dict[str, Dict[str, Any]] = {}
    bridge_n = 0
    for a in agents:
        aid = a["id"]
        mc = comm_of[aid]
        is_bridge = (
            any(comm_of[t] != mc for t in out_neighbors[aid])
            or any(comm_of[s] != mc for s in in_neighbors[aid])
        )
        if is_bridge:
            bridge_n += 1
        node_stats[aid] = {
            "community_id": mc,
            "degree": len(out_neighbors[aid]) + len(in_neighbors[aid]),
            "is_bridge": is_bridge,
        }
    communities = sorted(set(comm_of.values()))
    summary = {
        "communities": communities,
        "community_n": len(communities),
        "edge_n": total_edges,
        "bridge_n": bridge_n,
        "cross_community_edge_n": cross_edges,
    }
    return node_stats, summary


def build_custom_world(cfg: Dict[str, Any], run_id: str) -> Dict[str, Any]:
    """Build the sealed round-0 snapshot for a validated config."""
    n = int(cfg["n"])
    seed = int(cfg["seed"])
    rounds = int(cfg["rounds"])
    net_cfg = cfg["network"]

    if cfg["personas"]["kind"] == "legacy":
        stances = _legacy_stances(n, seed)
    else:
        stances = _synthetic_stances(n, seed)

    ids = [_agent_id(i) for i in range(n)]
    watches, comm_of = _build_network(ids, seed, net_cfg)
    if net_cfg["kind"] == "sbm":
        comm_labels = [f"C{c + 1}" for c in range(int(net_cfg["communities"]))]
        pts = _sbm_layout(n, seed, comm_labels, comm_of)
    elif net_cfg["kind"] == "small_world":
        pts = _small_world_layout(n, seed)
    else:
        pts = _layout(n, seed)

    # Known, non-sensitive class covariate for stratified sampling; its own
    # address, independent of private stance.
    group_labels = ["一班", "二班", "三班"] if n >= 6 else ["一班", "二班"]
    gorder = rng.permutation(list(range(n)), seed, "custom-class-group")
    groups = [""] * n
    for pos, idx in enumerate(gorder):
        groups[idx] = group_labels[pos % len(group_labels)]
    agents: List[Dict[str, Any]] = []
    for i in range(n):
        # Trust is independent of stance and of every demographic attribute.
        trust = round(rng.uniform01(seed, "custom-trust", ids[i]), 6)
        agents.append(
            {
                "id": ids[i],
                "index": i,
                "label": _label(i),
                "x": pts[i]["x"],
                "y": pts[i]["y"],
                "private_stance": stances[i],
                "initial_stance": stances[i],
                "trust": trust,
                "initial_trust": trust,
                "watch": watches[i],
                "community_id": comm_of[i],
                "role_brief": _role_brief(i, cfg),
                "class_group": groups[i],
            }
        )

    root_event = {
        "id": "E00-root",
        "round": 0,
        "actor_id": ROOT_ACTOR,
        "kind": "root",
        "text": cfg["topic"],
        "target_id": None,
        "parent_event_id": None,
        "stance": None,
        "origin": "user",
        "evidence_ids": [],
    }

    state: Dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA,
        "model_version": CUSTOM_MODEL_VERSION,
        "extension": SANDBOX_EXTENSION,
        "custom_schema": CUSTOM_SCHEMA,
        "scenario": CUSTOM_SCENARIO,
        "run_id": run_id,
        "branch_id": "root",
        "seed": seed,
        "n": n,
        "rounds": rounds,
        "round": 0,
        "mode": cfg["mode"],
        "config": cfg,
        "params": {
            "pressure": float(cfg["director"]["params"].get("pressure", 0.0))
            if cfg["director"]["kind"] == "spiral"
            else 0.0,
            "feedback": bool(cfg["director"]["params"].get("feedback", True)),
            "cooldown": int(cfg["director"]["params"].get("cooldown", 0)),
        },
        "agents": agents,
        "events": [root_event],
        "decisions": [],
        "history": [],
        "scheduled": [],
        "interventions": [],
        "lineage": {"parent_branch": None, "fork_round": None, "interventions": []},
        "revision": "",
    }
    return _seal_custom(state)


def _role_brief(index: int, cfg: Dict[str, Any]) -> str:
    """Short, authorised self-description.  No demographics, no hidden stance."""
    where = cfg.get("region") or "本地"
    return f"你是{where}的一位普通居民（编号 {_label(index)}），正在关注“{cfg['topic'][:40]}”这件事。"


# --------------------------------------------------------------------------
# view & metrics
# --------------------------------------------------------------------------


def visible_events(state: Dict[str, Any], agent: Dict[str, Any], rnd: int) -> List[Dict[str, Any]]:
    """Events this agent can see when deciding in round ``rnd`` (read-only)."""
    watch = set(agent["watch"])
    feedback = bool(state.get("params", {}).get("feedback", True))
    aid = agent["id"]
    out: List[Dict[str, Any]] = []
    for e in state["events"]:
        kind = e["kind"]
        if kind == "root":
            out.append(e)
            continue
        if kind in ("user_post", "external"):
            # exogenous: visible in its target round to its fixed audience only
            targets = e.get("targets")
            if e["round"] <= rnd and (targets is None or aid in targets):
                out.append(e)
            continue
        if e["round"] >= rnd:
            continue  # endogenous content is only visible from the next round on
        if not feedback and e["round"] == rnd - 1:
            continue  # feedback off: previous-round endogenous opinions are hidden
        if kind == "comment":
            # comments are on the public root post: visible to everyone
            out.append(e)
            continue
        if kind in ("reply", "quote"):
            if e["actor_id"] in watch or e["actor_id"] == aid or e.get("target_id") == aid:
                out.append(e)
            continue
        if kind in ("like", "repost"):
            if e["actor_id"] in watch:
                out.append(e)
            continue
    # de-duplicate, keep order by (round, id)
    seen = set()
    uniq = []
    for e in out:
        if e["id"] not in seen:
            seen.add(e["id"])
            uniq.append(e)
    uniq.sort(key=lambda e: (e["round"], e["id"]))
    return uniq


#: Which events may enter an agent's *perceived climate* (``q``).  Endogenous
#: speech (comment/reply/quote) carries a declared stance.  A stance-bearing
#: ``user_post`` counts too, exactly as a stance-bearing exogenous post does in
#: ``abm-1``: otherwise a user intervention could never move anyone's
#: probability, which would silently break the whole intervention lesson.
_JUDGEABLE_KINDS = ("comment", "reply", "quote", "user_post")


def _judgeable(e: Dict[str, Any]) -> bool:
    return e.get("kind") in _JUDGEABLE_KINDS and e.get("stance") in (SUPPORT, OPPOSE)


def _q_value(agent: Dict[str, Any], vis: Sequence[Dict[str, Any]]) -> float:
    mine = agent["private_stance"]
    same = 0
    judgeable = 0
    for e in vis:
        if not _judgeable(e):
            continue
        judgeable += 1
        if e.get("stance") == mine:
            same += 1
    if mine == "neutral":
        # A neutral resident has no side to feel safe with: q stays at 0.5
        return 0.5
    return (same + 1.0) / (judgeable + 2.0)


def _trust_histogram(agents: Sequence[Dict[str, Any]]) -> Tuple[float, float, List[Dict[str, Any]]]:
    """Aggregate-only trust summary (no per-agent mapping)."""
    n = len(agents)
    if n == 0:
        return 0.0, 0.0, []
    vals = [float(a.get("trust", 0.5)) for a in agents]
    deltas = [float(a.get("trust", 0.5)) - float(a.get("initial_trust", a.get("trust", 0.5))) for a in agents]
    bins_bounds = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0)]
    counts = [0] * 5
    for v in vals:
        idx = int(v / 0.2)
        if idx >= 5:
            idx = 4
        elif idx < 0:
            idx = 0
        counts[idx] += 1
    trust_bins = [
        {"bin": f"{lo:.1f}-{hi:.1f}", "lo": lo, "hi": hi, "count": counts[i]}
        for i, (lo, hi) in enumerate(bins_bounds)
    ]
    return round(sum(vals) / n, 6), round(sum(deltas) / n, 6), trust_bins


def _exposure_telemetry(state: Dict[str, Any], r: int) -> Dict[str, Any]:
    """Compute cumulative & per-round exposure / lurker / passive / active counts."""
    if r <= 0:
        return {
            "exposure_n": 0,
            "new_exposure_n": 0,
            "exposed_this_round_n": 0,
            "silent_lurker_n": 0,
            "passive_action_n": 0,
            "active_speech_n": 0,
            "active_among_exposed_n": 0,
            "passive_among_exposed_n": 0,
        }
    agents_by_id = {a["id"]: a for a in state["agents"]}
    dec_by_round: Dict[int, List[Dict[str, Any]]] = {}
    for d in state.get("decisions", []):
        dec_by_round.setdefault(int(d["round"]), []).append(d)

    cum_exposed: set = set()
    prev_exposed: set = set()
    round_exposed: set = set()
    for t in range(1, r + 1):
        prev_exposed = set(cum_exposed)
        t_exposed: set = set()
        decs = dec_by_round.get(t, [])
        seen_in_dec: set = set()
        for d in decs:
            aid = d["agent_id"]
            seen_in_dec.add(aid)
            exp_ids = d.get("exposure_ids")
            if isinstance(exp_ids, list):
                if any(eid != "E00-root" for eid in exp_ids):
                    t_exposed.add(aid)
            elif aid in agents_by_id:
                vis = visible_events(state, agents_by_id[aid], t)
                if any(e["id"] != "E00-root" for e in vis):
                    t_exposed.add(aid)
        # Fallback for any agent missing from dec_by_round (e.g., partial legacy data).
        if not seen_in_dec:
            for aid, ag in agents_by_id.items():
                vis = visible_events(state, ag, t)
                if any(e["id"] != "E00-root" for e in vis):
                    t_exposed.add(aid)
        cum_exposed |= t_exposed
        if t == r:
            round_exposed = t_exposed

    actions_r = {d["agent_id"]: d.get("action") for d in dec_by_round.get(r, [])}
    silent_lurker_n = sum(1 for aid in round_exposed if actions_r.get(aid) == "silent")
    passive_among_exposed_n = sum(1 for aid in round_exposed if actions_r.get(aid) in ("like", "repost"))
    active_among_exposed_n = sum(1 for aid in round_exposed if actions_r.get(aid) in ("comment", "reply", "quote"))
    passive_action_n = sum(1 for act in actions_r.values() if act in ("like", "repost"))
    active_speech_n = sum(1 for act in actions_r.values() if act in ("comment", "reply", "quote"))
    return {
        "exposure_n": len(cum_exposed),
        "new_exposure_n": len(cum_exposed - prev_exposed),
        "exposed_this_round_n": len(round_exposed),
        "silent_lurker_n": silent_lurker_n,
        "passive_action_n": passive_action_n,
        "active_speech_n": active_speech_n,
        "active_among_exposed_n": active_among_exposed_n,
        "passive_among_exposed_n": passive_among_exposed_n,
    }


def diffusion_edges(state: Dict[str, Any], rnd: Optional[int] = None) -> List[Dict[str, Any]]:
    """Directed edges of actual exposure delivery / replies / quotes / reposts / likes in ``rnd``.

    Explicitly distinct from static ``view.edges`` (``kind="observe"``).
    Uses only public actors and event kinds; contains no private state.
    """
    r = int(state["round"] if rnd is None else rnd)
    if r <= 0:
        return []
    by_id = {e["id"]: e for e in state["events"]}
    seen: set = set()
    out: List[Dict[str, Any]] = []

    def _add(src: str, tgt: str, kind: str) -> None:
        key = (src, tgt, kind, r)
        if key not in seen:
            seen.add(key)
            out.append({"source": src, "target": tgt, "kind": kind, "round": r})

    # 1) Explicit interaction & exogenous-delivery edges occurring in round r.
    for e in state["events"]:
        if int(e["round"]) != r:
            continue
        k = e["kind"]
        if k == "comment":
            _add(ROOT_ACTOR, e["actor_id"], "comment")
        elif k in ("reply", "quote", "like", "repost"):
            pe = by_id.get(e.get("parent_event_id") or "")
            src = pe["actor_id"] if pe else (e.get("target_id") or ROOT_ACTOR)
            _add(src, e["actor_id"], k)
        elif k in ("user_post", "external"):
            for tgt in e.get("targets") or []:
                _add(e["actor_id"], tgt, "exposure")

    # 2) Watch-mediated exposure delivery of round-(r-1) endogenous events into round r.
    feedback = bool(state.get("params", {}).get("feedback", True))
    if feedback and r >= 2:
        prev_evs = [
            e for e in state["events"]
            if int(e["round"]) == r - 1 and e["kind"] in ("comment", "reply", "quote", "like", "repost")
        ]
        if prev_evs:
            for a in state["agents"]:
                watch = set(a.get("watch") or [])
                aid = a["id"]
                for e in prev_evs:
                    if e["actor_id"] in watch and e["actor_id"] != aid:
                        _add(e["actor_id"], aid, "exposure")

    out.sort(key=lambda e: (e["round"], e["kind"], e["source"], e["target"]))
    return out


def round_metrics(state: Dict[str, Any], rnd: Optional[int] = None) -> Dict[str, Any]:
    r = int(state["round"] if rnd is None else rnd)
    n = int(state["n"])
    evs = [e for e in state["events"] if e["round"] == r]
    speech_evs = [e for e in evs if e["kind"] in ("comment", "reply", "quote")]
    speakers = sorted({e["actor_id"] for e in speech_evs})
    support_n = sum(1 for e in speech_evs if e.get("stance") == SUPPORT)
    neutral_n = sum(1 for e in speech_evs if e.get("stance") == "neutral")
    oppose_n = sum(1 for e in speech_evs if e.get("stance") == OPPOSE)
    has_prop = bool((state.get("config") or {}).get("proposition"))
    pub_rate = (support_n / len(speakers)) if (speakers and has_prop) else None
    pol_n = support_n + oppose_n
    trust_mean, trust_delta_mean, trust_bins = _trust_histogram(state["agents"])
    exp = _exposure_telemetry(state, r)
    exp_r = exp["exposed_this_round_n"]

    stance_counts: Dict[str, Optional[int]] = (
        {"support": support_n, "neutral": neutral_n, "oppose": oppose_n}
        if has_prop
        else {"support": None, "neutral": None, "oppose": None}
    )
    conditional_vs_raw: Dict[str, Optional[float]] = {
        "speaker_rate": round(len(speakers) / n, 6) if n else None,
        "exposed_speaker_rate": round(exp["active_among_exposed_n"] / exp_r, 6) if exp_r else None,
        "lurker_rate_given_exposed": round(exp["silent_lurker_n"] / exp_r, 6) if exp_r else None,
        "passive_rate_given_exposed": round(exp["passive_among_exposed_n"] / exp_r, 6) if exp_r else None,
        "engagement_rate_of_exposed": (
            round((exp["active_among_exposed_n"] + exp["passive_among_exposed_n"]) / exp_r, 6)
            if exp_r else None
        ),
        "public_support_rate_raw": round(pub_rate, 6) if pub_rate is not None else None,
        "public_support_rate_non_neutral": (
            round(support_n / pol_n, 6) if (has_prop and pol_n) else None
        ),
        "public_support_rate_of_population": (
            round(support_n / n, 6) if (has_prop and n) else None
        ),
    }

    out: Dict[str, Any] = {
        "population_n": n,
        "speaker_n": len(speakers),
        "support_speaker_n": support_n if has_prop else None,
        "public_support_rate": pub_rate,
        "comment_n": sum(1 for e in evs if e["kind"] == "comment"),
        "reply_n": sum(1 for e in evs if e["kind"] == "reply"),
        "like_n": sum(1 for e in evs if e["kind"] == "like"),
        "repost_n": sum(1 for e in evs if e["kind"] == "repost"),
        "quote_n": sum(1 for e in evs if e["kind"] == "quote"),
        # ---- v0.5.0 diffusion & aggregate policy-effect telemetry ----
        "exposure_n": exp["exposure_n"],
        "new_exposure_n": exp["new_exposure_n"],
        "silent_lurker_n": exp["silent_lurker_n"],
        "passive_action_n": exp["passive_action_n"],
        "active_speech_n": exp["active_speech_n"],
        "trust_mean": trust_mean,
        "trust_delta_mean": trust_delta_mean,
        "trust_bins": trust_bins,
        "stance_counts": stance_counts,
        "conditional_vs_raw": conditional_vs_raw,
    }
    return out


def public_event(e: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": e["id"],
        "round": e["round"],
        "actor_id": e["actor_id"],
        "kind": e["kind"],
        "text": e["text"],
        "target_id": e.get("target_id"),
        "parent_event_id": e.get("parent_event_id"),
        "stance": e.get("stance"),
        "origin": e.get("origin", "rule"),
        "evidence_ids": list(e.get("evidence_ids") or []),
    }


def make_view(state: Dict[str, Any]) -> Dict[str, Any]:
    """Student-safe projection of a custom world.  Never contains private state."""
    r = int(state["round"])
    evs = [e for e in state["events"] if e["round"] == r]
    spoken_by: Dict[str, str] = {}
    for e in evs:
        if e["kind"] in ("comment", "reply", "quote"):
            spoken_by.setdefault(e["actor_id"], e.get("stance"))
    node_stats, net_summary = _network_stats(state["agents"])
    net_summary["kind"] = ((state.get("config") or {}).get("network") or {}).get("kind", "random")
    nodes = [
        {
            "id": a["id"],
            "x": a["x"],
            "y": a["y"],
            "label": a["label"],
            "spoken": a["id"] in spoken_by,
            "public_stance": spoken_by.get(a["id"]),
            "community_id": node_stats[a["id"]]["community_id"],
            "degree": node_stats[a["id"]]["degree"],
            "is_bridge": node_stats[a["id"]]["is_bridge"],
        }
        for a in sorted(state["agents"], key=lambda a: a["id"])
    ]
    edges = sorted(
        (
            {"source": a["id"], "target": w, "kind": "observe"}
            for a in state["agents"]
            for w in a["watch"]
        ),
        key=lambda e: (e["source"], e["target"]),
    )
    events = [public_event(e) for e in sorted(evs, key=lambda e: (e["round"], e["id"]))]
    diff_edges = diffusion_edges(state, r)
    return {
        "run_id": state["run_id"],
        "branch_id": state["branch_id"],
        "round": r,
        "rounds": state["rounds"],
        "nodes": nodes,
        "edges": edges,
        "diffusion_edges": diff_edges,
        "network_summary": net_summary,
        "events": events,
        "metrics": round_metrics(state, r),
    }


def world_payload(state: Dict[str, Any]) -> Dict[str, Any]:
    """The W object returned by custom-world mutating ops."""
    return {
        "snapshot": state,
        "view": make_view(state),
        "world_revision": state.get("revision") or world_revision(state),
        "scenario": CUSTOM_SCENARIO,
        "mode": state.get("mode", "abm"),
    }


# --------------------------------------------------------------------------
# rule decisions (the offline behaviour model)
# --------------------------------------------------------------------------


def _rule_decision(
    state: Dict[str, Any], agent: Dict[str, Any], rnd: int, vis: Sequence[Dict[str, Any]],
    p_speak: float, allow_quote: bool = True,
) -> Dict[str, Any]:
    """Decide one agent's rule action for this round (no mutation)."""
    seed = int(state["seed"])
    aid = agent["id"]
    draw = rng.uniform01(seed, "custom-speak", rnd, aid)
    has_prop = bool((state.get("config") or {}).get("proposition"))
    speaks = draw < p_speak
    if not speaks:
        # maybe like / repost / quote a visible speech
        candidates = [e for e in vis if e["kind"] in ("comment", "reply", "quote") and e["actor_id"] != aid]
        if candidates:
            pick = candidates[rng.randint_below(len(candidates), seed, "custom-pick", rnd, aid)]
            u = rng.uniform01(seed, "custom-engage", rnd, aid)
            if u < RULE_LIKE_P:
                return {"action": "like", "parent_event_id": pick["id"], "text": "", "stance": None,
                        "draw": draw, "p": p_speak}
            if u < RULE_LIKE_P + RULE_REPOST_P:
                return {"action": "repost", "parent_event_id": pick["id"], "text": "", "stance": None,
                        "draw": draw, "p": p_speak}
            if allow_quote and u < RULE_LIKE_P + RULE_REPOST_P + RULE_QUOTE_P:
                return {"action": "quote", "parent_event_id": pick["id"],
                        "text": _rule_text(seed, rnd, aid, agent["private_stance"]),
                        "stance": agent["private_stance"] if has_prop else None,
                        "draw": draw, "p": p_speak}
        return {"action": "silent", "parent_event_id": None, "text": "", "stance": None,
                "draw": draw, "p": p_speak}

    # speaks: reply to a visible speech, or comment on the root
    replies = [e for e in vis if e["kind"] in ("comment", "reply", "quote") and e["actor_id"] != aid]
    if replies and rng.uniform01(seed, "custom-reply?", rnd, aid) < RULE_REPLY_P:
        pick = replies[rng.randint_below(len(replies), seed, "custom-pick-reply", rnd, aid)]
        return {"action": "reply", "parent_event_id": pick["id"],
                "text": _rule_text(seed, rnd, aid, agent["private_stance"]),
                "stance": agent["private_stance"] if has_prop else None,
                "draw": draw, "p": p_speak}
    return {"action": "comment", "parent_event_id": "E00-root",
            "text": _rule_text(seed, rnd, aid, agent["private_stance"]),
            "stance": agent["private_stance"] if has_prop else None,
            "draw": draw, "p": p_speak}


def _rule_text(seed: int, rnd: int, aid: str, stance: str) -> str:
    opts = _CUSTOM_TEXT.get(stance, _CUSTOM_TEXT["neutral"])
    return opts[rng.randint_below(len(opts), seed, "custom-text", rnd, aid)]


def _speak_probability(state: Dict[str, Any], agent: Dict[str, Any], vis: Sequence[Dict[str, Any]]) -> float:
    q = _q_value(agent, vis)
    pressure = float(state.get("params", {}).get("pressure", 0.0))
    base = RULE_BASE_SPEAK
    p = sigmoid(math.log(base / (1.0 - base)) + pressure * (2.0 * q - 1.0))
    return num(p) or 0.0


def _cooldown_blocked(state: Dict[str, Any], aid: str, rnd: int) -> bool:
    c = int(state.get("params", {}).get("cooldown", 0) or 0)
    if c <= 0:
        return False
    lo = max(0, rnd - c)
    for d in state.get("decisions", []):
        if d["agent_id"] == aid and d.get("action") in ("comment", "reply", "quote") and lo <= d["round"] < rnd:
            return True
    return False


# --------------------------------------------------------------------------
# event construction from a decided action
# --------------------------------------------------------------------------


_KIND_PREFIX = {
    "comment": "CO",
    "reply": "RP",
    "like": "LK",
    "repost": "RT",
    "quote": "QT",
    "user_post": "UP",
}


def _event_id(rnd: int, kind: str, actor_id: str, seq: int) -> str:
    prefix = _KIND_PREFIX.get(kind, kind[:2].upper())
    return f"E{rnd:02d}-{prefix}-{actor_id}-{seq:03d}"


def _apply_actions(
    state: Dict[str, Any],
    rnd: int,
    planned: List[Dict[str, Any]],
    origin_for: Dict[str, str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Turn planned actions (one per agent, deterministic order) into events.

    ``planned`` items: {agent_id, action, parent_event_id, text, stance,
    stance_delta, trust_delta, evidence_ids, origin, task_id?}.
    Returns ``(new_events, decisions)``; does not mutate ``state``.
    """
    events_by_id = {e["id"]: e for e in state["events"]}
    new_events: List[Dict[str, Any]] = []
    decisions: List[Dict[str, Any]] = []
    seq = 0
    for item in sorted(planned, key=lambda x: x["agent_id"]):
        aid = item["agent_id"]
        agent = next(a for a in state["agents"] if a["id"] == aid)
        action = item["action"]
        parent_id = item.get("parent_event_id")
        parent = events_by_id.get(parent_id) if parent_id else None
        text = item.get("text") or ""
        stance = item.get("stance")
        if action == "silent":
            decisions.append({"agent_id": aid, "round": rnd, "action": "silent", "event_id": None,
                              "origin": item.get("origin", "rule"), "stance": None,
                              "probability": item.get("p"), "draw": item.get("draw"),
                              "exposure_ids": list(item.get("exposure_ids")) if item.get("exposure_ids") is not None else None,
                              "stance_delta": 0.0, "trust_delta": 0.0, "task_id": item.get("task_id")})
            continue
        seq += 1
        eid = _event_id(rnd, action, aid, seq)
        ev: Dict[str, Any] = {
            "id": eid,
            "round": rnd,
            "actor_id": aid,
            "kind": action,
            "text": text,
            "target_id": parent["actor_id"] if parent else None,
            "parent_event_id": parent_id,
            "stance": stance if action in ("comment", "reply", "quote") else None,
            "origin": item.get("origin", "rule"),
            "evidence_ids": list(item.get("evidence_ids") or []),
        }
        new_events.append(ev)
        decisions.append({"agent_id": aid, "round": rnd, "action": action, "event_id": eid,
                          "origin": item.get("origin", "rule"),
                          "stance": ev["stance"],
                          "probability": item.get("p"), "draw": item.get("draw"),
                          "exposure_ids": list(item.get("exposure_ids")) if item.get("exposure_ids") is not None else None,
                          "stance_delta": item.get("stance_delta", 0.0),
                          "trust_delta": item.get("trust_delta", 0.0),
                          "applied_scale": item.get("applied_scale"),
                          "task_id": item.get("task_id")})
    return new_events, decisions


def _apply_state_updates(state: Dict[str, Any], decisions: Sequence[Dict[str, Any]], rnd: int) -> None:
    """Apply bounded stance/trust changes proposed by model intents (mutates ``state``)."""
    for d in decisions:
        sd = float(d.get("stance_delta") or 0.0)
        td = float(d.get("trust_delta") or 0.0)
        if sd == 0.0 and td == 0.0:
            continue
        agent = next(a for a in state["agents"] if a["id"] == d["agent_id"])
        old_stance = agent["private_stance"]
        old_trust = float(agent.get("trust", 0.5))
        new_stance = old_stance
        if sd != 0.0:
            # move one step along oppose <-> neutral <-> support
            order = [OPPOSE, "neutral", SUPPORT]
            idx = order.index(old_stance) if old_stance in order else 1
            idx = max(0, min(2, idx + (1 if sd > 0 else -1)))
            new_stance = order[idx]
        new_trust = clamp(old_trust + td, MIN_TRUST, MAX_TRUST)
        if new_stance != old_stance or abs(new_trust - old_trust) > 1e-12:
            agent["private_stance"] = new_stance
            agent["trust"] = new_trust
            state.setdefault("state_updates", []).append(
                {
                    "agent_id": d["agent_id"],
                    "round": rnd,
                    "old_stance": old_stance,
                    "new_stance": new_stance,
                    "old_trust": old_trust,
                    "new_trust": new_trust,
                    "stance_delta_requested": sd,
                    "trust_delta_requested": td,
                    "applied_delta_scale": d.get("applied_scale"),
                    "origin": d.get("origin"),
                    "event_id": d.get("event_id"),
                }
            )


def _inject_due(state: Dict[str, Any], rnd: int) -> None:
    """Move scheduled user events due at ``rnd`` into the event log (once)."""
    still: List[Dict[str, Any]] = []
    for s in state.get("scheduled", []):
        if s.get("effective_round") != rnd:
            still.append(s)
            continue
        if any(e.get("id") == s["event_id"] for e in state["events"]):
            continue  # already applied once
        actor = s.get("actor_id") or USER_ACTOR
        ev = {
            "id": s["event_id"],
            "round": rnd,
            "actor_id": actor,
            "kind": "user_post",
            "text": s["text"],
            "target_id": None,
            "parent_event_id": s.get("parent_event_id"),
            "stance": s.get("stance"),
            "origin": "user",
            "evidence_ids": [],
            "targets": list(s.get("targets") or []),
        }
        state["events"].append(ev)
    state["scheduled"] = still


def _advance(state: Dict[str, Any], rnd: int, planned: List[Dict[str, Any]],
             events_by_agent: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Shared commit: inject user events, apply actions, update state, seal."""
    new = copy.deepcopy(state)
    new.pop("checksum", None)
    new["agents"] = sorted(new["agents"], key=lambda a: a["id"])
    _inject_due(new, rnd)
    # rule/planned decisions were computed against the pre-injection view; that
    # is intentional: user events injected this round become visible in the
    # *next* round's decision, exactly like an exogenous post.
    new_events, decisions = _apply_actions(new, rnd, planned, events_by_agent)
    new_events.sort(key=lambda e: (e["round"], e["id"]))
    new["events"].extend(new_events)
    new["decisions"].extend(decisions)
    _apply_state_updates(new, decisions, rnd)
    new["round"] = rnd
    m = round_metrics(new, rnd)
    new["history"].append({"round": rnd, **{k: m[k] for k in m}})
    return _seal_custom(new)


def step_abm(state: Dict[str, Any]) -> Dict[str, Any]:
    """Advance an ``abm`` custom world exactly one round (offline rules)."""
    if not is_custom(state):
        raise invalid_snapshot("not a custom world snapshot")
    if state.get("mode") != "abm":
        raise unsupported(
            f"step() only advances abm custom worlds; mode={state.get('mode')!r} must use "
            "prepare_round -> get_agent_context -> submit_action_intents -> commit_round"
        )
    rnd = int(state["round"]) + 1
    if rnd > int(state["rounds"]):
        raise out_of_range(
            f"simulation already at round {state['round']} of {state['rounds']}"
        )
    view_state = state_with_due(state, rnd)
    planned: List[Dict[str, Any]] = []
    for agent in sorted(state["agents"], key=lambda a: a["id"]):
        vis = visible_events(view_state, agent, rnd)
        p = _speak_probability(view_state, agent, vis)
        blocked = _cooldown_blocked(view_state, agent["id"], rnd)
        d = _rule_decision(view_state, agent, rnd, vis, 0.0 if blocked else p, allow_quote=not blocked)
        d["agent_id"] = agent["id"]
        d["origin"] = "rule"
        d["stance_delta"] = 0.0
        d["trust_delta"] = 0.0
        d["exposure_ids"] = [e["id"] for e in vis]
        planned.append(d)
    return _advance(state, rnd, planned, {})


def state_with_due(state: Dict[str, Any], rnd: int) -> Dict[str, Any]:
    """A read-only copy with scheduled user events due at ``rnd`` injected."""
    if not any(s.get("effective_round") == rnd for s in state.get("scheduled", [])):
        return state
    tmp = copy.deepcopy(state)
    _inject_due(tmp, rnd)
    return tmp


# --------------------------------------------------------------------------
# plan / batch (P and B): self-contained sealed objects
# --------------------------------------------------------------------------


def _plan_body(plan: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in plan.items() if k != "plan_checksum"}


def _seal_plan(plan: Dict[str, Any]) -> Dict[str, Any]:
    plan["plan_checksum"] = _digest(_plan_body(plan))
    return plan


def _batch_body(batch: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in batch.items() if k != "batch_checksum"}


def _seal_batch(batch: Dict[str, Any]) -> Dict[str, Any]:
    batch["batch_checksum"] = _digest(_batch_body(batch))
    return batch


def _check_plan(plan: Any, state: Dict[str, Any], require_round: Optional[int] = None) -> Dict[str, Any]:
    if not isinstance(plan, dict) or not isinstance(plan.get("plan_id"), str):
        raise WflError("STALE_PLAN", "plan is missing or malformed", False)
    if _digest(_plan_body(plan)) != plan.get("plan_checksum"):
        raise WflError("STALE_PLAN", "plan checksum mismatch (tampered or truncated)", False)
    rev = state.get("revision") or world_revision(state)
    if plan.get("base_revision") != rev:
        raise WflError(
            "STALE_PLAN",
            "plan was prepared for a different world_revision; the world has changed since",
            False,
        )
    if plan.get("base_checksum") != state.get("checksum"):
        raise WflError("STALE_PLAN", "plan does not belong to this snapshot", False)
    if require_round is not None and plan.get("round") != require_round:
        raise WflError("STALE_PLAN", "plan targets a different round", False)
    return plan


def _check_batch(batch: Any, plan: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(batch, dict) or not isinstance(batch.get("batch_id"), str):
        raise WflError("STALE_PLAN", "batch is missing or malformed", False)
    if _digest(_batch_body(batch)) != batch.get("batch_checksum"):
        raise WflError("STALE_PLAN", "batch checksum mismatch (tampered or truncated)", False)
    if batch.get("plan_id") != plan["plan_id"]:
        raise WflError("STALE_PLAN", "batch was submitted for a different plan", False)
    return batch


# --------------------------------------------------------------------------
# prepare_round
# --------------------------------------------------------------------------


def prepare_round(state: Dict[str, Any], world_rev: Any, action_id: Any, limit: Any) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("prepare_round is only for custom worlds")
    mode = state.get("mode")
    if mode not in ("hybrid", "agency"):
        raise WflError(
            "UNSUPPORTED",
            f"prepare_round is only for hybrid/agency custom worlds; this world is mode={mode!r}",
            False,
        )
    if not isinstance(world_rev, str) or world_rev != (state.get("revision") or world_revision(state)):
        raise WflError("STALE_PLAN", "world_revision does not match the snapshot", False)
    if not isinstance(action_id, str) or not action_id:
        raise bad_request("payload.action_id must be a non-empty string")
    rnd = int(state["round"]) + 1
    if rnd > int(state["rounds"]):
        raise out_of_range(f"simulation already at round {state['round']} of {state['rounds']}")
    cap = int(state.get("config", {}).get("llm_per_round", 0))
    limit_i = _int(limit, "payload.limit", 0, cap)

    seed = int(state["seed"])
    view_state = state_with_due(state, rnd)
    # ---- 1. freeze: precompute every agent's visible set, rule decision & probability
    per_agent: Dict[str, Dict[str, Any]] = {}
    for agent in sorted(state["agents"], key=lambda a: a["id"]):
        aid = agent["id"]
        vis = visible_events(view_state, agent, rnd)
        p = _speak_probability(view_state, agent, vis)
        blocked = _cooldown_blocked(view_state, aid, rnd)
        rule = _rule_decision(view_state, agent, rnd, vis, 0.0 if blocked else p, allow_quote=not blocked)
        per_agent[aid] = {
            "visible_event_ids": [e["id"] for e in vis],
            "p": p,
            "rule": rule,
            "has_exposure": bool(vis),
        }

    # ---- 2. candidate selection
    ids = [a["id"] for a in sorted(state["agents"], key=lambda a: a["id"])]
    if mode == "agency":
        # fair rotation over ALL authorised agents with legal exposure; never
        # pre-filtered by expression probability (silent people get a chance).
        eligible = [aid for aid in ids if per_agent[aid]["has_exposure"]]
        offset = (rnd - 1) * max(1, limit_i) % max(1, len(eligible)) if eligible else 0
        rotated = eligible[offset:] + eligible[:offset] if eligible else []
        chosen = rotated[:limit_i]
    else:  # hybrid: opportunity sampling weighted by expression probability
        pool = [aid for aid in ids if per_agent[aid]["has_exposure"]]
        weights = [max(per_agent[aid]["p"], 1e-9) for aid in pool]
        chosen = _weighted_sample_without_replacement(pool, weights, limit_i, seed, "plan-pick", rnd)

    chosen_set = set(chosen)
    tasks = []
    for k, aid in enumerate(chosen):
        tasks.append(
            {
                "task_id": f"T{rnd:02d}-{k + 1:02d}-{aid}",
                "agent_id": aid,
                "context_id": f"C{rnd:02d}-{k + 1:02d}-{aid}",
            }
        )

    plan = {
        "plan_id": f"P-{state['run_id']}-{rnd:02d}-{_digest([state.get('checksum'), rnd, action_id])[:10]}",
        "extension": SANDBOX_EXTENSION,
        "round": rnd,
        "base_revision": state.get("revision") or world_revision(state),
        "base_checksum": state.get("checksum"),
        "mode": mode,
        "action_id": action_id,
        "limit": limit_i,
        "tasks": tasks,
        "rule_agent_n": len(ids) - len(tasks),
        "agents": per_agent,
    }
    _seal_plan(plan)
    return {
        "plan": plan,
        "plan_id": plan["plan_id"],
        "base_revision": plan["base_revision"],
        "round": rnd,
        "tasks": [{"task_id": t["task_id"], "agent_id": t["agent_id"]} for t in tasks],
        "rule_agent_n": plan["rule_agent_n"],
        "warnings": [],
    }


def _weighted_sample_without_replacement(
    pool: List[str], weights: List[float], k: int, seed: int, *addr: Any
) -> List[str]:
    """Deterministic Efraimidis-Spirakis weighted sampling without replacement."""
    if k <= 0 or not pool:
        return []
    if k >= len(pool):
        return list(pool)
    keyed = []
    for aid, w in zip(pool, weights):
        u = max(rng.uniform01(seed, *addr, aid), 1e-300)
        keyed.append((math.log(u) / max(w, 1e-12), aid))
    keyed.sort(key=lambda t: (-t[0], t[1]))
    chosen = {aid for _, aid in keyed[:k]}
    return [aid for aid in pool if aid in chosen]


# --------------------------------------------------------------------------
# get_agent_context
# --------------------------------------------------------------------------


def get_agent_context(
    state: Dict[str, Any], plan: Any, task_id: Any, max_visible_events: Any = None
) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("get_agent_context is only for custom worlds")
    plan = _check_plan(plan, state)
    if not isinstance(task_id, str) or not task_id:
        raise bad_request("payload.task_id must be a non-empty string")
    if max_visible_events is not None:
        if isinstance(max_visible_events, bool) or not isinstance(max_visible_events, int):
            raise bad_request("payload.max_visible_events must be an integer or null")
        if max_visible_events < 1:
            raise out_of_range("payload.max_visible_events must be >= 1")
    task = next((t for t in plan["tasks"] if t["task_id"] == task_id), None)
    if task is None:
        raise WflError("INVALID_INTENT", f"task_id {task_id!r} is not part of this plan", False)
    aid = task["agent_id"]
    agent = next(a for a in state["agents"] if a["id"] == aid)
    info = plan["agents"][aid]
    vis_ids = list(info["visible_event_ids"])
    view_state = state_with_due(state, int(plan["round"]))
    by_id = {e["id"]: e for e in view_state["events"]}
    visible_events_list = [by_id[i] for i in vis_ids if i in by_id]
    sources = list((state.get("config") or {}).get("sources") or [])
    source_ids = [s["id"] for s in sources]

    # memories: the agent's own most recent visible experiences (max 8), text only
    mem = [
        {"id": e["id"], "text": _short(e.get("text", ""), 80)}
        for e in visible_events_list[-8:]
        if e.get("text")
    ]

    # ---- optional projection cap (backward compatible; default = no cap) ----
    # Ordering contract (also documented in docs/V2.1-SANDBOX.md §4):
    #   visible_events : chronological ASCENDING by (round, id) -- the newest
    #                    visible event is LAST when uncapped (or when the cap
    #                    has room left after pinned events).  When a cap is
    #                    applied, every root/user_post/external event is always
    #                    kept (pinned), even if len(pinned) > max_visible_events
    #                    -- pinned events are NEVER dropped to satisfy the cap.
    #                    In that case visible_events_included_n exceeds the cap
    #                    and visible_events_cap_exceeded_by_pinned is True.
    #                    Remaining slots (max(0, cap - len(pinned))) are filled
    #                    with the most recent non-pinned events; the output
    #                    stays chronological ascending.
    #   memories       : the agent's own most recent <=8 visible text events,
    #                    chronological ASCENDING (newest last).
    # `visible_event_ids` (top level) is ALWAYS the full list, so an intent
    # may cite any visible event even if its text was capped out of model_input.
    # `latest_event_id` is always the newest visible event overall.
    total_visible = len(visible_events_list)
    cap = max_visible_events
    pinned_ids: List[str] = []
    included = visible_events_list
    truncated = False
    cap_exceeded_by_pinned = False
    if cap is not None and total_visible > cap:
        pinned = [
            e for e in visible_events_list
            if e["kind"] in ("root", "user_post", "external")
        ]
        pinned_ids = [e["id"] for e in pinned]
        pinned_set = set(pinned_ids)
        rest = [e for e in visible_events_list if e["id"] not in pinned_set]
        cap_exceeded_by_pinned = len(pinned) > cap
        room = max(0, cap - len(pinned))
        keep_rest = rest[-room:] if room > 0 else []
        keep_ids = pinned_set | {e["id"] for e in keep_rest}
        included = [e for e in visible_events_list if e["id"] in keep_ids]
        truncated = len(included) < total_visible

    own_stance = agent["private_stance"]
    own_trust = float(agent.get("trust", 0.5))
    # The brief is authorised for the model: it may know the agent's own current
    # leaning (a person knows what they think) but never anyone else's, never
    # the population distribution.
    own_brief = (
        f"你目前的私下态度是：{_stance_zh(own_stance)}；对相关方面的信任约为 {own_trust:.2f}（0-1）。"
        "你可以改变想法，也可以保持沉默。"
    )
    has_prop = bool((state.get("config") or {}).get("proposition"))
    allowed = list(ACTIONS)
    model_input = {
        "topic": state["config"]["topic"],
        "proposition": state["config"].get("proposition"),
        "role_brief": agent.get("role_brief") or f"你是居民 {agent['label']}。",
        "own_state_brief": own_brief,
        "visible_events": [
            {"id": e["id"], "text": _short(e.get("text", ""), 300)}
            for e in included
        ],
        "memories": mem,
        "sources": [{"id": s["id"], "text": _short(s["text"], 300)} for s in sources],
        "allowed_actions": allowed,
    }
    return {
        "task_id": task_id,
        "agent_id": aid,
        "context_id": task["context_id"],
        "allowed_actions": allowed,
        "visible_event_ids": vis_ids,
        "visible_source_ids": source_ids,
        "model_input": model_input,
        "round": plan["round"],
        "has_proposition": has_prop,
        # ---- additive metadata (v0.4.1): ordering + optional cap ----
        "visible_event_total_n": total_visible,
        "visible_events_included_n": len(included),
        "visible_events_truncated": truncated,
        "visible_events_order": "chronological_ascending",
        "memories_order": "chronological_ascending",
        "pinned_event_ids": pinned_ids,
        "visible_events_cap_exceeded_by_pinned": cap_exceeded_by_pinned,
        "latest_event_id": visible_events_list[-1]["id"] if visible_events_list else None,
        "warnings": [],
    }


def _stance_zh(stance: Any) -> str:
    return {SUPPORT: "支持", OPPOSE: "反对", "neutral": "中立/未定"}.get(stance, "中立/未定")


def _short(text: Any, limit: int) -> str:
    t = str(text or "").replace("\n", " ").strip()
    return t if len(t) <= limit else t[: limit - 1] + "…"


# --------------------------------------------------------------------------
# submit_action_intents
# --------------------------------------------------------------------------

FALLBACK_REASONS = ("timeout", "budget", "invalid_output", "unavailable", "cancelled", "blocked")
RESULT_FIELDS = ("task_id", "context_id", "status", "origin", "intent", "reason")
INTENT_FIELDS = ("action", "parent_event_id", "text", "stance", "stance_delta", "trust_delta", "evidence_ids")


def _validate_intent(
    state: Dict[str, Any], plan: Dict[str, Any], task: Dict[str, Any], intent: Any
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate one intent; returns (normalised_intent, None) or (None, reason)."""
    aid = task["agent_id"]
    info = plan["agents"][aid]
    agent = next(a for a in state["agents"] if a["id"] == aid)
    vis_ids = set(info["visible_event_ids"])
    by_id = {e["id"]: e for e in state["events"]}
    source_ids = {s["id"] for s in (state.get("config") or {}).get("sources") or []}
    has_prop = bool((state.get("config") or {}).get("proposition"))

    if not isinstance(intent, dict):
        return None, "invalid_output"
    for k in INTENT_FIELDS:
        if k not in intent:
            return None, "invalid_output"
    action = intent["action"]
    if not isinstance(action, str) or action not in ACTIONS:
        return None, "invalid_output"
    text = intent["text"]
    if not isinstance(text, str):
        return None, "invalid_output"
    parent = intent["parent_event_id"]
    stance = intent["stance"]
    sd = intent["stance_delta"]
    td = intent["trust_delta"]
    evidence = intent["evidence_ids"]

    if isinstance(sd, bool) or not isinstance(sd, (int, float)) or not math.isfinite(float(sd)):
        return None, "invalid_output"
    if isinstance(td, bool) or not isinstance(td, (int, float)) or not math.isfinite(float(td)):
        return None, "invalid_output"
    sd = float(sd)
    td = float(td)
    if abs(sd) > DELTA_LIMIT + 1e-9 or abs(td) > DELTA_LIMIT + 1e-9:
        return None, "invalid_output"
    if not has_prop and sd != 0.0:
        return None, "invalid_output"
    if not isinstance(evidence, list) or any(not isinstance(x, str) for x in evidence):
        return None, "invalid_output"
    if any(x not in vis_ids and x not in source_ids for x in evidence):
        return None, "invalid_output"
    if stance not in (SUPPORT, OPPOSE, "neutral", None):
        return None, "invalid_output"

    if action == "silent":
        if parent is not None or text != "":
            return None, "invalid_output"
        if stance is not None:
            return None, "invalid_output"
        return {"action": "silent", "parent_event_id": None, "text": "", "stance": None,
                "stance_delta": 0.0, "trust_delta": td, "evidence_ids": list(evidence)}, None

    if action == "comment":
        if parent != "E00-root":
            return None, "invalid_output"
    else:
        if not isinstance(parent, str) or parent not in vis_ids:
            return None, "invalid_output"
        pe = by_id.get(parent)
        if pe is None or pe["round"] > plan["round"] - 1:
            return None, "invalid_output"
        if pe.get("actor_id") == aid:
            return None, "invalid_output"  # no self-reply / self-like
        if action in ("like", "repost"):
            if pe["kind"] not in ("comment", "reply", "quote", "root", "user_post"):
                return None, "invalid_output"
        elif pe["kind"] not in ("comment", "reply", "quote", "root", "user_post"):
            return None, "invalid_output"

    if action in ("like", "repost"):
        if text != "" or stance is not None:
            return None, "invalid_output"
    else:
        if not (1 <= len(text) <= MAX_TEXT_LEN):
            return None, "invalid_output"
        if stance is None and has_prop:
            return None, "invalid_output"
        if stance is not None and not has_prop:
            return None, "invalid_output"

    return {"action": action, "parent_event_id": parent, "text": text,
            "stance": stance if action not in ("like", "repost") else None,
            "stance_delta": sd, "trust_delta": td, "evidence_ids": list(evidence)}, None


def submit_action_intents(state: Dict[str, Any], plan: Any, results: Any) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("submit_action_intents is only for custom worlds")
    plan = _check_plan(plan, state)
    if not isinstance(results, list):
        raise bad_request("payload.results must be an array")
    tasks = {t["task_id"]: t for t in plan["tasks"]}
    seen: Dict[str, Any] = {}
    for r in results:
        if not isinstance(r, dict):
            raise WflError("INVALID_INTENT", "each result must be a JSON object", False)
        tid = r.get("task_id")
        if not isinstance(tid, str) or tid not in tasks:
            raise WflError("INVALID_INTENT", f"unknown task_id {tid!r}", False)
        if tid in seen:
            raise WflError("INVALID_INTENT", f"duplicate task_id {tid!r}", False)
        seen[tid] = r
    if len(seen) != len(tasks):
        missing = sorted(set(tasks) - set(seen))
        raise WflError(
            "INVALID_INTENT",
            f"results are missing {len(missing)} task(s): {missing[:5]}",
            False,
        )

    accepted: List[str] = []
    fallbacks: List[Dict[str, Any]] = []
    intents: Dict[str, Dict[str, Any]] = {}
    origins: Dict[str, str] = {}
    for tid in sorted(tasks):
        r = seen[tid]
        task = tasks[tid]
        for f in RESULT_FIELDS:
            if f not in r:
                raise WflError("INVALID_INTENT", f"result {tid} is missing field {f!r}", False)
        status = r["status"]
        origin = r["origin"]
        if status not in ("ok", "fallback"):
            raise WflError("INVALID_INTENT", f"result {tid} has invalid status {status!r}", False)
        if status == "fallback":
            if origin != "rule" or r["intent"] is not None or r["reason"] not in FALLBACK_REASONS:
                raise WflError("INVALID_INTENT", f"fallback result {tid} is malformed", False)
            if r["context_id"] is not None and r["context_id"] != task["context_id"]:
                raise WflError("INVALID_INTENT", f"result {tid} has a foreign context_id", False)
            fallbacks.append({"task_id": tid, "reason": r["reason"]})
            origins[tid] = "rule"
            continue
        # status == ok
        if origin not in ("deepseek", "mock") or r["reason"] is not None:
            raise WflError("INVALID_INTENT", f"ok result {tid} must have origin deepseek|mock and reason null", False)
        if r["context_id"] != task["context_id"]:
            raise WflError("INVALID_INTENT", f"result {tid} has a context_id that does not match its task", False)
        intent, reason = _validate_intent(state, plan, task, r["intent"])
        if intent is None:
            fallbacks.append({"task_id": tid, "reason": reason or "invalid_output"})
            origins[tid] = "rule"
            continue
        intents[tid] = intent
        origins[tid] = origin
        accepted.append(tid)

    batch = {
        "batch_id": f"B-{plan['plan_id']}",
        "plan_id": plan["plan_id"],
        "round": plan["round"],
        "base_revision": plan["base_revision"],
        "base_checksum": plan["base_checksum"],
        "results": [seen[t] for t in sorted(seen)],
        "accepted_task_ids": accepted,
        "fallbacks": fallbacks,
        "intents": intents,
        "origins": origins,
    }
    _seal_batch(batch)
    return {"batch": batch, "batch_id": batch["batch_id"], "accepted_task_ids": accepted,
            "fallbacks": fallbacks, "warnings": []}


# --------------------------------------------------------------------------
# commit_round
# --------------------------------------------------------------------------


def commit_round(state: Dict[str, Any], plan: Any, batch: Any, action_id: Any) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("commit_round is only for custom worlds")
    if not isinstance(action_id, str) or not action_id:
        raise bad_request("payload.action_id must be a non-empty string")
    plan = _check_plan(plan, state)
    batch = _check_batch(batch, plan)
    if not isinstance(batch.get("results"), list) or not isinstance(batch.get("intents"), dict):
        raise WflError("STALE_PLAN", "batch content is incomplete", False)
    if action_id != plan.get("action_id"):
        raise WflError(
            "CONFLICT",
            "action_id does not match the action the plan was prepared for",
            False,
        )
    rnd = int(plan["round"])
    mode = plan.get("mode")
    damping = RULE_AGENCY_DAMPING if mode == "agency" else RULE_DAMPING

    # Re-validate every stored intent against the frozen plan; a batch that no
    # longer matches is rejected as a whole.
    tasks = {t["task_id"]: t for t in plan["tasks"]}
    intents: Dict[str, Dict[str, Any]] = batch["intents"]
    origins: Dict[str, str] = batch.get("origins") or {}
    for tid in intents:
        if tid not in tasks:
            raise WflError("STALE_PLAN", f"batch contains unknown task {tid!r}", False)
        task = tasks[tid]
        normalised, reason = _validate_intent(state, plan, task, intents[tid])
        if normalised is None:
            raise WflError(
                "STALE_PLAN",
                f"batch intent for task {tid!r} is no longer valid ({reason}); re-submit intents",
                False,
            )
        intents[tid] = normalised

    planned: List[Dict[str, Any]] = []
    outcomes: List[Dict[str, Any]] = []
    counts = {"deepseek": 0, "mock": 0, "rule": 0, "fallback": 0}
    for agent in sorted(state["agents"], key=lambda a: a["id"]):
        aid = agent["id"]
        info = plan["agents"][aid]
        task = next((t for t in plan["tasks"] if t["agent_id"] == aid), None)
        if task is not None and task["task_id"] in intents:
            it = intents[task["task_id"]]
            origin = origins.get(task["task_id"], "rule")
            if origin not in ("deepseek", "mock"):
                origin = "rule"
            item = {
                "agent_id": aid,
                "action": it["action"],
                "parent_event_id": it.get("parent_event_id"),
                "text": it.get("text") or "",
                "stance": it.get("stance"),
                "stance_delta": round(float(it.get("stance_delta") or 0.0) * damping, 6),
                "trust_delta": round(float(it.get("trust_delta") or 0.0) * damping, 6),
                "evidence_ids": list(it.get("evidence_ids") or []),
                "origin": origin,
                "task_id": task["task_id"],
                "applied_scale": damping,
                "exposure_ids": list(info.get("visible_event_ids") or []),
            }
            counts[origin] += 1
            planned.append(item)
            outcomes.append({"task_id": task["task_id"], "agent_id": aid, "action": it["action"],
                             "event_id": None, "origin": origin})
            continue
        if task is not None:
            # task exists but fell back -> rule decision, counted as fallback AND rule
            counts["fallback"] += 1
        counts["rule"] += 1
        rule = info["rule"]
        item = {
            "agent_id": aid,
            "action": rule["action"],
            "parent_event_id": rule.get("parent_event_id"),
            "text": rule.get("text") or "",
            "stance": rule.get("stance"),
            "stance_delta": 0.0,
            "trust_delta": 0.0,
            "evidence_ids": [],
            "origin": "rule",
            "task_id": task["task_id"] if task else None,
            "p": rule.get("p"),
            "draw": rule.get("draw"),
            "exposure_ids": list(info.get("visible_event_ids") or []),
        }
        planned.append(item)
        if task is not None:
            outcomes.append({"task_id": task["task_id"], "agent_id": aid, "action": rule["action"],
                             "event_id": None, "origin": "rule"})

    new_state = _advance(state, rnd, planned, {})
    # fill outcome event_ids from the decisions just committed
    ev_by_agent = {d["agent_id"]: d.get("event_id") for d in new_state["decisions"] if d["round"] == rnd}
    for o in outcomes:
        o["event_id"] = ev_by_agent.get(o["agent_id"])
    out = world_payload(new_state)
    out.update({
        "plan_id": plan["plan_id"],
        "batch_id": batch["batch_id"],
        "counts": counts,
        "outcomes": outcomes,
        "warnings": [],
    })
    return out


# --------------------------------------------------------------------------
# inject_user_event
# --------------------------------------------------------------------------


def inject_user_event(
    state: Dict[str, Any], world_rev: Any, action_id: Any, text: Any, stance: Any,
    reach: Any, parent_event_id: Any,
) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("inject_user_event is only for custom worlds")
    if not isinstance(world_rev, str) or world_rev != (state.get("revision") or world_revision(state)):
        raise WflError("STALE_PLAN", "world_revision does not match the snapshot", False)
    if not isinstance(action_id, str) or not action_id:
        raise bad_request("payload.action_id must be a non-empty string")
    text_s = _clean_text(text, MAX_TEXT_LEN, "payload.text")
    if stance not in (SUPPORT, OPPOSE, "neutral", None):
        raise bad_request("payload.stance must be support|oppose|neutral|null")
    if stance is not None and not (state.get("config") or {}).get("proposition"):
        # without a proposition, a stance has no defined referent
        raise bad_request("payload.stance must be null when the world has no proposition")
    n = int(state["n"])
    reach_i = _int(reach, "payload.reach", 1, n)
    if parent_event_id is not None:
        if not isinstance(parent_event_id, str):
            raise bad_request("payload.parent_event_id must be a string or null")
        ev = next((e for e in state["events"] if e["id"] == parent_event_id), None)
        if ev is None:
            raise WflError("INVALID_INTENT", f"parent_event_id {parent_event_id!r} does not exist", False)

    new = copy.deepcopy(state)
    new.pop("checksum", None)
    new["agents"] = sorted(new["agents"], key=lambda a: a["id"])
    rnd = int(state["round"]) + 1
    effective_round = min(rnd, int(state["rounds"]))
    # Idempotency: the same action_id submitted again is not a second injection.
    for prior in new.get("interventions", []):
        if prior.get("kind") == "user_post" and prior.get("action_id") == action_id:
            if prior.get("text") == text_s and prior.get("stance") == stance:
                sealed = _seal_custom(new)
                out = world_payload(sealed)
                out.update({"scheduled_event_id": prior.get("scheduled_event_id"),
                            "effective_round": prior.get("effective_round"),
                            "duplicate": True, "warnings": ["identical action_id resubmitted: no second event created"]})
                return out
            raise WflError(
                "CONFLICT",
                f"action_id {action_id!r} was already used with different content",
                False,
            )
    all_ids = sorted(a["id"] for a in new["agents"])
    targets = (
        all_ids
        if reach_i >= n
        else rng.sample_without_replacement(all_ids, reach_i, int(state["seed"]), "user-reach", state["round"], action_id)
    )
    # scheduled event id is stable for this (round, action_id); when it is
    # applied, the same id is used as the event id.
    tag = hashlib.blake2b(f"{action_id}|{state['round']}".encode("utf-8"), digest_size=4).hexdigest()
    event_id = f"E{effective_round:02d}-user-{tag}"
    scheduled = {
        "event_id": event_id,
        "action_id": action_id,
        "effective_round": effective_round,
        "text": text_s,
        "stance": stance,
        "targets": targets,
        "reach": len(targets),
        "parent_event_id": parent_event_id,
        "injected_at_round": int(state["round"]),
    }
    new.setdefault("scheduled", []).append(scheduled)
    new.setdefault("interventions", []).append({"kind": "user_post", "action_id": action_id,
                                                "scheduled_event_id": event_id,
                                                "effective_round": effective_round,
                                                "text": text_s, "stance": stance})
    sealed = _seal_custom(new)
    out = world_payload(sealed)
    out.update({"scheduled_event_id": event_id, "effective_round": effective_round, "warnings": []})
    return out


# --------------------------------------------------------------------------
# read-only projections: conversation tree & agent memory
# --------------------------------------------------------------------------


def get_conversation_tree(state: Dict[str, Any], root_event_id: Any, through_round: Any) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("get_conversation_tree is only for custom worlds")
    cur = int(state["round"])
    tr = _int(through_round, "payload.through_round", 0, cur)
    events = [e for e in state["events"] if e["round"] <= tr]
    if root_event_id is not None:
        if not isinstance(root_event_id, str) or not root_event_id:
            raise bad_request("payload.root_event_id must be a non-empty string or null")
        if not any(e["id"] == root_event_id for e in state["events"]):
            raise WflError("INVALID_INTENT", f"root_event_id {root_event_id!r} does not exist", False)
        # descendants: BFS over parent_event_id; like/repost attached to their parent
        children: Dict[str, List[str]] = {}
        for e in events:
            p = e.get("parent_event_id")
            if p:
                children.setdefault(p, []).append(e["id"])
        keep = set()
        stack = [root_event_id]
        while stack:
            x = stack.pop()
            if x in keep:
                continue
            keep.add(x)
            stack.extend(children.get(x, []))
        events = [e for e in events if e["id"] in keep]
    # parents before children; ties by (round, id)
    order = {e["id"]: i for i, e in enumerate(sorted(state["events"], key=lambda e: (e["round"], e["id"])))}
    by_id = {e["id"]: e for e in events}

    def depth(e: Dict[str, Any]) -> int:
        d = 0
        cur_e = e
        seen = set()
        while cur_e.get("parent_event_id") and cur_e["parent_event_id"] in by_id and cur_e["id"] not in seen:
            seen.add(cur_e["id"])
            cur_e = by_id[cur_e["parent_event_id"]]
            d += 1
        return d

    events_sorted = sorted(events, key=lambda e: (depth(e), e["round"], e["id"]))
    return {
        "root_event_id": root_event_id,
        "through_round": tr,
        "events": [public_event(e) for e in events_sorted],
        "warnings": [],
    }


def get_agent_memory(state: Dict[str, Any], agent_id: Any, through_round: Any, k: Any) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("get_agent_memory is only for custom worlds")
    if not isinstance(agent_id, str) or not agent_id:
        raise bad_request("payload.agent_id must be a non-empty string")
    agent = next((a for a in state["agents"] if a["id"] == agent_id), None)
    if agent is None:
        raise out_of_range(f"unknown agent_id {agent_id!r}")
    cur = int(state["round"])
    tr = _int(through_round, "payload.through_round", 0, cur)
    kk = _int(k, "payload.k", 1, 20)
    # Reconstruct the world as it stood at the end of round ``tr`` from the
    # decisions log (events carry rounds, so visibility at round r only needs
    # events up to r).  We therefore take a trimmed copy.
    trimmed = copy.deepcopy(state)
    trimmed["events"] = [e for e in state["events"] if e["round"] <= tr]
    trimmed["decisions"] = [d for d in state.get("decisions", []) if d["round"] <= tr]
    trimmed["scheduled"] = [s for s in state.get("scheduled", []) if s.get("effective_round", 0) <= tr]
    trimmed["round"] = tr
    evs = visible_events(trimmed, agent, tr + 1)
    # only what the agent could have seen *and* that is displayable (public text)
    items = []
    for e in evs:
        if not e.get("text"):
            continue
        items.append(
            {
                "event_id": e["id"],
                "round": e["round"],
                "text": _short(e["text"], 280),
                "score": round(1.0 / (1.0 + (tr - e["round"])), 6),
                "kind": e["kind"],
            }
        )
    items.sort(key=lambda x: (-x["score"], x["event_id"]))
    items = items[:kk]
    return {"agent_id": agent_id, "through_round": tr, "items": items, "warnings": []}


# --------------------------------------------------------------------------
# fork for custom worlds
# --------------------------------------------------------------------------


def fork_custom(state: Dict[str, Any], intervention: Any, branch_label: Any) -> Dict[str, Any]:
    if not is_custom(state):
        raise invalid_snapshot("not a custom world snapshot")
    interv = intervention if intervention is not None else {"kind": "none"}
    if not isinstance(interv, dict):
        raise bad_request("intervention must be a JSON object")
    kind = interv.get("kind", "none")
    if kind not in ("none", "post"):
        raise bad_request(f"intervention.kind must be 'none' or 'post', got {kind!r}")
    child = copy.deepcopy(state)
    child.pop("checksum", None)
    rnd = int(state["round"])
    label = branch_label if isinstance(branch_label, str) and branch_label else None
    if label:
        clean = "".join(ch for ch in label if ch.isalnum() or ch in "-_.")[:48]
        child["branch_id"] = clean or f"{state['branch_id']}-b1"
    else:
        tag = rng.uniform01(state.get("checksum", ""), "custom-branch", canon(interv))
        child["branch_id"] = f"{state['branch_id']}-{int(tag * 16**6):06x}"[:48]
    child["scheduled"] = []
    child["lineage"] = {
        "parent_branch": state["branch_id"],
        "parent_checksum": state.get("checksum"),
        "fork_round": rnd,
        "interventions": list(state.get("lineage", {}).get("interventions", [])),
        "children": [],
    }
    warnings: List[str] = []
    applied = None
    if kind == "post":
        text = _clean_text(interv.get("text"), MAX_TEXT_LEN, "intervention.text")
        stance = interv.get("stance")
        if stance not in (SUPPORT, OPPOSE, "neutral", None):
            raise bad_request("intervention.stance must be support|oppose|neutral|null")
        reach = interv.get("reach", state["n"])
        n = int(state["n"])
        reach_i = _int(reach, "intervention.reach", 0, n)
        all_ids = sorted(a["id"] for a in state["agents"])
        targets = all_ids if reach_i >= n else rng.sample_without_replacement(
            all_ids, reach_i, state["seed"], "fork-reach", rnd
        )
        target_round = rnd + 1
        ev_id = f"E{target_round:02d}-external_student"
        child["scheduled"] = [{
            "event_id": ev_id, "action_id": f"fork-{child['branch_id']}",
            "effective_round": target_round, "text": text, "stance": stance,
            "targets": targets, "reach": len(targets), "parent_event_id": None,
            "injected_at_round": rnd, "actor_id": "external_student", "kind": "external",
        }]
        applied = {"kind": "post", "event_id": ev_id, "stance": stance, "reach": len(targets),
                   "target_ids": targets, "injected_round": target_round,
                   "actor_id": "external_student"}
        if target_round > int(state["rounds"]):
            warnings.append("the fork happened in the final round; the post can never be injected")
    sealed = _seal_custom(child)
    out = world_payload(sealed)
    out.update({"intervention": applied, "warnings": warnings})
    return out
