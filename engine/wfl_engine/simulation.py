"""The per-round agent-based loop.

One round is: read (all agents read the same frozen previous-round record) ->
decide (independent Bernoulli draw per agent) -> commit (one event per speaker).

Expression model (``abm-1``), a teaching assumption of the silenced-spiral
lesson, not an estimate of a psychological parameter::

    q_i = (same_stance_visible + 1) / (judgeable_visible + 2)     # smoothed
    p_i = sigmoid(logit(base) + pressure * (2 * q_i - 1))
    spoken_i = u_i < p_i          with u_i ~ U[0,1) addressed by
                                  (seed, "speak", round, agent_id)

``q`` is 0.5 when nothing judgeable is visible, so round 1 is driven by ``base``
alone.  ``feedback=false`` removes previous-round *endogenous* opinions from the
visible record while keeping same-round *external* events (the student's post).
``cooldown=c`` blocks anyone who spoke in any of the previous ``c`` rounds.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from . import rng
from .domain import (
    NEUTRAL,
    OPPOSE,
    SUPPORT,
    invalid_snapshot,
    out_of_range,
    round_metrics,
    seal,
    sigmoid,
    logit,
    num,
)

_TEXT = {
    SUPPORT: [
        "统一门禁能保证作息，我支持。",
        "晚上确实该管一管，我赞成。",
        "有门禁安全些，我支持这个安排。",
    ],
    OPPOSE: [
        "大学生该自己安排时间，我反对。",
        "一刀切的门禁不合适，我反对。",
        "社团和晚自习会被卡住，我不赞成。",
    ],
    NEUTRAL: [
        "再看看吧，我说不好。",
        "两种说法都有道理。",
    ],
}


def _speech_text(seed: int, rnd: int, agent_id: str, stance: str) -> str:
    opts = _TEXT.get(stance, _TEXT[NEUTRAL])
    return opts[rng.randint_below(len(opts), seed, "text", rnd, agent_id)]


def visible_events(
    state: Dict[str, Any], agent: Dict[str, Any], rnd: int
) -> List[Dict[str, Any]]:
    """Events this agent can see when deciding at ``rnd`` (read-only)."""
    watch = set(agent["watch"])
    feedback = bool(state["params"].get("feedback", True))
    out: List[Dict[str, Any]] = []
    if feedback:
        out.extend(
            e
            for e in state["events"]
            if e["round"] == rnd - 1 and e["kind"] == "speech" and e["actor_id"] in watch
        )
    # External events are exogenous: they survive a feedback cut-off.  A post
    # with an explicit (possibly empty) audience is visible only to that
    # audience; ``targets`` absent means a broadcast.
    out.extend(
        e
        for e in state["events"]
        if e["round"] == rnd
        and e["kind"] == "external"
        and ("targets" not in e or agent["id"] in e["targets"])
    )
    out.sort(key=lambda e: e["id"])
    return out


def _q_value(state: Dict[str, Any], agent: Dict[str, Any], vis: List[Dict[str, Any]]) -> float:
    mine = agent["private_stance"]
    same = 0
    judgeable = 0
    for e in vis:
        st = e.get("stance")
        if st not in (SUPPORT, OPPOSE):
            continue
        judgeable += 1
        if st == mine:
            same += 1
    return (same + 1.0) / (judgeable + 2.0)


def _blocked(state: Dict[str, Any], agent_id: str, rnd: int) -> bool:
    c = int(state["params"].get("cooldown", 0) or 0)
    if c <= 0:
        return False
    lo = max(0, rnd - c)
    for d in state.get("decisions", []):
        if d["agent_id"] == agent_id and d["spoken"] and lo <= d["round"] < rnd:
            return True
    return False


def step(state: Dict[str, Any]) -> Dict[str, Any]:
    """Advance exactly one round; returns a new sealed snapshot."""
    rnd = int(state["round"]) + 1
    if rnd > int(state["rounds"]):
        raise out_of_range(
            f"simulation already at round {state['round']} of {state['rounds']}; "
            "no further rounds were requested"
        )

    new = copy.deepcopy(state)
    new.pop("checksum", None)
    # Canonical storage order: a shuffled ``agents`` array must not be able to
    # change any downstream result or the snapshot checksum.
    new["agents"] = sorted(new["agents"], key=lambda a: a["id"])
    if state.get("model_version") == "threshold-1":
        return _step_threshold(new, rnd)
    if state.get("model_version") == "two-step-1":
        return _step_two_step(new, rnd)
    seed = int(new["seed"])
    base = float(new["params"].get("base", 0.35))
    lam = float(new["params"].get("pressure", 2.0))

    # -- inject scheduled external events exactly once, at this round ---------
    still_pending: List[Dict[str, Any]] = []
    for sched in new.get("scheduled", []):
        if sched["round"] != rnd:
            still_pending.append(sched)
            continue
        ev = {
            "id": sched["id"],
            "round": rnd,
            "actor_id": sched["actor_id"],
            "kind": "external",
            "text": sched["text"],
            "target_id": None,
            "stance": sched.get("stance"),
            "targets": list(sched.get("targets", [])),
            "reach": sched.get("reach"),
        }
        new["events"].append(ev)
    new["scheduled"] = still_pending

    # -- synchronous read / decide / commit ----------------------------------
    # Agents are processed in ascending id order, never in list order, so that
    # shuffling the stored ``agents`` array cannot change any result.  Every
    # draw is addressed by (seed, "speak", round, agent_id) and is therefore
    # independent of request order, branch id and log length.
    new_events: List[Dict[str, Any]] = []
    decisions: List[Dict[str, Any]] = []
    for agent in sorted(new["agents"], key=lambda a: a["id"]):
        vis = visible_events(new, agent, rnd)
        q = _q_value(new, agent, vis)
        p = sigmoid(logit(base) + lam * (2.0 * q - 1.0))
        p = num(p) or 0.0
        draw = rng.uniform01(seed, "speak", rnd, agent["id"])
        cooldown_blocked = _blocked(new, agent["id"], rnd)
        # The comparison uses the *unrounded* probability; ``decisions`` keeps
        # the same unrounded values so an auditor can recompute ``spoken``
        # exactly.  See docs/MODEL.md, "Rounding".
        spoken = bool(draw < p) and not cooldown_blocked
        decisions.append(
            {
                "agent_id": agent["id"],
                "round": rnd,
                "probability": p,
                "draw": draw,
                "exposure_ids": [e["id"] for e in vis],
                "q": q,
                "spoken": spoken,
                "blocked_by_cooldown": cooldown_blocked,
            }
        )
        if spoken:
            stance = agent["private_stance"]
            new_events.append(
                {
                    # Stable, order-independent: round + speaker identity.
                    "id": f"E{rnd:02d}-{agent['id']}",
                    "round": rnd,
                    "actor_id": agent["id"],
                    "kind": "speech",
                    "text": _speech_text(seed, rnd, agent["id"], stance),
                    "target_id": None,
                    "stance": stance,
                }
            )

    new_events.sort(key=lambda e: (e["round"], e["id"]))
    new["events"].extend(new_events)
    new["decisions"].extend(decisions)
    new["round"] = rnd
    m = round_metrics(new, rnd)
    new["history"].append({"round": rnd, **{k: m[k] for k in m}})
    return seal(new)


def _inject_scheduled(new: Dict[str, Any], rnd: int) -> None:
    """Inject due scheduled external events once (shared by all models)."""
    still_pending: List[Dict[str, Any]] = []
    for sched in new.get("scheduled", []):
        if sched["round"] != rnd:
            still_pending.append(sched)
            continue
        new["events"].append(
            {
                "id": sched["id"],
                "round": rnd,
                "actor_id": sched["actor_id"],
                "kind": "external",
                "text": sched["text"],
                "target_id": None,
                "stance": sched.get("stance"),
                "targets": list(sched.get("targets", [])),
                "reach": sched.get("reach"),
            }
        )
    new["scheduled"] = still_pending


def _step_two_step(new: Dict[str, Any], rnd: int) -> Dict[str, Any]:
    """Two-step flow of communication (Lazarsfeld / Katz), ``two-step-1``.

    Two channels, kept analytically separate:

    1. **Mass media -> opinion leaders.**  Each agent has a fixed
       ``media_exposure`` in [0,1].  An agent is *directly reached* this round
       if ``media_exposure >= media_threshold``; these are the first-step
       recipients (opinion leaders).  The mass-media message is a public
       external event that reaches only those agents in the round it is issued.
    2. **Opinion leaders -> their watchers.**  A directly-reached agent can
       pass the message on: they speak about it with probability
       ``base + pressure * credibility`` (their *credibility*, not their
       degree).  Their speech is an ordinary ``speech`` event visible to
       whoever watches them next round -- the second step.

    *Structural centrality* (out-degree) is recorded but never enters any
    probability: no agent gets extra spreading rights for being central.  A
    high-credibility, low-degree agent diffuses exactly as well as a
    high-degree one; the graph only shapes who happens to hear whom.
    """
    seed = int(new["seed"])
    base = float(new["params"].get("base", 0.35))
    lam = float(new["params"].get("pressure", 2.0))
    media_threshold = float(new["params"].get("media_threshold", 0.50))

    _inject_scheduled(new, rnd)

    # First step: the mass-media message is issued in round 1 to agents whose
    # fixed media_exposure clears the threshold (the opinion leaders).
    if rnd == 1:
        reached_ids = sorted(
            a["id"] for a in new["agents"] if float(a.get("media_exposure", 0.0)) >= media_threshold
        )
        new["events"].append(
            {
                "id": f"E{rnd:02d}-media",
                "round": rnd,
                "actor_id": "mass_media",
                "kind": "external",
                "text": "校园媒体：学校正在就晚间统一门禁征求意见，请同学们关注。",
                "target_id": None,
                "stance": None,
                "targets": reached_ids,
                "reach": len(reached_ids),
            }
        )
        # Remember who was directly reached, for the history record.
        new["media_reached_round1"] = reached_ids

    new_events: List[Dict[str, Any]] = []
    decisions: List[Dict[str, Any]] = []
    reached_by_media = set(new.get("media_reached_round1") or [])
    for agent in sorted(new["agents"], key=lambda a: a["id"]):
        vis = visible_events(new, agent, rnd)
        q = _q_value(new, agent, vis)
        direct = agent["id"] in reached_by_media
        cred = float(agent.get("credibility", 0.0))
        if direct and rnd == 1:
            # opinion leaders are primed by the media message: they speak more
            # readily, by their credibility only.
            p = sigmoid(logit(base) + lam * (2.0 * q - 1.0) + lam * cred)
        else:
            p = sigmoid(logit(base) + lam * (2.0 * q - 1.0))
        p = num(p) or 0.0
        draw = rng.uniform01(seed, "speak", rnd, agent["id"])
        spoken = bool(draw < p)
        decisions.append(
            {
                "agent_id": agent["id"],
                "round": rnd,
                "probability": p,
                "draw": draw,
                "exposure_ids": [e["id"] for e in vis],
                "q": q,
                "spoken": spoken,
                "directly_reached": direct,
                "centrality": agent.get("centrality"),
                "credibility": cred,
            }
        )
        if spoken:
            stance = agent["private_stance"]
            new_events.append(
                {
                    "id": f"E{rnd:02d}-{agent['id']}",
                    "round": rnd,
                    "actor_id": agent["id"],
                    "kind": "speech",
                    "text": _speech_text(seed, rnd, agent["id"], stance),
                    "target_id": None,
                    "stance": stance,
                }
            )
    new_events.sort(key=lambda e: (e["round"], e["id"]))
    new["events"].extend(new_events)
    new["decisions"].extend(decisions)
    new["round"] = rnd
    m = round_metrics(new, rnd)
    new["history"].append({"round": rnd, **{k: m[k] for k in m}})
    return seal(new)


def _step_threshold(new: Dict[str, Any], rnd: int) -> Dict[str, Any]:
    """Granovetter threshold cascade (``threshold-1``).

    Each round, every potential participant i compares the fraction of the
    *whole world* already publicly committed (signed) at the start of the round
    against their fixed threshold tau_i:

        committed = |{publicly signed before this round}| / n
        joins_i   = (i not yet signed) and (committed >= tau_i)

    Joining is public and permanent.  This is deterministic given the world:
    there is no per-round draw, so a cascade either happens or it does not.
    ``feedback=false`` still lets people see the committed count (it is a
    public, exogenous record of signatures, not an opinion), so the parameter
    is accepted and reported but does not alter the cascade; cooldown does not
    apply either (a signature is a one-off act).
    """
    n = int(new["n"])

    # -- inject scheduled external events exactly once, at this round ---------
    # A student post queued by ``fork`` is an exogenous *observation* for the
    # lesson-2 world: it is recorded as an ``external`` event (visible only to
    # its fixed audience, only in this round, never counted in the 60-student
    # denominators) and it is NOT allowed to change anyone's threshold -- the
    # Granovetter cascade is driven only by the public count of signatures.
    # This is the documented rule (docs/MODEL.md §8.3): injected, observable,
    # no behavioural effect on the cascade.
    _inject_scheduled(new, rnd)
    # Who has already signed is reconstructed from committed decisions, so the
    # cascade is a pure function of the snapshot (no hidden state).
    already = {
        d["agent_id"]
        for d in new.get("decisions", [])
        if d.get("spoken") and d.get("stance") == SUPPORT
    }
    committed_before = len(already)
    share = committed_before / n if n else 0.0

    new_events: List[Dict[str, Any]] = []
    decisions: List[Dict[str, Any]] = []
    for agent in sorted(new["agents"], key=lambda a: a["id"]):
        aid = agent["id"]
        tau = float(agent.get("threshold", 1.0))
        participant = agent.get("private_stance") == SUPPORT
        joins = participant and aid not in already and share >= tau
        p = 1.0 if joins else 0.0
        decisions.append(
            {
                "agent_id": aid,
                "round": rnd,
                "probability": p,
                "draw": 0.0,
                "exposure_ids": [],
                "q": round(share, 6),
                "spoken": bool(joins),
                "stance": SUPPORT if joins else None,
                "threshold": tau,
            }
        )
        if joins:
            new_events.append(
                {
                    "id": f"E{rnd:02d}-{aid}",
                    "round": rnd,
                    "actor_id": aid,
                    "kind": "speech",
                    "text": f"我公开联署：已有 {committed_before} 人署名，达到了我的门槛。",
                    "target_id": None,
                    "stance": SUPPORT,
                }
            )
    new_events.sort(key=lambda e: (e["round"], e["id"]))
    new["events"].extend(new_events)
    new["decisions"].extend(decisions)
    new["round"] = rnd
    m = round_metrics(new, rnd)
    new["history"].append({"round": rnd, **{k: m[k] for k in m}})
    return seal(new)


def events_visible_upto(
    state: Dict[str, Any], agent_id: str, upto: int
) -> List[Dict[str, Any]]:
    """Trace: everything ``agent_id`` could have seen up to and including ``upto``.

    Only public fields are returned; private state of anyone is never included.
    """
    agent = None
    for a in state["agents"]:
        if a["id"] == agent_id:
            agent = a
            break
    if agent is None:
        raise out_of_range(f"unknown agent_id {agent_id!r}")
    watch = set(agent["watch"])
    out: List[Dict[str, Any]] = []
    for e in state["events"]:
        if e["round"] > upto:
            continue
        if e["kind"] == "speech" and e["actor_id"] in watch:
            out.append(_public_event(e))
        elif e["kind"] == "speech" and e["actor_id"] == agent_id:
            out.append(_public_event(e))
        elif e["kind"] == "external" and (
            "targets" not in e or agent_id in e["targets"]
        ):
            out.append(_public_event(e))
    out.sort(key=lambda e: (e["round"], e["id"]))
    return out


def _public_event(e: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": e["id"],
        "round": e["round"],
        "actor_id": e["actor_id"],
        "kind": e["kind"],
        "text": e["text"],
        "target_id": e.get("target_id"),
    }
