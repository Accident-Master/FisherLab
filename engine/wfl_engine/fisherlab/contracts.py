"""Contracts, strict validators, integer basis-point math, and keyed RNG for FisherLab V3."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..domain import WflError, bad_request, out_of_range

FISHERLAB_EXTENSION = "fisherlab.v1"
FISHERLAB_SCHEMA_VERSION = "fl-1"
PROJECTION_VERSION = "fl-proj-1"
ENGINE_BUILD_ID = "fl-v3.3.2-rc1"

MAX_AGENTS = 1000
MIN_AGENTS = 2
MAX_ROUNDS = 30
MIN_ROUNDS = 1
MAX_COMM_INBOX = 6
MAX_DEGREE = 24
MAX_POLICY_LEN = 2000
MAX_TARGET_ACTION_LEN = 40
MAX_PROPOSITION_LEN = 200
MAX_MODEL_TEXT_LEN = 160
MAX_MODEL_EVIDENCE = 3
MAX_GRAPH_NODES = 150
MAX_GRAPH_EDGES = 300

BPS_MAX = 10000
DRAW_MAX = 9999

STABLE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")

SERVICE_STATES = ("none", "applied", "blocked", "completed")
COMM_ACTIONS = ("silent", "ask", "explain", "challenge", "relay", "reply")
SERVICE_ACTIONS = ("none", "apply", "defer", "retry")
NETWORK_KINDS = ("sbm", "small_world", "random")
POLICY_STAGES = ("draft", "ready", "running", "paused", "finished", "needs_review")
CHANNELS = ("reach", "speak", "apply", "relay")
CHANNEL_PREFS = ("online", "desk", "community", "mixed")
ACTION_PREFS = ("direct", "wait_and_see", "consult_first", "cautious")
SIM_MODES = ("abm", "hybrid", "formal_abm", "formal_hybrid")

FISHERLAB_OPS: Tuple[str, ...] = (
    "fl_create",
    "fl_prepare",
    "fl_commit",
    "fl_graph",
    "fl_memory",
    "fl_sample",
    "fl_answer",
    "fl_estimate",
    "fl_compare",
)

EXTENSION_DECLARATION: Dict[str, Any] = {
    "schema_version": FISHERLAB_SCHEMA_VERSION,
    "build_id": ENGINE_BUILD_ID,
    "max_agents": MAX_AGENTS,
    "max_rounds": MAX_ROUNDS,
    "operations": list(FISHERLAB_OPS),
    "network_kinds": list(NETWORK_KINDS),
    "policy_stages": list(POLICY_STAGES),
    "projection_version": PROJECTION_VERSION,
}


# --------------------------------------------------------------------------
# Canonical serialization & digesting
# --------------------------------------------------------------------------

def assert_no_nan(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise bad_request(f"non-finite float at {path}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise bad_request(f"non-string key at {path}")
            assert_no_nan(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            assert_no_nan(item, f"{path}[{idx}]")


def canon_json(obj: Any) -> str:
    assert_no_nan(obj)
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_digest(obj: Any) -> str:
    return hashlib.sha256(canon_json(obj).encode("utf-8")).hexdigest()


def blake_id(prefix: str, obj: Any, digest_size: int = 8) -> str:
    h = hashlib.blake2b(canon_json(obj).encode("utf-8"), digest_size=digest_size).hexdigest()
    return f"{prefix}-{h}"


# --------------------------------------------------------------------------
# Strict validators (reject booleans as ints, reject NaN/Infinity/unknowns)
# --------------------------------------------------------------------------

def require_int(val: Any, name: str, lo: Optional[int] = None, hi: Optional[int] = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise bad_request(f"{name} must be an integer")
    if lo is not None and val < lo:
        raise out_of_range(f"{name} must be >= {lo}, got {val}")
    if hi is not None and val > hi:
        raise out_of_range(f"{name} must be <= {hi}, got {val}")
    return val


def require_bps(val: Any, name: str) -> int:
    return require_int(val, name, 0, BPS_MAX)


def require_draw(val: Any, name: str) -> int:
    return require_int(val, name, 0, DRAW_MAX)


def require_signed_bps(val: Any, name: str) -> int:
    return require_int(val, name, -BPS_MAX, BPS_MAX)


def require_str(val: Any, name: str, min_len: int = 1, max_len: int = 2000) -> str:
    if not isinstance(val, str):
        raise bad_request(f"{name} must be a string")
    s = val.strip()
    if len(s) < min_len:
        raise bad_request(f"{name} must have length >= {min_len}")
    if len(s) > max_len:
        raise out_of_range(f"{name} must have length <= {max_len}")
    return s


def require_enum(val: Any, name: str, allowed: Sequence[str]) -> str:
    if not isinstance(val, str) or val not in allowed:
        raise bad_request(f"{name} must be one of {list(allowed)}, got {val!r}")
    return val


def require_stable_id(val: Any, name: str) -> str:
    if not isinstance(val, str) or not STABLE_ID_RE.match(val):
        raise bad_request(f"{name} must be a stable identifier matching {STABLE_ID_RE.pattern}")
    return val


# --------------------------------------------------------------------------
# Exact integer basis-point calculus (mirrors formal/FisherLab/Eval.lean)
# --------------------------------------------------------------------------

def clip_bp(z: int) -> int:
    if isinstance(z, bool) or not isinstance(z, int):
        raise bad_request("clip_bp requires int")
    if z < 0:
        return 0
    if z > BPS_MAX:
        return BPS_MAX
    return z


def mul_bp(a: int, b: int) -> int:
    """Exact non-negative basis-point product: floor(a * b / 10000)."""
    if a < 0 or b < 0:
        raise ValueError("mul_bp requires non-negative operands; apply sign outside")
    return (a * b) // BPS_MAX


def signed_mul_bp(w: int, signed_val: int) -> int:
    """Exact symmetric signed product: compute non-negative mul_bp then restore sign."""
    if w < 0:
        raise ValueError("weight must be non-negative")
    mag = mul_bp(w, abs(signed_val))
    return -mag if signed_val < 0 else mag


def share_bp(k: int, n: int) -> Optional[int]:
    """Exact discrete share floor(10000 * k / n); returns None when n == 0."""
    if n <= 0:
        return None
    if k <= 0:
        return 0
    if k >= n:
        return BPS_MAX
    return (BPS_MAX * k) // n


def fire_gate(draw_u: int, prob_bp: int) -> bool:
    """Strict gate trigger: u < p (0 never fires, 10000 always fires)."""
    if prob_bp <= 0:
        return False
    if prob_bp >= BPS_MAX:
        return True
    return draw_u < prob_bp


def attitude_tier(attitude_bp: int) -> str:
    """Map attitude 0..10000 to discrete tier (<4000 oppose, 4000..6000 neutral, >6000 support)."""
    if attitude_bp < 4000:
        return "oppose"
    if attitude_bp <= 6000:
        return "neutral"
    return "support"


# --------------------------------------------------------------------------
# Keyed deterministic RNG streams (independent of Python hash() & global state)
# --------------------------------------------------------------------------

def rng_bytes(master_seed: int, person_id: str, round_num: int, purpose: str, draw_index: int = 0) -> bytes:
    payload = f"{int(master_seed)}|{person_id}|{int(round_num)}|{purpose}|{int(draw_index)}".encode("utf-8")
    return hashlib.blake2b(payload, digest_size=16).digest()


def rng_draw(master_seed: int, person_id: str, round_num: int, purpose: str, draw_index: int = 0) -> int:
    """Uniform-ish deterministic draw in [0, 9999] from keyed blake2b stream."""
    raw = int.from_bytes(rng_bytes(master_seed, person_id, round_num, purpose, draw_index)[:8], "big")
    return raw % 10000


def rng_int(master_seed: int, namespace: str, item_id: str, draw_index: int, hi_exclusive: int) -> int:
    if hi_exclusive <= 0:
        raise ValueError("hi_exclusive must be > 0")
    raw = int.from_bytes(rng_bytes(master_seed, item_id, 0, namespace, draw_index)[:8], "big")
    return raw % hi_exclusive


def deterministic_shuffle(items: Sequence[str], master_seed: int, namespace: str, round_num: int = 0) -> List[str]:
    return sorted(items, key=lambda x: (rng_bytes(master_seed, x, round_num, namespace, 0), x))


# --------------------------------------------------------------------------
# Model decision proposal validation (strict whitelist)
# --------------------------------------------------------------------------

def validate_model_decision(
    proposal: Any,
    *,
    visible_receipt_ids: Iterable[str],
    allowed_comm: Iterable[str],
    allowed_service: Iterable[str],
    allowed_targets: Optional[Iterable[str]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(proposal, dict):
        return None, "decision proposal must be a JSON object"
    required = {"communication", "text", "target_id", "service_action", "evidence_ids", "reason_code"}
    missing = required - set(proposal.keys())
    if missing:
        return None, f"missing fields: {sorted(missing)}"
    reflection = proposal.get("private_reflection","")
    if not isinstance(reflection,str) or len(reflection)>160:
        return None, "invalid reflection"
    extra = set(proposal.keys()) - required - {"private_reflection"}
    if extra:
        return None, f"unexpected fields: {sorted(extra)}"

    comm = proposal.get("communication")
    if comm not in COMM_ACTIONS or comm not in set(allowed_comm):
        return None, f"disallowed communication action: {comm!r}"

    svc = proposal.get("service_action")
    if svc not in SERVICE_ACTIONS or svc not in set(allowed_service):
        return None, f"disallowed service action: {svc!r}"

    text = proposal.get("text")
    target = proposal.get("target_id")
    if not isinstance(text, str):
        return None, "text must be a string"
    if not isinstance(target, str):
        return None, "target_id must be a string"
    text = text.strip()
    target = target.strip()

    if comm == "silent":
        if text != "" or target != "":
            return None, "silent action requires empty text and empty target_id"
    else:
        if len(text) == 0 or len(text) > MAX_MODEL_TEXT_LEN:
            return None, f"{comm} text length must be 1..{MAX_MODEL_TEXT_LEN}"
        if allowed_targets is not None and target and target not in set(allowed_targets):
            return None, f"target_id {target!r} is not reachable"

    ev_raw = proposal.get("evidence_ids")
    if not isinstance(ev_raw, list) or len(ev_raw) > MAX_MODEL_EVIDENCE:
        return None, f"evidence_ids must be a list of length <= {MAX_MODEL_EVIDENCE}"
    vis_set = set(visible_receipt_ids)
    ev_clean: List[str] = []
    for item in ev_raw:
        if not isinstance(item, str) or item not in vis_set:
            return None, f"invalid or invisible evidence_id: {item!r}"
        if item not in ev_clean:
            ev_clean.append(item)

    reason_code = proposal.get("reason_code")
    if not isinstance(reason_code, str) or not (1 <= len(reason_code.strip()) <= 64):
        return None, "reason_code must be a non-empty string <= 64 chars"

    return {
        "communication": comm,
        "text": text,
        "target_id": target,
        "service_action": svc,
        "evidence_ids": ev_clean,
        "reason_code": reason_code.strip(), **({"private_reflection": reflection} if reflection else {}),
    }, None

