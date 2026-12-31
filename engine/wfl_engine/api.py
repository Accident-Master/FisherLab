"""The single public entry point of the engine.

    from wfl_engine.api import dispatch
    reply = dispatch(request)

``request`` and ``reply`` are plain ``dict`` objects that survive a standard
JSON round trip.  The engine keeps **no** user session: every call carries the
complete snapshot, and every reply is a pure function of that snapshot.

Nothing in this module reads the clock, the network or any process-global
random state, so identical requests always produce identical replies
(``docs/MODEL.md``).
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable, Dict, List, Optional

from . import branches, custom as custom_mod, custom_tools
from . import interview as interview_mod
from . import memory as memory_mod
from . import personas as personas_mod
from . import retrieve as retrieve_mod
from . import scan as scan_mod
from . import simulation, survey
from .fisherlab import (
    EXTENSION_DECLARATION as FL_EXTENSION_DECLARATION,
    FISHERLAB_EXTENSION as FL_EXTENSION_KEY,
    FISHERLAB_OPS as FL_OPS,
    events as fl_events,
    experiments as fl_experiments,
    measures as fl_measures,
    memory as fl_memory_mod,
    sampling as fl_sampling,
)
from .domain import (
    ENGINE_VERSION,
    MODEL_VERSION,
    PROTOCOL,
    SCENARIOS,
    SNAPSHOT_SCHEMA,
    SUPPORT,
    WflError,
    bad_request,
    build_world,
    canon,
    make_view,
    normalise_params,
    num,
    out_of_range,
    private_nodes,
    private_thresholds,
    public_decisions,
    scenario_spec,
    unsupported,
    validate_snapshot,
)

#: Ops that are actually implemented in this build.  Anything not listed here
#: answers ``UNSUPPORTED``; we never advertise a capability we cannot serve.
CAPABILITIES: List[str] = [
    "health",
    "create",
    "step",
    "survey",
    "reveal",
    "interview",
    "fork",
    "trace",
    "scan",
    "retrieve",
    "memory",
    "personas",
    # sandbox.v1 extension
    "create_custom_world",
    "prepare_round",
    "get_agent_context",
    "submit_action_intents",
    "commit_round",
    "inject_user_event",
    "get_conversation_tree",
    "get_agent_memory",
    # fisherlab.v1 extension
    *FL_OPS,
]


# --------------------------------------------------------------------------
# deterministic run identity
# --------------------------------------------------------------------------


def _run_id(scenario: str, seed: int, n: int, rounds: int, params: Dict[str, Any]) -> str:
    """A stable identifier derived from the *inputs*, never from a request id."""
    body = {
        "scenario": scenario,
        "seed": seed,
        "n": n,
        "rounds": rounds,
        "params": params,
        "model": MODEL_VERSION,
    }
    h = hashlib.blake2b(canon(body).encode("utf-8"), digest_size=8).hexdigest()
    return f"run-{h}"


# --------------------------------------------------------------------------
# payload helpers
# --------------------------------------------------------------------------


def _payload(request: Dict[str, Any]) -> Dict[str, Any]:
    p = request.get("payload")
    if p is None:
        return {}
    if not isinstance(p, dict):
        raise bad_request("payload must be a JSON object")
    return p


def _snapshot(payload: Dict[str, Any]) -> Dict[str, Any]:
    if "snapshot" not in payload:
        raise bad_request("payload.snapshot is required")
    return validate_snapshot(payload["snapshot"])


def _int_field(payload: Dict[str, Any], key: str, default: Optional[int]) -> Optional[int]:
    if key not in payload or payload[key] is None:
        return default
    v = payload[key]
    if isinstance(v, bool) or not isinstance(v, int):
        raise bad_request(f"payload.{key} must be an integer")
    return v


# --------------------------------------------------------------------------
# ops
# --------------------------------------------------------------------------


def op_health(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "engine_version": ENGINE_VERSION,
        "protocol": PROTOCOL,
        "capabilities": list(CAPABILITIES),
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "model_version": MODEL_VERSION,
        "models": {
            name: str(spec.get("model", MODEL_VERSION)) for name, spec in SCENARIOS.items()
        },
        "scenarios": sorted(SCENARIOS.keys()),
        "extensions": {
            custom_mod.SANDBOX_EXTENSION: custom_mod.EXTENSION_DECLARATION,
            FL_EXTENSION_KEY: FL_EXTENSION_DECLARATION,
        },
        "report_model_version": survey.REPORT_MODEL_VERSION,
        "offline": True,
        "requires_network": False,
        "requires_gpu": False,
        "requires_llm": False,
        "resources": {"retrieval": retrieve_mod.resource_status()},
    }


def op_create(payload: Dict[str, Any]) -> Dict[str, Any]:
    scenario = payload.get("scenario", "campus_gate")
    if not isinstance(scenario, str):
        raise bad_request("payload.scenario must be a string")
    spec = scenario_spec(scenario)

    seed = _int_field(payload, "seed", 42)
    n = _int_field(payload, "n", int(spec["default_n"]))
    rounds = _int_field(payload, "rounds", int(spec["default_rounds"]))
    if seed is None or n is None or rounds is None:
        raise bad_request("seed, n and rounds must be integers")

    params, warnings = normalise_params(payload.get("params"), scenario)
    run_id = _run_id(scenario, seed, n, rounds, params)
    state = build_world(scenario, seed, n, rounds, params, run_id)

    return {
        "snapshot": state,
        "view": make_view(state),
        "scenario_title": spec["title"],
        "scenario": scenario,
        "model_version": state["model_version"],
        "warnings": warnings,
    }


def op_step(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        new_state = custom_mod.step_abm(state)
        out = custom_mod.world_payload(new_state)
        out["warnings"] = []
        return out
    new_state = simulation.step(state)
    return {"snapshot": new_state, "view": make_view(new_state), "warnings": []}


def op_survey(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        out = custom_tools.run_custom_survey(state, payload.get("design", {}))
        result = dict(out["result"])
        warnings = list(result.get("warnings") or [])
        result["warnings"] = warnings
        return {"result": result, "warnings": warnings}
    design = payload.get("design", {})
    out = survey.run_survey(state, design)
    result = dict(out["result"])
    # ``result.warnings`` is a fixed field of the protocol result object; the
    # same strings are also lifted to the envelope's top-level warnings.
    warnings = list(result.get("warnings") or [])
    result["warnings"] = warnings
    return {"result": result, "warnings": warnings}


def op_reveal(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        return custom_tools.reveal_custom(state, payload.get("designs", []))
    designs = payload.get("designs", [])
    if designs is None:
        designs = []
    if not isinstance(designs, list):
        raise bad_request("payload.designs must be an array")

    n = int(state["n"])
    support_n = sum(1 for a in state["agents"] if a["private_stance"] == SUPPORT)
    truth = {
        "n": n,
        "support_n": support_n,
        "support_rate": (support_n / n) if n > 0 else None,
    }

    audits: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for i, design in enumerate(designs):
        try:
            out = survey.run_survey(state, design)
            audit = survey.audit_decomposition(state, out["context"])
            audits.append(audit)
        except WflError as exc:
            # One bad design must not destroy the whole reveal: it is reported
            # in place, in input order, as an undefined audit.
            audits.append(
                {
                    "method": (design or {}).get("method")
                    if isinstance(design, dict)
                    else None,
                    "coverage_pp": None,
                    "sampling_pp": None,
                    "nonresponse_pp": None,
                    "reporting_pp": None,
                    "total_pp": None,
                    "reason": f"design {i} could not be run: {exc.message}",
                }
            )
            warnings.append(f"design[{i}]: {exc.code}: {exc.message}")

    data = {
        "truth": truth,
        "audits": audits,
        "private_nodes": [
            {"id": x["id"], "private_stance": x["private_stance"]}
            for x in private_nodes(state)
        ],
        "decisions": public_decisions(state),
        "round": int(state["round"]),
        "warnings": warnings,
    }
    # Optional lesson-2 reveal field: the fixed thresholds (Granovetter CDF /
    # 45-degree crossing plot).  Absent for campus_gate.
    thresholds = private_thresholds(state)
    if thresholds is not None:
        data["private_thresholds"] = thresholds
    return data


def op_interview(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        if payload.get("mode", "question") != "question":
            raise unsupported(
                "interview scale/consistency are only defined for the campus lesson; "
                "custom worlds support the rule question interview"
            )
        return custom_tools.interview_custom(
            state, payload.get("agent_id"), payload.get("question"), payload.get("history", [])
        )
    agent_id = payload.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        raise bad_request("payload.agent_id must be a non-empty string")
    mode = payload.get("mode", "question")
    if mode == "scale":
        out = interview_mod.scale(state, agent_id)
        return {**out, "warnings": []}
    if mode == "consistency":
        out = interview_mod.consistency_check(state, agent_id)
        return {**out, "warnings": []}
    if mode != "question":
        raise bad_request(
            f"payload.mode must be question|scale|consistency, got {mode!r}"
        )
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip():
        raise bad_request("payload.question must be a non-empty string")
    history = payload.get("history", [])
    out = interview_mod.interview(state, agent_id, question, history)
    warnings = list(out.pop("warnings", []) or [])
    return {**out, "warnings": warnings}


def op_fork(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        return custom_mod.fork_custom(
            state, payload.get("intervention", {"kind": "none"}), payload.get("branch_label")
        )
    intervention = payload.get("intervention", {"kind": "none"})
    label = payload.get("branch_label")
    out = branches.fork(state, intervention, label)
    child = out["snapshot"]
    return {
        "snapshot": child,
        "view": make_view(child),
        "intervention": out["intervention"],
        "warnings": out["warnings"],
    }


def op_trace(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        agent_id = payload.get("agent_id")
        if not isinstance(agent_id, str) or not agent_id:
            raise bad_request("payload.agent_id must be a non-empty string")
        agent = next((a for a in state["agents"] if a["id"] == agent_id), None)
        if agent is None:
            raise out_of_range(f"unknown agent_id {agent_id!r}")
        rnd = _int_field(payload, "round", int(state["round"]))
        if rnd is None or rnd < 0 or rnd > int(state["round"]):
            raise out_of_range(f"payload.round must be in 0..{state['round']} for this snapshot")
        evs = custom_tools._visible_for_agent(state, agent, rnd)
        return {"agent_id": agent_id, "round": rnd,
                "events": [custom_mod.public_event(e) for e in evs], "warnings": []}
    agent_id = payload.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        raise bad_request("payload.agent_id must be a non-empty string")
    rnd = _int_field(payload, "round", int(state["round"]))
    if rnd is None:
        raise bad_request("payload.round must be an integer")
    if rnd < 0 or rnd > int(state["round"]):
        raise out_of_range(
            f"payload.round must be in 0..{state['round']} for this snapshot"
        )
    events = simulation.events_visible_upto(state, agent_id, rnd)
    return {"agent_id": agent_id, "round": rnd, "events": events, "warnings": []}


def op_scan(payload: Dict[str, Any]) -> Dict[str, Any]:
    return scan_mod.run_scan(payload)


def op_retrieve(payload: Dict[str, Any]) -> Dict[str, Any]:
    return retrieve_mod.retrieve(
        query=payload.get("query"),
        k=payload.get("k", 5),
        as_of=payload.get("as_of"),
        filters=payload.get("filters"),
        backend=payload.get("backend"),
    )


def op_memory(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Read-only episodic recall and explicitly triggered reflection.

    ``mode`` selects one of: ``baseline`` (recent 8 + 3 related),
    ``weighted`` (recency x importance x relevance), ``reflect`` (only with an
    explicit ``trigger``), or ``report`` (both recall modes side by side).
    """
    state = _snapshot(payload)
    if custom_mod.is_custom(state):
        return custom_tools.memory_custom(
            state, payload.get("agent_id"), payload.get("mode", "report"),
            payload.get("query"), payload.get("k", 3), payload.get("trigger"),
        )
    agent_id = payload.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        raise bad_request("payload.agent_id must be a non-empty string")
    mode = payload.get("mode", "report")
    if mode not in ("baseline", "weighted", "reflect", "report"):
        raise bad_request(
            f"payload.mode must be baseline|weighted|reflect|report, got {mode!r}"
        )
    query = payload.get("query", "门禁")
    if not isinstance(query, str):
        raise bad_request("payload.query must be a string")

    if mode == "baseline":
        out = memory_mod.recall_baseline(state, agent_id)
        return {**out, "warnings": []}
    if mode == "weighted":
        k = payload.get("k", memory_mod.RELATED_K)
        if isinstance(k, bool) or not isinstance(k, int) or k < 0 or k > 50:
            raise out_of_range("payload.k must be an integer in 0..50")
        out = memory_mod.recall_weighted(state, agent_id, query, k)
        return {**out, "warnings": []}
    if mode == "reflect":
        trigger = payload.get("trigger")
        out = memory_mod.reflect(state, agent_id, trigger)
        return {**out, "warnings": []}
    return {**memory_mod.memory_report(state, agent_id, query), "warnings": []}


def op_personas(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Read-only audit / distribution comparison of the legacy persona bank."""
    mode = payload.get("mode", "audit")
    if mode not in ("audit", "distributions", "summary"):
        raise bad_request(
            f"payload.mode must be audit|distributions|summary, got {mode!r}"
        )
    try:
        if mode == "audit":
            out = personas_mod.audit()
        elif mode == "distributions":
            n = payload.get("n", 961)
            seed = payload.get("seed", 42)
            if isinstance(n, bool) or not isinstance(n, int) or n < 1:
                raise out_of_range("payload.n must be a positive integer")
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise bad_request("payload.seed must be an integer")
            out = personas_mod.distribution_report(n, seed)
        else:
            out = personas_mod.summarise_personas_for_view(payload.get("limit", 10))
    except WflError:
        raise
    except Exception as exc:  # noqa: BLE001 - convert lookup failures to clean errors
        raise personas_mod.no_resource(
            f"persona bank unavailable: {type(exc).__name__}: {exc}"
        )
    warnings = personas_mod.declared_mismatches(out) if mode == "audit" else []
    return {**out, "warnings": warnings}


OPS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "health": op_health,
    "create": op_create,
    "step": op_step,
    "survey": op_survey,
    "reveal": op_reveal,
    "interview": op_interview,
    "fork": op_fork,
    "trace": op_trace,
    "scan": op_scan,
    "retrieve": op_retrieve,
    "memory": op_memory,
    "personas": op_personas,
}


def _op_create_custom_world(payload: Dict[str, Any]) -> Dict[str, Any]:
    cfg = custom_mod.validate_config(payload)
    body = {k: cfg[k] for k in ("topic", "proposition", "region", "event_type", "as_of", "seed",
                                "n", "rounds", "mode", "llm_per_round", "network", "personas",
                                "director", "sources")}
    run_id = "run-custom-" + hashlib.blake2b(canon(body).encode("utf-8"), digest_size=8).hexdigest()
    state = custom_mod.build_custom_world(cfg, run_id)
    out = custom_mod.world_payload(state)
    out["effective_config"] = cfg
    out["warnings"] = []
    return out


def _op_prepare_round(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("prepare_round is only for custom worlds (sandbox.v1)")
    out = custom_mod.prepare_round(state, payload.get("world_revision"), payload.get("action_id"),
                                   payload.get("limit"))
    return out


def _op_get_agent_context(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("get_agent_context is only for custom worlds (sandbox.v1)")
    return custom_mod.get_agent_context(
        state, payload.get("plan"), payload.get("task_id"),
        payload.get("max_visible_events"),
    )


def _op_submit_action_intents(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("submit_action_intents is only for custom worlds (sandbox.v1)")
    return custom_mod.submit_action_intents(state, payload.get("plan"), payload.get("results"))


def _op_commit_round(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("commit_round is only for custom worlds (sandbox.v1)")
    return custom_mod.commit_round(state, payload.get("plan"), payload.get("batch"),
                                   payload.get("action_id"))


def _op_inject_user_event(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("inject_user_event is only for custom worlds (sandbox.v1)")
    return custom_mod.inject_user_event(
        state, payload.get("world_revision"), payload.get("action_id"),
        payload.get("text"), payload.get("stance"), payload.get("reach"),
        payload.get("parent_event_id"),
    )


def _op_get_conversation_tree(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("get_conversation_tree is only for custom worlds (sandbox.v1)")
    return custom_mod.get_conversation_tree(
        state, payload.get("root_event_id"), payload.get("through_round")
    )


def _op_get_agent_memory(payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _snapshot(payload)
    if not custom_mod.is_custom(state):
        raise unsupported("get_agent_memory is only for custom worlds (sandbox.v1)")
    return custom_mod.get_agent_memory(
        state, payload.get("agent_id"), payload.get("through_round"), payload.get("k")
    )


def _op_fl_create(payload: Dict[str, Any]) -> Dict[str, Any]:
    return fl_events.fl_create(payload)


def _op_fl_prepare(payload: Dict[str, Any]) -> Dict[str, Any]:
    return fl_events.fl_prepare(payload)


def _op_fl_commit(payload: Dict[str, Any]) -> Dict[str, Any]:
    return fl_events.fl_commit(payload)


def _op_fl_graph(payload: Dict[str, Any]) -> Dict[str, Any]:
    return fl_events.fl_graph(payload)


def _op_fl_memory(payload: Dict[str, Any]) -> Dict[str, Any]:
    person_state = payload.get("person_state")
    scoped_receipts = payload.get("scoped_receipts")
    if not isinstance(person_state, dict) or not isinstance(scoped_receipts, list):
        raise bad_request("person_state and scoped_receipts are required")
    out = fl_memory_mod.retrieve_person_memory(
        person_state,
        scoped_receipts,
        str(payload.get("query", "")),
        payload.get("cutoff_round", 0),
        payload.get("limit", 6),
    )
    out["warnings"] = []
    return out


def _op_fl_sample(payload: Dict[str, Any]) -> Dict[str, Any]:
    return fl_sampling.fl_sample(payload)


def _op_fl_answer(payload: Dict[str, Any]) -> Dict[str, Any]:
    out = fl_measures.fl_answer(payload)
    out["warnings"] = []
    return out


def _op_fl_estimate(payload: Dict[str, Any]) -> Dict[str, Any]:
    out = fl_measures.fl_estimate(payload)
    out["warnings"] = []
    return out


def _op_fl_compare(payload: Dict[str, Any]) -> Dict[str, Any]:
    out = fl_experiments.fl_compare(payload)
    out["warnings"] = []
    return out


OPS.update({
    "create_custom_world": _op_create_custom_world,
    "prepare_round": _op_prepare_round,
    "get_agent_context": _op_get_agent_context,
    "submit_action_intents": _op_submit_action_intents,
    "commit_round": _op_commit_round,
    "inject_user_event": _op_inject_user_event,
    "get_conversation_tree": _op_get_conversation_tree,
    "get_agent_memory": _op_get_agent_memory,
    # fisherlab.v1
    "fl_create": _op_fl_create,
    "fl_prepare": _op_fl_prepare,
    "fl_commit": _op_fl_commit,
    "fl_graph": _op_fl_graph,
    "fl_memory": _op_fl_memory,
    "fl_sample": _op_fl_sample,
    "fl_answer": _op_fl_answer,
    "fl_estimate": _op_fl_estimate,
    "fl_compare": _op_fl_compare,
})


# --------------------------------------------------------------------------
# envelope
# --------------------------------------------------------------------------


def _ok(request_id: str, data: Dict[str, Any], warnings: List[str]) -> Dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "request_id": request_id,
        "ok": True,
        "data": data,
        "warnings": warnings,
    }


def _err(request_id: str, code: str, message: str, retryable: bool = False) -> Dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "request_id": request_id,
        "ok": False,
        "error": {"code": code, "message": message, "retryable": bool(retryable)},
    }


def dispatch(request: Any) -> Dict[str, Any]:
    """Serve one WFL/1.0 request.  Never raises; failures are ``ok=false``."""
    request_id = ""
    try:
        if not isinstance(request, dict):
            return _err("", "BAD_REQUEST", "request must be a JSON object")

        rid = request.get("request_id")
        if not isinstance(rid, str) or not rid:
            return _err("", "BAD_REQUEST", "request_id must be a non-empty string")
        request_id = rid

        proto = request.get("protocol")
        if proto != PROTOCOL:
            return _err(
                request_id,
                "BAD_REQUEST",
                f"protocol must be {PROTOCOL!r}, got {proto!r}",
            )

        op = request.get("op")
        if not isinstance(op, str) or not op:
            return _err(request_id, "BAD_REQUEST", "op must be a non-empty string")

        handler = OPS.get(op)
        if handler is None:
            return _err(
                request_id,
                "UNSUPPORTED",
                f"op {op!r} is not implemented in engine {ENGINE_VERSION}; "
                f"supported ops: {list(CAPABILITIES)}",
            )

        payload = _payload(request)
        data = handler(payload)
        warnings = list(data.pop("warnings", []) or [])
        return _ok(request_id, data, warnings)

    except WflError as exc:
        return _err(request_id, exc.code, exc.message, exc.retryable)
    except Exception as exc:  # noqa: BLE001 - never leak a traceback to the UI
        return _err(
            request_id,
            "INTERNAL",
            f"{type(exc).__name__}: {exc}",
            retryable=True,
        )
