"""WFL/1.0 + sandbox.v1 protocol definitions, validators, capability checks, and safety projections."""

from __future__ import annotations

import copy
import json
import math
import uuid
from typing import Any

PROTOCOL_VERSION = "WFL/1.0"
SANDBOX_EXTENSION_KEY = "sandbox.v1"

CORE_OPS = ("health", "create", "step", "survey", "reveal", "interview", "fork")
EXTENDED_OPS = ("trace", "scan", "retrieve", "memory", "personas")
SANDBOX_V1_OPS = (
    "create_custom_world",
    "prepare_round",
    "get_agent_context",
    "submit_action_intents",
    "commit_round",
    "inject_user_event",
    "get_conversation_tree",
    "get_agent_memory",
)
ALL_LEGACY_OPS = CORE_OPS + EXTENDED_OPS
ALL_OPS = ALL_LEGACY_OPS + SANDBOX_V1_OPS

ERROR_CODES = (
    "BAD_REQUEST",
    "UNSUPPORTED",
    "NO_RESOURCE",
    "INVALID_SNAPSHOT",
    "OUT_OF_RANGE",
    "INTERNAL",
    "STALE_PLAN",
    "INVALID_INTENT",
    "CONFLICT",
)

SANDBOX_MODES = ("abm", "hybrid", "agency")
SANDBOX_ACTIONS = ("silent", "comment", "reply", "like", "repost", "quote")
FALLBACK_REASONS = ("timeout", "budget", "invalid_output", "unavailable", "cancelled", "blocked")

# Fields strictly forbidden inside pre-reveal student projections (`view`)
FORBIDDEN_VIEW_KEYS = frozenset({
    "private_stance",
    "private_nodes",
    "private_support_n",
    "private_support_rate",
    "truth",
    "snapshot",
    "decisions",
    "audits",
    "model_input",
    "plan",
    "batch",
    "api_key",
})


def _contains_non_finite(obj: Any) -> bool:
    if isinstance(obj, float):
        return not math.isfinite(obj)
    if isinstance(obj, dict):
        return any(_contains_non_finite(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_contains_non_finite(v) for v in obj)
    return False


def assert_json_roundtrip(data: Any) -> Any:
    """Verify strict standard JSON round-trip with no NaN/Infinity."""
    if _contains_non_finite(data):
        raise ValueError("Payload contains non-finite float (NaN/Infinity).")
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
    return json.loads(encoded)


def make_request(
    op: str,
    payload: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Construct a compliant WFL/1.0 request dictionary."""
    req = {
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id or f"wfl-{uuid.uuid4().hex[:12]}",
        "op": op,
        "payload": payload if payload is not None else {},
    }
    return assert_json_roundtrip(req)


def make_ok(
    request_id: str,
    data: dict[str, Any],
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Construct a compliant WFL/1.0 success reply."""
    reply = {
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id,
        "ok": True,
        "data": data,
        "warnings": list(warnings or []),
    }
    return assert_json_roundtrip(reply)


def make_error(
    request_id: str,
    code: str,
    message: str,
    retryable: bool = False,
) -> dict[str, Any]:
    """Construct a compliant WFL/1.0 error reply."""
    safe_code = code if code in ERROR_CODES else "BAD_REQUEST"
    reply = {
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id,
        "ok": False,
        "error": {
            "code": safe_code,
            "message": str(message),
            "retryable": bool(retryable),
        },
    }
    return assert_json_roundtrip(reply)


def validate_reply(reply: Any, expected_request_id: str | None = None) -> tuple[bool, list[str]]:
    """Validate a WFL/1.0 reply envelope strictly."""
    issues: list[str] = []
    if not isinstance(reply, dict):
        return False, ["Reply is not a dict."]
    if _contains_non_finite(reply):
        issues.append("Reply contains NaN or Infinity.")
    if reply.get("protocol") != PROTOCOL_VERSION:
        issues.append(f"Protocol mismatch: expected {PROTOCOL_VERSION}, got {reply.get('protocol')!r}.")
    if expected_request_id is not None and reply.get("request_id") != expected_request_id:
        issues.append(
            f"request_id mismatch: expected {expected_request_id!r}, got {reply.get('request_id')!r}."
        )
    ok = reply.get("ok")
    if not isinstance(ok, bool):
        issues.append("Field 'ok' must be a boolean.")
        return False, issues
    if ok:
        if not isinstance(reply.get("data"), dict):
            issues.append("Success reply must include dict 'data'.")
        if not isinstance(reply.get("warnings"), list):
            issues.append("Success reply must include list 'warnings'.")
    else:
        err = reply.get("error")
        if not isinstance(err, dict):
            issues.append("Error reply must include dict 'error'.")
        else:
            for key in ("code", "message", "retryable"):
                if key not in err:
                    issues.append(f"Error object missing '{key}'.")
    return len(issues) == 0, issues


def get_sandbox_extension(health_data: dict[str, Any] | None) -> dict[str, Any]:
    """Extract `extensions['sandbox.v1']` safely."""
    if not isinstance(health_data, dict):
        return {}
    exts = health_data.get("extensions")
    if not isinstance(exts, dict):
        return {}
    sb = exts.get(SANDBOX_EXTENSION_KEY)
    return dict(sb) if isinstance(sb, dict) else {}


def sandbox_mode_supported(health_data: dict[str, Any] | None, mode: str) -> bool:
    """Enforce dual check on capabilities AND extensions['sandbox.v1']."""
    if not isinstance(health_data, dict):
        return False
    caps = set(health_data.get("capabilities") or [])
    ext = get_sandbox_extension(health_data)
    if mode not in (ext.get("modes") or []):
        return False
    if mode == "abm":
        return {"create_custom_world", "step"}.issubset(caps)
    if mode in ("hybrid", "agency"):
        needed = {
            "create_custom_world",
            "prepare_round",
            "get_agent_context",
            "submit_action_intents",
            "commit_round",
        }
        return needed.issubset(caps)
    return False


def sandbox_custom_op_supported(health_data: dict[str, Any] | None, op: str) -> bool:
    """Check whether a legacy tool op is explicitly declared supported on custom worlds."""
    if not isinstance(health_data, dict):
        return False
    caps = set(health_data.get("capabilities") or [])
    ext = get_sandbox_extension(health_data)
    custom_ops = set(ext.get("custom_ops") or [])
    return op in caps and op in custom_ops


def validate_view(view: Any) -> tuple[bool, list[str]]:
    """Check required fields of a student-safe view projection and forbid private leaks."""
    issues: list[str] = []
    if not isinstance(view, dict):
        return False, ["view is not a dict."]
    required = ("run_id", "branch_id", "round", "rounds", "nodes", "edges", "events", "metrics")
    for field in required:
        if field not in view:
            issues.append(f"view missing required field '{field}'.")
    metrics = view.get("metrics") or {}
    if isinstance(metrics, dict):
        for field in ("population_n", "speaker_n", "support_speaker_n", "public_support_rate"):
            if field not in metrics:
                issues.append(f"view.metrics missing '{field}'.")
    leaked = _find_forbidden_keys(view)
    if leaked:
        issues.append(f"view leaked forbidden private fields: {sorted(leaked)}.")
    return len(issues) == 0, issues


def _find_forbidden_keys(obj: Any, found: set[str] | None = None) -> set[str]:
    if found is None:
        found = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FORBIDDEN_VIEW_KEYS:
                found.add(k)
            _find_forbidden_keys(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _find_forbidden_keys(item, found)
    return found


def sanitize_view(view: dict[str, Any]) -> dict[str, Any]:
    """Return a deep-copied student-safe view preserving sandbox.v1 public fields."""
    cleaned = copy.deepcopy(view)

    def _strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {
                k: _strip(v)
                for k, v in node.items()
                if k not in FORBIDDEN_VIEW_KEYS
            }
        if isinstance(node, list):
            return [_strip(x) for x in node]
        return node

    safe = _strip(cleaned)
    if "nodes" in safe and isinstance(safe["nodes"], list):
        norm_nodes = []
        for n in safe["nodes"]:
            if not isinstance(n, dict):
                continue
            item: dict[str, Any] = {
                "id": str(n.get("id", "")),
                "x": float(n.get("x", 0.5)),
                "y": float(n.get("y", 0.5)),
                "label": str(n.get("label", n.get("id", ""))),
                "spoken": bool(n.get("spoken", False)),
                "public_stance": n.get("public_stance"),
            }
            for opt_k in ("class_group", "network_role", "group", "community_id", "degree", "is_bridge"):
                if opt_k in n:
                    item[opt_k] = n[opt_k]
            norm_nodes.append(item)
        safe["nodes"] = norm_nodes
    return assert_json_roundtrip(safe)


def validate_survey_result(result: Any) -> tuple[bool, list[str]]:
    issues: list[str] = []
    if not isinstance(result, dict):
        return False, ["survey result is not a dict."]
    required = (
        "method",
        "frame_n",
        "invited_n",
        "responded_n",
        "valid_n",
        "support_n",
        "response_rate",
        "support_rate",
        "warnings",
    )
    for field in required:
        if field not in result:
            issues.append(f"survey result missing '{field}'.")
    valid_n = result.get("valid_n")
    support_rate = result.get("support_rate")
    if valid_n == 0 and support_rate is not None:
        issues.append("Zero valid_n must produce support_rate=None, never 0.")
    return len(issues) == 0, issues


def validate_audit_item(item: Any) -> tuple[bool, list[str]]:
    issues: list[str] = []
    if not isinstance(item, dict):
        return False, ["audit item is not a dict."]
    for field in ("method", "coverage_pp", "sampling_pp", "nonresponse_pp", "reporting_pp", "total_pp", "reason"):
        if field not in item:
            issues.append(f"audit item missing '{field}'.")
    return len(issues) == 0, issues
