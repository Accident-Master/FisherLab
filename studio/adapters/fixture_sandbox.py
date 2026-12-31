"""Clearly-labeled sandbox.v1 protocol test double (used by FixtureBackend ONLY).

Strictly NOT a competing ABM engine: provides deterministic, transparent sample
world creation, threaded conversations, user injection, prepare/context/submit/commit
round lifecycle, and strict `STALE_PLAN` / `INVALID_INTENT` validation so V2.1 UI
and persistence can be developed and tested before the real engine publishes sandbox.v1.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import random
from typing import Any

from .protocol import (
    SANDBOX_ACTIONS,
    SANDBOX_EXTENSION_KEY,
    SANDBOX_MODES,
    assert_json_roundtrip,
    make_error,
    make_ok,
    sanitize_view,
)

SANDBOX_FIXTURE_WARNING = "界面样例（未接新版 sandbox.v1 引擎）：当前开放沙盘运行在协议替身模式，仅用于界面流程与契约验证。"

_SAMPLE_REPLIES_GENERIC = (
    "方案细节还需要说清楚，比如具体适用范围和申请流程怎么算？",
    "我有点担心执行起来会不会一刀切，希望能公布过渡期安排。",
    "如果能把规则透明化并留出反馈渠道，我愿意再观察一下。",
    "身边确实有人支持也有人顾虑，先听听不同群体的实际困难吧。",
)


def _world_rev(snap: dict[str, Any]) -> str:
    """Stable content digest representing world state revision."""
    raw = json.dumps(snap, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "rev-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _stable_rng(*parts: Any) -> random.Random:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _make_custom_nodes(n: int, seed: int) -> list[dict[str, Any]]:
    rng = _stable_rng("custom-nodes", seed, n)
    nodes = []
    cols = max(2, int(math.ceil(math.sqrt(n))))
    rows = max(2, int(math.ceil(n / cols)))
    for i in range(n):
        gx = i % cols
        gy = i // cols
        x = 0.08 + 0.84 * (gx / max(1, cols - 1)) + rng.uniform(-0.025, 0.025)
        y = 0.10 + 0.80 * (gy / max(1, rows - 1)) + rng.uniform(-0.025, 0.025)
        aid = f"A{i + 1:03d}"
        nodes.append({
            "id": aid,
            "label": f"居民{i + 1:03d}",
            "x": round(max(0.05, min(0.95, x)), 4),
            "y": round(max(0.05, min(0.95, y)), 4),
            "class_group": f"社群{chr(65 + (i % 3))}",
            "private_stance": "support" if rng.random() < 0.55 else "oppose",
            "trust": round(rng.uniform(0.3, 0.8), 3),
        })
    return nodes


def _make_custom_edges(nodes: list[dict[str, Any]], degree: int, seed: int) -> list[dict[str, str]]:
    rng = _stable_rng("custom-edges", seed, len(nodes), degree)
    ids = [n["id"] for n in nodes]
    edges: list[dict[str, str]] = []
    k = max(1, min(degree, len(ids) - 1))
    seen: set[tuple[str, str]] = set()
    for aid in ids:
        others = [x for x in ids if x != aid]
        picks = rng.sample(others, min(k, len(others)))
        for t in picks:
            pair = (aid, t) if aid < t else (t, aid)
            if pair not in seen:
                seen.add(pair)
                edges.append({"source": aid, "target": t, "kind": "social"})
    return edges


def _custom_view(snap: dict[str, Any]) -> dict[str, Any]:
    r = int(snap["round"])
    round_events = [e for e in snap["events"] if int(e["round"]) == r]
    spoken_ids = {
        str(e["actor_id"])
        for e in round_events
        if e["kind"] in ("comment", "reply", "quote") and e["actor_id"] not in ("root", "external_user")
    }
    has_prop = bool(snap.get("proposition"))
    sup_n = 0
    if has_prop:
        for aid in spoken_ids:
            ev = next((e for e in round_events if e["actor_id"] == aid and e["kind"] in ("comment", "reply", "quote")), None)
            if ev and ev.get("stance") == "support":
                sup_n += 1
    public_rate = (round(sup_n / len(spoken_ids), 6) if (has_prop and spoken_ids) else None)
    nodes_pub = []
    for n in snap["roster"]:
        aid = n["id"]
        is_sp = aid in spoken_ids
        ev = next((e for e in round_events if e["actor_id"] == aid and e["kind"] in ("comment", "reply", "quote")), None) if is_sp else None
        nodes_pub.append({
            "id": aid,
            "label": n["label"],
            "x": n["x"],
            "y": n["y"],
            "class_group": n["class_group"],
            "spoken": is_sp,
            "public_stance": (ev.get("stance") if (ev and has_prop) else None),
        })
    raw_view = {
        "run_id": snap["run_id"],
        "branch_id": snap["branch_id"],
        "round": r,
        "rounds": snap["rounds"],
        "nodes": nodes_pub,
        "edges": snap["edges"],
        "events": round_events,
        "metrics": {
            "population_n": len(snap["roster"]),
            "speaker_n": len(spoken_ids),
            "support_speaker_n": (sup_n if has_prop else None),
            "public_support_rate": public_rate,
            "comment_n": sum(1 for e in round_events if e["kind"] == "comment"),
            "reply_n": sum(1 for e in round_events if e["kind"] == "reply"),
            "like_n": sum(1 for e in round_events if e["kind"] == "like"),
            "repost_n": sum(1 for e in round_events if e["kind"] == "repost"),
            "quote_n": sum(1 for e in round_events if e["kind"] == "quote"),
        },
    }
    return sanitize_view(raw_view)


def _wrap_w(snap: dict[str, Any]) -> dict[str, Any]:
    return {
        "snapshot": assert_json_roundtrip(snap),
        "view": _custom_view(snap),
        "world_revision": _world_rev(snap),
        "scenario": "custom",
        "mode": snap["mode"],
    }


def _pack_opaque(kind: str, obj: dict[str, Any]) -> dict[str, Any]:
    return {"_fixture_kind": kind, **copy.deepcopy(obj)}


def handle_sandbox_fixture_op(op: str, req_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Handle the 8 sandbox.v1 ops for FixtureBackend; return None if not a sandbox op."""
    if op == "create_custom_world":
        topic = str(payload.get("topic", "")).strip()
        if not (1 <= len(topic) <= 4000):
            return make_error(req_id, "BAD_REQUEST", "topic must be 1..4000 chars.")
        n = int(payload.get("n", 60))
        rounds = int(payload.get("rounds", 6))
        if not (2 <= n <= 300) or not (1 <= rounds <= 30):
            return make_error(req_id, "OUT_OF_RANGE", "n must be 2..300 and rounds 1..30.")
        mode = str(payload.get("mode", "abm"))
        if mode not in SANDBOX_MODES:
            return make_error(req_id, "UNSUPPORTED", f"Unsupported mode: {mode!r}.")
        llm_per_round = int(payload.get("llm_per_round", 0))
        if mode == "abm" and llm_per_round != 0:
            return make_error(req_id, "BAD_REQUEST", "abm mode requires llm_per_round=0.")
        if llm_per_round < 0 or llm_per_round > min(n, 12):
            return make_error(req_id, "OUT_OF_RANGE", "llm_per_round out of range.")
        sources = list(payload.get("sources") or [])
        if len(sources) > 5:
            return make_error(req_id, "OUT_OF_RANGE", "At most 5 sources allowed.")
        seed = int(payload.get("seed", 42))
        net = payload.get("network") or {"kind": "random", "degree": min(8, n - 1)}
        deg = int(net.get("degree", min(8, n - 1)))
        if not (1 <= deg <= n - 1):
            return make_error(req_id, "OUT_OF_RANGE", "network.degree must be 1..n-1.")
        roster = _make_custom_nodes(n, seed)
        edges = _make_custom_edges(roster, deg, seed)
        root_ev = {
            "id": "E00-root",
            "round": 0,
            "actor_id": "root",
            "kind": "root",
            "text": topic,
            "target_id": None,
            "parent_event_id": None,
            "stance": None,
            "origin": "user",
            "evidence_ids": [str(s.get("id", "")) for s in sources if isinstance(s, dict) and s.get("id")],
        }
        snap = {
            "schema_version": "fixture-sandbox-1",
            "scenario": "custom",
            "run_id": f"fx-sb-{seed}-{hashlib.sha256(topic.encode()).hexdigest()[:6]}",
            "branch_id": "main",
            "seed": seed,
            "round": 0,
            "rounds": rounds,
            "mode": mode,
            "topic": topic,
            "proposition": payload.get("proposition"),
            "region": payload.get("region"),
            "event_type": payload.get("event_type"),
            "as_of": payload.get("as_of"),
            "llm_per_round": llm_per_round,
            "director": payload.get("director") or {"kind": "natural", "params": {}},
            "sources": sources,
            "roster": roster,
            "edges": edges,
            "events": [root_ev],
            "pending_events": [],
            "decisions": [],
            "seq": 1,
        }
        w = _wrap_w(snap)
        w["effective_config"] = {
            "mode": mode,
            "n": n,
            "rounds": rounds,
            "llm_per_round": llm_per_round,
            "director": snap["director"],
            "sources_n": len(sources),
        }
        return make_ok(req_id, w, warnings=[SANDBOX_FIXTURE_WARNING])

    if op == "inject_user_event":
        snap = copy.deepcopy(payload.get("snapshot"))
        if not isinstance(snap, dict) or snap.get("schema_version") != "fixture-sandbox-1":
            return make_error(req_id, "INVALID_SNAPSHOT", "Expected fixture-sandbox-1 snapshot.")
        if payload.get("world_revision") != _world_rev(snap):
            return make_error(req_id, "STALE_PLAN", "world_revision mismatch.")
        text = str(payload.get("text", "")).strip()
        if not (1 <= len(text) <= 280):
            return make_error(req_id, "BAD_REQUEST", "text must be 1..280 chars.")
        reach = int(payload.get("reach", 1))
        if not (1 <= reach <= len(snap["roster"])):
            return make_error(req_id, "OUT_OF_RANGE", "reach must be 1..n.")
        parent_id = payload.get("parent_event_id")
        if parent_id is not None and not any(e["id"] == parent_id for e in snap["events"]):
            return make_error(req_id, "BAD_REQUEST", "parent_event_id not visible.")
        next_r = int(snap["round"]) + 1
        eid = f"E{next_r:02d}-user-{snap['seq']}"
        snap["seq"] += 1
        stance = payload.get("stance") if snap.get("proposition") else None
        ev = {
            "id": eid,
            "round": next_r,
            "actor_id": "external_user",
            "kind": "user_post",
            "text": text,
            "target_id": None,
            "parent_event_id": parent_id,
            "stance": stance,
            "origin": "user",
            "evidence_ids": [],
            "reach": reach,
        }
        snap["pending_events"].append(ev)
        w = _wrap_w(snap)
        w["scheduled_event_id"] = eid
        w["effective_round"] = next_r
        return make_ok(req_id, w, warnings=[SANDBOX_FIXTURE_WARNING])

    if op == "prepare_round":
        snap = payload.get("snapshot")
        if not isinstance(snap, dict) or snap.get("schema_version") != "fixture-sandbox-1":
            return make_error(req_id, "INVALID_SNAPSHOT", "Expected fixture-sandbox-1 snapshot.")
        base_rev = _world_rev(snap)
        if payload.get("world_revision") != base_rev:
            return make_error(req_id, "STALE_PLAN", "world_revision mismatch.")
        if int(snap["round"]) >= int(snap["rounds"]):
            return make_error(req_id, "OUT_OF_RANGE", "Already at final round.")
        target_r = int(snap["round"]) + 1
        limit = int(payload.get("limit", snap.get("llm_per_round", 0)))
        limit = max(0, min(limit, int(snap.get("llm_per_round", 0))))
        roster = snap["roster"]
        rng = _stable_rng(snap["seed"], target_r, "tasks", snap["mode"])
        ids = [n["id"] for n in roster]
        picked = rng.sample(ids, min(limit, len(ids))) if limit > 0 else []
        tasks = [{"task_id": f"T{target_r}-{idx+1}", "agent_id": aid} for idx, aid in enumerate(picked)]
        plan_id = f"P{target_r}-{base_rev[-6:]}-{payload.get('action_id','')[:8]}"
        plan = _pack_opaque("plan", {
            "plan_id": plan_id,
            "base_revision": base_rev,
            "round": target_r,
            "tasks": tasks,
            "action_id": str(payload.get("action_id", "")),
        })
        return make_ok(req_id, {
            "plan": plan,
            "plan_id": plan_id,
            "base_revision": base_rev,
            "round": target_r,
            "tasks": tasks,
            "rule_agent_n": len(roster) - len(tasks),
        }, warnings=[SANDBOX_FIXTURE_WARNING])

    if op == "get_agent_context":
        snap = payload.get("snapshot")
        plan = payload.get("plan")
        task_id = str(payload.get("task_id", ""))
        if not isinstance(snap, dict) or not isinstance(plan, dict) or plan.get("_fixture_kind") != "plan":
            return make_error(req_id, "INVALID_SNAPSHOT", "Invalid snapshot or plan.")
        if plan.get("base_revision") != _world_rev(snap):
            return make_error(req_id, "STALE_PLAN", "Plan revision stale.")
        task = next((t for t in plan.get("tasks", []) if t["task_id"] == task_id), None)
        if not task:
            return make_error(req_id, "NO_RESOURCE", f"Task {task_id!r} not in plan.")
        aid = task["agent_id"]
        node = next(n for n in snap["roster"] if n["id"] == aid)
        visible_events = [
            e for e in snap["events"]
            if int(e["round"]) <= int(snap["round"]) and e["actor_id"] != aid
        ][-8:]
        # Ensure root post is always visible
        root_ev = next((e for e in snap["events"] if e["kind"] == "root"), None)
        if root_ev and all(e["id"] != root_ev["id"] for e in visible_events):
            visible_events.insert(0, root_ev)
        sources = snap.get("sources") or []
        vis_ev_ids = [e["id"] for e in visible_events]
        vis_src_ids = [str(s.get("id", "")) for s in sources if isinstance(s, dict) and s.get("id")]
        ctx_id = f"C-{plan['plan_id']}-{task_id}"
        model_input = {
            "topic": snap["topic"],
            "proposition": snap.get("proposition"),
            "role_brief": f"{node['label']}（{node['class_group']}），普通合成受访者。",
            "own_state_brief": f"第 {plan['round']} 轮，目前处于观察讨论状态。",
            "visible_events": [{"id": e["id"], "text": e["text"]} for e in visible_events],
            "memories": [{"id": e["id"], "text": e["text"]} for e in visible_events[-3:]],
            "sources": [{"id": s["id"], "text": str(s.get("text", ""))[:500]} for s in sources if isinstance(s, dict) and s.get("id")],
            "allowed_actions": list(SANDBOX_ACTIONS),
        }
        return make_ok(req_id, {
            "task_id": task_id,
            "agent_id": aid,
            "context_id": ctx_id,
            "allowed_actions": list(SANDBOX_ACTIONS),
            "visible_event_ids": vis_ev_ids,
            "visible_source_ids": vis_src_ids,
            "model_input": model_input,
        }, warnings=[SANDBOX_FIXTURE_WARNING])

    if op == "submit_action_intents":
        snap = payload.get("snapshot")
        plan = payload.get("plan")
        results = payload.get("results")
        if not isinstance(snap, dict) or not isinstance(plan, dict) or not isinstance(results, list):
            return make_error(req_id, "BAD_REQUEST", "Invalid snapshot, plan, or results.")
        if plan.get("base_revision") != _world_rev(snap):
            return make_error(req_id, "STALE_PLAN", "Plan revision stale.")
        tasks = list(plan.get("tasks") or [])
        expected_ids = {t["task_id"] for t in tasks}
        seen_ids: set[str] = set()
        accepted: list[str] = []
        fallbacks: list[dict[str, str]] = []
        stored_results: list[dict[str, Any]] = []
        for res in results:
            if not isinstance(res, dict):
                return make_error(req_id, "INVALID_INTENT", "Result item must be dict.")
            tid = str(res.get("task_id", ""))
            if tid not in expected_ids or tid in seen_ids:
                return make_error(req_id, "INVALID_INTENT", f"Missing, duplicate, or unknown task_id: {tid!r}.")
            seen_ids.add(tid)
            status = res.get("status")
            ctx_id = res.get("context_id")
            expected_ctx = f"C-{plan['plan_id']}-{tid}"
            if status == "ok":
                if ctx_id != expected_ctx or not isinstance(res.get("intent"), dict):
                    return make_error(req_id, "INVALID_INTENT", f"Bad context_id or missing intent for {tid}.")
                intent = res["intent"]
                act = intent.get("action")
                if act not in SANDBOX_ACTIONS:
                    fallbacks.append({"task_id": tid, "reason": "invalid_output"})
                    stored_results.append({"task_id": tid, "status": "fallback", "origin": "rule", "intent": None, "reason": "invalid_output"})
                    continue
                accepted.append(tid)
                stored_results.append(copy.deepcopy(res))
            elif status == "fallback":
                reason = str(res.get("reason") or "unavailable")
                fallbacks.append({"task_id": tid, "reason": reason})
                stored_results.append({"task_id": tid, "status": "fallback", "origin": "rule", "intent": None, "reason": reason})
            else:
                return make_error(req_id, "INVALID_INTENT", f"Unknown result status: {status!r}.")
        if seen_ids != expected_ids:
            return make_error(req_id, "INVALID_INTENT", "Result set does not match plan tasks.")
        batch_id = f"B-{plan['plan_id']}"
        batch = _pack_opaque("batch", {
            "batch_id": batch_id,
            "plan_id": plan["plan_id"],
            "base_revision": plan["base_revision"],
            "results": stored_results,
            "accepted_task_ids": accepted,
            "fallbacks": fallbacks,
        })
        return make_ok(req_id, {
            "batch": batch,
            "batch_id": batch_id,
            "accepted_task_ids": accepted,
            "fallbacks": fallbacks,
        }, warnings=[SANDBOX_FIXTURE_WARNING])

    if op == "commit_round":
        snap = copy.deepcopy(payload.get("snapshot"))
        plan = payload.get("plan")
        batch = payload.get("batch")
        if not isinstance(snap, dict) or not isinstance(plan, dict) or not isinstance(batch, dict):
            return make_error(req_id, "BAD_REQUEST", "Invalid commit_round inputs.")
        if plan.get("base_revision") != _world_rev(snap) or batch.get("plan_id") != plan.get("plan_id"):
            return make_error(req_id, "STALE_PLAN", "Plan or batch does not match snapshot.")
        return _advance_custom_snapshot(req_id, snap, plan=plan, batch=batch)

    if op == "get_conversation_tree":
        snap = payload.get("snapshot")
        if not isinstance(snap, dict) or snap.get("schema_version") != "fixture-sandbox-1":
            return make_error(req_id, "INVALID_SNAPSHOT", "Expected fixture-sandbox-1 snapshot.")
        through_r = int(payload.get("through_round", snap["round"]))
        root_id = payload.get("root_event_id")
        evs = [copy.deepcopy(e) for e in snap["events"] if int(e["round"]) <= through_r]
        if root_id is not None:
            keep = {str(root_id)}
            changed = True
            while changed:
                changed = False
                for e in evs:
                    if e.get("parent_event_id") in keep and e["id"] not in keep:
                        keep.add(e["id"])
                        changed = True
            evs = [e for e in evs if e["id"] in keep]
        return make_ok(req_id, {"root_event_id": root_id, "events": evs, "through_round": through_r}, warnings=[SANDBOX_FIXTURE_WARNING])

    if op == "get_agent_memory":
        snap = payload.get("snapshot")
        if not isinstance(snap, dict) or snap.get("schema_version") != "fixture-sandbox-1":
            return make_error(req_id, "INVALID_SNAPSHOT", "Expected fixture-sandbox-1 snapshot.")
        aid = str(payload.get("agent_id", ""))
        through_r = int(payload.get("through_round", snap["round"]))
        k = max(1, min(20, int(payload.get("k", 6))))
        seen = [e for e in snap["events"] if int(e["round"]) <= through_r]
        items = [
            {"event_id": e["id"], "round": e["round"], "text": e["text"], "score": round(0.5 + 0.5 * (e["round"] / max(1, through_r)), 3), "kind": e["kind"]}
            for e in seen[-k:]
        ]
        return make_ok(req_id, {"agent_id": aid, "through_round": through_r, "items": items}, warnings=[SANDBOX_FIXTURE_WARNING])

    return None


def _advance_custom_snapshot(
    req_id: str,
    snap: dict[str, Any],
    *,
    plan: dict[str, Any] | None = None,
    batch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if int(snap["round"]) >= int(snap["rounds"]):
        return make_error(req_id, "OUT_OF_RANGE", "Already at final round.")
    next_r = int(snap["round"]) + 1
    by_ev_id = {e["id"]: e for e in snap["events"]}

    # Inject pending user events scheduled for next_r exactly once
    still_pending = []
    for pev in snap.get("pending_events", []):
        if int(pev.get("round", next_r)) == next_r:
            clean_ev = {k: v for k, v in pev.items() if k != "reach"}
            snap["events"].append(clean_ev)
            by_ev_id[clean_ev["id"]] = clean_ev
        else:
            still_pending.append(pev)
    snap["pending_events"] = still_pending

    counts = {"deepseek": 0, "mock": 0, "rule": 0, "fallback": 0}
    outcomes: list[dict[str, Any]] = []
    handled_agents: set[str] = set()

    if plan and batch:
        task_agent = {t["task_id"]: t["agent_id"] for t in plan.get("tasks", [])}
        for res in batch.get("results", []):
            tid = res["task_id"]
            aid = task_agent[tid]
            handled_agents.add(aid)
            if res["status"] == "ok":
                intent = res["intent"]
                origin = res.get("origin", "mock")
                counts[origin] = counts.get(origin, 0) + 1
                act = intent["action"]
                ev_id = None
                if act != "silent":
                    ev_id = f"E{next_r:02d}-{aid}-{snap['seq']}"
                    snap["seq"] += 1
                    parent = intent.get("parent_event_id")
                    parent_actor = by_ev_id[parent]["actor_id"] if parent in by_ev_id else None
                    new_ev = {
                        "id": ev_id,
                        "round": next_r,
                        "actor_id": aid,
                        "kind": act,
                        "text": intent.get("text", ""),
                        "target_id": parent_actor,
                        "parent_event_id": parent,
                        "stance": intent.get("stance") if snap.get("proposition") else None,
                        "origin": origin,
                        "evidence_ids": list(intent.get("evidence_ids") or []),
                    }
                    snap["events"].append(new_ev)
                    by_ev_id[ev_id] = new_ev
                outcomes.append({"task_id": tid, "agent_id": aid, "action": act, "event_id": ev_id, "origin": origin})
            else:
                counts["rule"] += 1
                counts["fallback"] += 1
                outcomes.append({"task_id": tid, "agent_id": aid, "action": "silent", "event_id": None, "origin": "rule"})

    # Simple deterministic rule activity for non-LLM agents
    has_prop = bool(snap.get("proposition"))
    recent_evs = [e for e in snap["events"] if int(e["round"]) < next_r]
    for node in snap["roster"]:
        aid = node["id"]
        if aid in handled_agents:
            continue
        counts["rule"] += 1
        rng = _stable_rng(snap["seed"], next_r, aid, "sb-rule")
        if rng.random() < 0.14:
            parent_ev = rng.choice(recent_evs) if recent_evs else None
            kind = "reply" if (parent_ev and parent_ev["kind"] != "root" and rng.random() < 0.5) else "comment"
            ev_id = f"E{next_r:02d}-{aid}-{snap['seq']}"
            snap["seq"] += 1
            txt = rng.choice(_SAMPLE_REPLIES_GENERIC)
            new_ev = {
                "id": ev_id,
                "round": next_r,
                "actor_id": aid,
                "kind": kind,
                "text": txt,
                "target_id": parent_ev["actor_id"] if parent_ev else None,
                "parent_event_id": parent_ev["id"] if parent_ev else None,
                "stance": (node["private_stance"] if has_prop else None),
                "origin": "rule",
                "evidence_ids": ([parent_ev["id"]] if parent_ev else []),
            }
            snap["events"].append(new_ev)
            by_ev_id[ev_id] = new_ev

    snap["round"] = next_r
    w = _wrap_w(snap)
    if plan and batch:
        w.update({
            "plan_id": plan["plan_id"],
            "batch_id": batch["batch_id"],
            "counts": counts,
            "outcomes": outcomes,
        })
    return make_ok(req_id, w, warnings=[SANDBOX_FIXTURE_WARNING])


def step_custom_abm_fixture(req_id: str, snap: dict[str, Any]) -> dict[str, Any]:
    if snap.get("mode") != "abm":
        return make_error(req_id, "BAD_REQUEST", "Only abm mode may call step directly on custom world.")
    return _advance_custom_snapshot(req_id, copy.deepcopy(snap))
