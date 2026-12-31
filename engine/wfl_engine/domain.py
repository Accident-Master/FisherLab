"""Domain model: scenarios, world construction, snapshots and safe views.

Everything here is pure and JSON-serialisable.  A snapshot is an *opaque*
server-side blob; only :func:`make_view` produces data that may leave the
engine towards a browser.

Model versioning (see docs/MODEL.md):

    MODEL_VERSION = "abm-1"   behaviour model, first lesson (campus gate)
    SNAPSHOT_SCHEMA = "wfl-1" snapshot layout
    REPORT_MODEL_VERSION = "report-1"  survey response/reporting rules
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import rng

PROTOCOL = "WFL/1.0"
ENGINE_VERSION = "0.5.0"
MODEL_VERSION = "abm-1"
SNAPSHOT_SCHEMA = "wfl-1"
REPORT_MODEL_VERSION = "report-1"

SUPPORT = "support"
OPPOSE = "oppose"
NEUTRAL = "neutral"
STANCES = (SUPPORT, OPPOSE, NEUTRAL)

#: Fixed behavioural coefficients for the first lesson.  These are *teaching
#: assumptions*, not estimates of any real psychological parameter.
BASE_EXPRESSION = 0.35

#: Each agent watches this many distinct others (fewer if the world is small).
DEFAULT_OBSERVERS = 8


class WflError(Exception):
    """A protocol-level failure, rendered as ``ok=false`` (never a traceback)."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def bad_request(message: str) -> WflError:
    return WflError("BAD_REQUEST", message, False)


def out_of_range(message: str) -> WflError:
    return WflError("OUT_OF_RANGE", message, False)


def invalid_snapshot(message: str) -> WflError:
    return WflError("INVALID_SNAPSHOT", message, False)


def unsupported(message: str) -> WflError:
    return WflError("UNSUPPORTED", message, False)


def no_resource(message: str) -> WflError:
    return WflError("NO_RESOURCE", message, True)


# --------------------------------------------------------------------------
# small numeric helpers
# --------------------------------------------------------------------------


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def logit(p: float) -> float:
    p = clamp(p, 1e-6, 1 - 1e-6)
    return math.log(p / (1.0 - p))


def sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


def num(x: Any) -> Optional[float]:
    """Return a JSON-safe float, or ``None`` for missing / non-finite values."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return v


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(obj: Any) -> str:
    return hashlib.blake2b(canon(obj).encode("utf-8"), digest_size=16).hexdigest()


def _gamma(seed: int, *addr: Any, shape: float) -> float:
    """Deterministic Gamma(shape, 1) via Marsaglia & Tsang (2000).

    The rejection loop draws successive uniforms addressed by
    ``(seed, *addr, "gamma", attempt)`` so it stays a pure function of the
    address.  ``shape`` must be >= 1 (callers ensure this).
    """
    d = shape - 1.0 / 3.0
    c = 1.0 / math.sqrt(9.0 * d)
    attempt = 0
    while True:
        x = _normal01(seed, *addr, "gamma", attempt, "x")
        v = 1.0 + c * x
        attempt += 1
        if v <= 0:
            continue
        v = v * v * v
        u = rng.uniform01(seed, *addr, "gamma", attempt, "u")
        if u < 1.0 - 0.0331 * (x ** 4):
            return d * v
        if math.log(max(u, 1e-300)) < 0.5 * x * x + d * (1.0 - v + math.log(v)):
            return d * v


def _normal01(seed: int, *addr: Any) -> float:
    """Deterministic standard normal via Box-Muller on two addressed uniforms."""
    u1 = max(rng.uniform01(seed, *addr, "n1"), 1e-300)
    u2 = rng.uniform01(seed, *addr, "n2")
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _beta(seed: int, *addr: Any, a: float, b: float) -> float:
    """Deterministic Beta(a, b) sample in (0, 1), pure function of the address.

    Uses the exact Gamma representation Beta(a, b) = G_a / (G_a + G_b) with
    independent Gamma(a, 1) and Gamma(b, 1) variates.  For a shape below 1 the
    standard identity G(s) = G(s + 1) * U^(1/s) is applied independently to
    each shape (so Beta(0.3, 0.7) really is Beta(0.3, 0.7), not Beta(0.6, 1.4)).
    """
    a = float(a)
    b = float(b)
    if not (a > 0.0 and b > 0.0):
        raise ValueError(f"Beta parameters must be positive, got a={a}, b={b}")
    ga = _gamma_any(seed, *addr, "a", shape=a)
    gb = _gamma_any(seed, *addr, "b", shape=b)
    if ga + gb <= 0.0:
        return 0.5
    return ga / (ga + gb)


def _gamma_any(seed: int, *addr: Any, shape: float) -> float:
    """Deterministic Gamma(shape, 1) for any shape > 0.

    Marsaglia & Tsang requires shape >= 1.  For shape < 1 we use the exact
    boost identity ``G(shape) = G(shape + 1) * U^(1 / shape)`` with an
    independent uniform addressed separately from the Gamma draw.
    """
    shape = float(shape)
    if not shape > 0.0:
        raise ValueError(f"Gamma shape must be positive, got {shape}")
    if shape >= 1.0:
        return _gamma(seed, *addr, shape=shape)
    g = _gamma(seed, *addr, "boost-gamma", shape=shape + 1.0)
    u = max(rng.uniform01(seed, *addr, "boost-uniform"), 1e-300)
    return g * (u ** (1.0 / shape))


# --------------------------------------------------------------------------
# scenario specification
# --------------------------------------------------------------------------

SCENARIOS: Dict[str, Dict[str, Any]] = {
    "campus_gate": {
        "title": "学校拟实行晚间统一门禁，你支持吗？",
        "default_n": 60,
        "support_share": 0.6,
        "default_rounds": 6,
        "unit": "student",
        "private_label": "私人立场（冻结）",
        "model": "abm-1",
    },
    "threshold_collective": {
        "title": "校园联名请愿：你是否愿意公开联署，要求重新评估晚间门禁？",
        "default_n": 60,
        "support_share": 0.6,
        "default_rounds": 6,
        "unit": "student",
        "private_label": "私人是否同情该诉求（冻结）",
        "model": "threshold-1",
    },
    "two_step_flow": {
        "title": "校方通过校园媒体发布晚间门禁征求意见稿：信息如何经同学传到同学？",
        "default_n": 60,
        "support_share": 0.6,
        "default_rounds": 6,
        "unit": "student",
        "private_label": "私人立场（冻结）",
        "model": "two-step-1",
    },
}

#: Per-scenario behavioural parameters.  Each scenario exposes only its own
#: keys, so a ``campus_gate`` scan row keeps exactly the four keys the first
#: lesson has always published.
PARAM_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "campus_gate": {
        "pressure": 2.0,
        "feedback": True,
        "cooldown": 0,
        "base": BASE_EXPRESSION,
    },
    "threshold_collective": {
        "threshold": 0.10,
        "spread": 0.30,
        "feedback": True,
        "cooldown": 0,
    },
    "two_step_flow": {
        "media_threshold": 0.50,
        "base": BASE_EXPRESSION,
        "pressure": 2.0,
    },
}


def scenario_spec(name: str) -> Dict[str, Any]:
    spec = SCENARIOS.get(name)
    if spec is None:
        raise unsupported(f"unknown scenario {name!r}; available: {sorted(SCENARIOS)}")
    return spec


def normalise_params(
    params: Optional[Dict[str, Any]], scenario: str = "campus_gate"
) -> Tuple[Dict[str, Any], List[str]]:
    """Validate and canonicalise behavioural parameters.

    Returns ``(params, warnings)``.  Unknown keys are reported through
    ``warnings`` and never merged into the returned ``params`` mapping, so every
    externally visible ``params`` object has exactly the keys of its scenario and
    can be fed straight back into :func:`create` or ``scan``.
    """
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise bad_request("params must be a JSON object")
    scenario_spec(scenario)
    defaults = dict(PARAM_DEFAULTS[scenario])
    raw = dict(params)
    known = set(defaults)
    unknown = sorted((k for k in raw if k not in known), key=str)
    out: Dict[str, Any] = dict(defaults)

    # -- shared keys ---------------------------------------------------------
    if "feedback" in known and "feedback" in raw:
        if not isinstance(raw["feedback"], bool):
            raise bad_request("params.feedback must be a boolean")
        out["feedback"] = raw["feedback"]
    if "cooldown" in known and "cooldown" in raw:
        c = raw["cooldown"]
        if isinstance(c, bool) or not isinstance(c, int):
            raise bad_request("params.cooldown must be an integer")
        if c < 0:
            raise out_of_range("params.cooldown must be >= 0")
        out["cooldown"] = c

    # -- campus_gate: the silenced-spiral expression model --------------------
    if "pressure" in known and "pressure" in raw:
        p = num(raw["pressure"])
        if p is None:
            raise bad_request("params.pressure must be a finite number")
        if p < 0.0:
            raise out_of_range("params.pressure must be >= 0")
        out["pressure"] = p
    if "base" in known and "base" in raw:
        b = num(raw["base"])
        if b is None:
            raise bad_request("params.base must be a finite number")
        if not 0.0 < b < 1.0:
            raise out_of_range("params.base must be strictly between 0 and 1")
        out["base"] = b

    # -- threshold_collective: the Granovetter cascade -----------------------
    for key in ("threshold", "spread"):
        if key in known and key in raw:
            v = num(raw[key])
            if v is None:
                raise bad_request(f"params.{key} must be a finite number")
            if not 0.0 <= v <= 1.0:
                raise out_of_range(f"params.{key} must be in 0..1")
            out[key] = v

    # -- two_step_flow: media contact threshold -------------------------------
    if "media_threshold" in known and "media_threshold" in raw:
        v = num(raw["media_threshold"])
        if v is None:
            raise bad_request("params.media_threshold must be a finite number")
        if not 0.0 <= v <= 1.0:
            raise out_of_range("params.media_threshold must be in 0..1")
        out["media_threshold"] = v

    warnings: List[str] = []
    if unknown:
        warnings.append(
            "ignored unknown params keys: " + ", ".join(repr(u) for u in unknown)
        )
    return out, warnings


# --------------------------------------------------------------------------
# world construction
# --------------------------------------------------------------------------


def _agent_id(i: int) -> str:
    return f"A{i + 1:03d}"


def _label(i: int) -> str:
    return f"学生{i + 1:03d}"


def _layout(n: int, seed: int) -> List[Dict[str, float]]:
    """Fixed, deterministic 0-1 layout on a jittered grid.

    The layout seed is derived from the world seed but from its own address, so
    changing the layout never changes stances, networks or random draws.
    """
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    w = 1.0 / cols
    h = 1.0 / rows
    pts: List[Dict[str, float]] = []
    for i in range(n):
        r, c = divmod(i, cols)
        jx = (rng.uniform01(seed, "layout", i, "x") - 0.5) * 0.6
        jy = (rng.uniform01(seed, "layout", i, "y") - 0.5) * 0.6
        x = (c + 0.5 + jx) * w
        y = (r + 0.5 + jy) * h
        pts.append({"x": round(clamp(x, 0.02, 0.98), 4), "y": round(clamp(y, 0.02, 0.98), 4)})
    return pts


def class_groups(n: int, seed: int) -> List[str]:
    """Stable, non-sensitive class membership for every agent index.

    Drawn from its own address ``(seed, "class-group")`` -- entirely separate
    from the private-stance permutation -- so the known class covariate is
    *not* tied to hidden attitudes.  Classes are balanced round-robin over a
    seeded permutation.
    """
    labels = ["一班", "二班", "三班"] if n >= 6 else ["一班", "二班"]
    order = rng.permutation(list(range(n)), seed, "class-group")
    out = [""] * n
    for pos, idx in enumerate(order):
        out[idx] = labels[pos % len(labels)]
    return out


def build_world(
    scenario: str,
    seed: int,
    n: int,
    rounds: int,
    params: Dict[str, Any],
    run_id: str,
) -> Dict[str, Any]:
    spec = scenario_spec(scenario)
    if n < 2:
        raise out_of_range("n must be >= 2")
    if n > 5000:
        raise out_of_range("n must be <= 5000")
    if rounds < 1:
        raise out_of_range("rounds must be >= 1")
    if rounds > 200:
        raise out_of_range("rounds must be <= 200")

    model = str(spec.get("model", "abm-1"))
    support_n = int(round(n * float(spec["support_share"])))
    support_n = max(1, min(n - 1, support_n)) if n >= 2 else n
    pts = _layout(n, seed)
    ids = [_agent_id(i) for i in range(n)]
    k = min(DEFAULT_OBSERVERS, n - 1)
    groups = class_groups(n, seed)

    if model == "threshold-1":
        # Collective-action thresholds (Granovetter 1978).
        # ``support_n`` people are potential participants (fixed, as in
        # ``campus_gate``); each participant i has a fixed threshold tau_i, the
        # fraction of the WHOLE world that must already be public before i joins.
        # tau_i ~ mean_t * Beta with concentration driven by ``spread``; the
        # opponents are never potential participants.
        # The seed stream is separate from ``campus_gate`` (``"threshold-*"``).
        mean_t = float(params.get("threshold", 0.10))
        spread = float(params.get("spread", 0.30))
        conc = 2.0 + 8.0 * clamp(spread)
        a = max(0.05, mean_t * conc)
        b = max(0.05, conc - a)
        participants = set(
            rng.sample_without_replacement(ids, support_n, seed, "threshold-set")
        )
        taus: Dict[str, float] = {}
        for aid in ids:
            if aid in participants:
                if spread <= 0.0:
                    taus[aid] = mean_t
                else:
                    taus[aid] = clamp(_beta(seed, "threshold-tau", aid, a=a, b=b), 0.0, 1.0)
            else:
                taus[aid] = 1.0  # not a potential participant
        # Granovetter's "eager" first mover: the participant with the lowest
        # drawn threshold acts even when nobody has signed yet (their effective
        # threshold is 0).  Without such an actor the cascade can never start,
        # which is itself the textbook self-defeating equilibrium -- so exactly
        # one actor is always moved first, deterministically (min tau, id tie).
        if participants:
            first = min(participants, key=lambda x: (taus[x], x))
            taus[first] = 0.0
        agents = []
        for i in range(n):
            tau = taus[ids[i]]
            others = [ids[j] for j in range(n) if j != i]
            watch = rng.sample_without_replacement(others, k, seed, "watch", ids[i])
            agents.append(
                {
                    "id": ids[i],
                    "index": i,
                    "label": _label(i),
                    "x": pts[i]["x"],
                    "y": pts[i]["y"],
                    "private_stance": SUPPORT if ids[i] in participants else OPPOSE,
                    "watch": watch,
                    "threshold": round(float(tau), 6),
                    "class_group": groups[i],
                }
            )
    else:
        # Private stances: a fixed random arrangement, never re-drawn later.
        deck = [SUPPORT] * support_n + [OPPOSE] * (n - support_n)
        deck = rng.permutation(deck, seed, "stance")
        agents = []
        for i in range(n):
            others = [ids[j] for j in range(n) if j != i]
            watch = rng.sample_without_replacement(others, k, seed, "watch", ids[i])
            a = {
                "id": ids[i],
                "index": i,
                "label": _label(i),
                "x": pts[i]["x"],
                "y": pts[i]["y"],
                "private_stance": deck[i],
                "watch": watch,
                "class_group": groups[i],
            }
            if model == "two-step-1":
                # Three *separate* quantities (never collapsed into a single
                # "influencer" score):
                #   centrality  -- out-degree in the watch graph (how many
                #                  others watch this person); purely structural.
                #   credibility -- how much this person is trusted when they
                #                  pass something on (address "tsf-cred").
                #   media_exposure -- probability that this person sees the
                #                  mass-media message directly (address
                #                  "tsf-media"); the first step of the flow.
                # None of them grants extra spreading rights: a high-centrality
                # agent still has to draw to speak, exactly like everyone else.
                a["credibility"] = round(rng.uniform01(seed, "tsf-cred", ids[i]), 6)
                a["media_exposure"] = round(rng.uniform01(seed, "tsf-media", ids[i]), 6)
            agents.append(a)
        if model == "two-step-1":
            # out-degree is known only after all watch lists exist
            indeg: Dict[str, int] = {x: 0 for x in ids}
            for a2 in agents:
                for w in a2["watch"]:
                    indeg[w] = indeg.get(w, 0) + 1
            for a2 in agents:
                a2["centrality"] = indeg[a2["id"]]

    state: Dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA,
        "model_version": model,
        "run_id": run_id,
        "branch_id": "root",
        "scenario": scenario,
        "seed": seed,
        "n": n,
        "rounds": rounds,
        "round": 0,
        "params": params,
        "support_n_fixed": support_n,
        "agents": agents,
        "events": [],
        "decisions": [],
        "history": [],
        "scheduled": [],
        "interventions": [],
        "lineage": {"parent_branch": None, "fork_round": None, "interventions": []},
    }
    return seal(state)


# --------------------------------------------------------------------------
# snapshot sealing / validation
# --------------------------------------------------------------------------

_REQUIRED = (
    "schema_version",
    "model_version",
    "run_id",
    "branch_id",
    "scenario",
    "seed",
    "n",
    "rounds",
    "round",
    "params",
    "agents",
    "events",
)


def seal(state: Dict[str, Any]) -> Dict[str, Any]:
    body = {k: v for k, v in state.items() if k != "checksum"}
    state["checksum"] = _digest(body)
    return state


def validate_snapshot(obj: Any) -> Dict[str, Any]:
    """Reject anything that is not a snapshot this engine produced.

    Returns a private deep copy, so that no handler can mutate the caller's
    object.  Callers' snapshots are therefore immutable by construction.
    """
    import copy

    if not isinstance(obj, dict):
        raise invalid_snapshot("snapshot must be a JSON object")
    if "fixture" in obj:
        raise invalid_snapshot(
            "this is a WFL test fixture, not an engine snapshot "
            "(fixtures are only recognised by test doubles)"
        )
    for key in _REQUIRED:
        if key not in obj:
            raise invalid_snapshot(f"snapshot is missing required field {key!r}")
    if obj.get("schema_version") != SNAPSHOT_SCHEMA:
        raise invalid_snapshot(
            f"unsupported snapshot schema_version {obj.get('schema_version')!r}; "
            f"expected {SNAPSHOT_SCHEMA!r}"
        )
    if not isinstance(obj.get("agents"), list) or not obj["agents"]:
        raise invalid_snapshot("snapshot has no agents")
    stored = obj.get("checksum")
    if not isinstance(stored, str):
        raise invalid_snapshot("snapshot is not sealed (missing checksum)")
    body = {k: v for k, v in obj.items() if k != "checksum"}
    if _digest(body) != stored:
        raise invalid_snapshot(
            "snapshot checksum mismatch: the state was modified after it was created"
        )
    if obj["round"] < 0 or obj["round"] > obj["rounds"]:
        raise invalid_snapshot("snapshot round is outside 0..rounds")
    return copy.deepcopy(obj)


def agent_by_id(state: Dict[str, Any], agent_id: Any) -> Dict[str, Any]:
    if not isinstance(agent_id, str):
        raise bad_request("agent_id must be a string")
    for a in state["agents"]:
        if a["id"] == agent_id:
            return a
    raise out_of_range(f"unknown agent_id {agent_id!r}")


# --------------------------------------------------------------------------
# derived quantities and the safe view
# --------------------------------------------------------------------------


def private_support_rate(state: Dict[str, Any]) -> Optional[float]:
    n = state["n"]
    if not n:
        return None
    k = sum(1 for a in state["agents"] if a["private_stance"] == SUPPORT)
    return k / n


def round_events(state: Dict[str, Any], rnd: int) -> List[Dict[str, Any]]:
    return [e for e in state["events"] if e["round"] == rnd]


def round_metrics(state: Dict[str, Any], rnd: Optional[int] = None) -> Dict[str, Any]:
    r = state["round"] if rnd is None else rnd
    evs = [e for e in round_events(state, r) if e["kind"] == "speech"]
    speakers = []
    seen = set()
    for e in evs:
        if e["actor_id"] not in seen:
            seen.add(e["actor_id"])
            speakers.append(e)
    support_n = sum(1 for e in speakers if e.get("stance") == SUPPORT)
    pop = state["n"]
    out = {
        "population_n": pop,
        "speaker_n": len(speakers),
        "support_speaker_n": support_n,
        "public_support_rate": (support_n / len(speakers)) if speakers else None,
    }
    if state.get("model_version") == "threshold-1":
        # Optional lesson-2 fields: cumulative signatures up to and including r.
        signed = {
            d["agent_id"]
            for d in state.get("decisions", [])
            if d.get("spoken") and d.get("stance") == SUPPORT and d.get("round", 0) <= r
        }
        out["cumulative_participant_n"] = len(signed)
        out["cumulative_participation_rate"] = (len(signed) / pop) if pop else None
    return out


def make_view(state: Dict[str, Any]) -> Dict[str, Any]:
    """The student-safe projection.  Never contains private stances."""
    r = state["round"]
    evs = round_events(state, r)
    spoken_by = {e["actor_id"]: e.get("stance") for e in evs if e["kind"] == "speech"}
    # Sorted so that the view is invariant to the storage order of the agent
    # list (order-invariance test, docs/MODEL.md).
    nodes = [
        {
            "id": a["id"],
            "x": a["x"],
            "y": a["y"],
            "label": a["label"],
            "spoken": a["id"] in spoken_by,
            "public_stance": spoken_by.get(a["id"]),
            # Non-sensitive, known covariate; stable for a given world seed.
            "class_group": a.get("class_group"),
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
    events = [
        {
            "id": e["id"],
            "round": e["round"],
            "actor_id": e["actor_id"],
            "kind": e["kind"],
            "text": e["text"],
            "target_id": e.get("target_id"),
        }
        for e in sorted(evs, key=lambda e: e["id"])
    ]
    return {
        "run_id": state["run_id"],
        "branch_id": state["branch_id"],
        "round": r,
        "rounds": state["rounds"],
        "nodes": nodes,
        "edges": edges,
        "events": events,
        "metrics": round_metrics(state, r),
    }


def public_decisions(state: Dict[str, Any], rounds: Optional[Sequence[int]] = None) -> List[Dict[str, Any]]:
    """Minimal, de-identified decision records for the post-reveal teaching view."""
    out = []
    for d in state.get("decisions", []):
        if rounds is not None and d["round"] not in rounds:
            continue
        out.append(
            {
                "agent_id": d["agent_id"],
                "round": d["round"],
                "probability": num(d["probability"]),
                "draw": num(d["draw"]),
                "exposure_ids": list(d.get("exposure_ids", [])),
                "spoken": bool(d["spoken"]),
            }
        )
    return out


def private_nodes(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"id": a["id"], "private_stance": a["private_stance"]} for a in state["agents"]]


def private_thresholds(state: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """Post-reveal thresholds for the lesson-2 scenario; ``None`` otherwise."""
    if state.get("model_version") != "threshold-1":
        return None
    return [
        {"id": a["id"], "threshold": a.get("threshold")}
        for a in sorted(state["agents"], key=lambda a: a["id"])
    ]


def summary(state: Dict[str, Any]) -> Dict[str, Any]:
    """Small, non-sensitive bookkeeping block (also embedded in every reply)."""
    return {
        "run_id": state["run_id"],
        "branch_id": state["branch_id"],
        "round": state["round"],
        "rounds": state["rounds"],
        "model_version": state["model_version"],
    }
