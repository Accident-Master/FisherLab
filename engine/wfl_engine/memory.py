"""Episodic memory with weighted recall, and explicitly triggered reflection.

Two retrieval modes, both anchored in a real agent's own visible history:

1. **Baseline** (the first thing students meet): the 8 most recent events plus
   3 recall hits.  Honest, simple, and independent of any salience weighting.
2. **Weighted recall**: score = ``w_recency * recency + w_importance *
   importance + w_relevance * relevance`` (the genagents-style memory stream,
   independently implemented here).  Recency is *normalised* against the
   agent's own most recent event, so scores stay comparable when rounds differ.

Hard rules:

* memory never rewrites a stored record.  A reflection is a **new** derived
  entry that cites the event ids it was drawn from; the originals remain
  byte-identical;
* reflection only happens when a trigger is explicitly given
  (``trigger=None`` -> no reflection at all);
* recall only reaches events this agent could actually have seen;
* nothing here mutates a snapshot.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from . import rng
from .domain import agent_by_id, bad_request, out_of_range
from .simulation import events_visible_upto

MEMORY_MODEL_VERSION = "memory-1"

#: Default recall geometry from the task book.
RECENT_K = 8
RELATED_K = 3

#: Weighted-recall coefficients (``memory-1``).  They are a teaching assumption;
#: see docs/MODEL.md, "Memory weights".
DEFAULT_WEIGHTS = {"recency": 1.0, "importance": 1.0, "relevance": 1.0}

#: Half-life of the recency kernel, in rounds.
RECENCY_HALF_LIFE = 2.0

_IMPORTANCE_BY_KIND = {
    "external": 3.0,  # someone outside the 60-member group spoke to them
    "speech": 1.0,
    "own_speech": 1.5,
}


def _round_of(entry: Dict[str, Any]) -> int:
    return int(entry.get("round", 0))


def _recency(rnd: int, current: int) -> float:
    """Exponential decay, normalised to the current round (0-1, newest = 1)."""
    age = max(0, current - rnd)
    return math.pow(0.5, age / RECENCY_HALF_LIFE)


def _importance(entry: Dict[str, Any], agent_id: str) -> float:
    if entry.get("kind") == "external":
        return _IMPORTANCE_BY_KIND["external"]
    if entry.get("actor_id") == agent_id:
        return _IMPORTANCE_BY_KIND["own_speech"]
    return _IMPORTANCE_BY_KIND["speech"]


def _terms(text: str) -> List[str]:
    """Character bigrams for a cheap, dependency-free relevance proxy.

    Good enough to rank a handful of short posts, and it needs no model, no
    network and no cached index -- the base engine must work with the standard
    library alone.
    """
    t = "".join(ch for ch in str(text) if not ch.isspace())
    if len(t) < 2:
        return [t] if t else []
    return [t[i : i + 2] for i in range(len(t) - 1)]


def _relevance(query: str, text: str) -> float:
    """Cosine-ish overlap of bigram bags, in 0-1."""
    a = _terms(query)
    b = _terms(text)
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    inter = len(sa & sb)
    if not inter:
        return 0.0
    return inter / math.sqrt(len(sa) * len(sb))


def build_stream(state: Dict[str, Any], agent_id: str, upto: Optional[int] = None) -> List[Dict[str, Any]]:
    """Every event this agent could have seen, in round/id order (read-only)."""
    agent_by_id(state, agent_id)
    cutoff = int(state["round"]) if upto is None else int(upto)
    if cutoff < 0 or cutoff > int(state["round"]):
        raise out_of_range(f"upto must be in 0..{state['round']}")
    evs = events_visible_upto(state, agent_id, cutoff)
    own = [
        {
            "id": e["id"],
            "round": e["round"],
            "actor_id": e["actor_id"],
            "kind": e["kind"],
            "text": e["text"],
        }
        for e in state["events"]
        if e.get("actor_id") == agent_id
        and e.get("kind") == "speech"
        and e["round"] <= cutoff
    ]
    ids = {e["id"] for e in evs}
    evs = evs + [o for o in own if o["id"] not in ids]
    evs.sort(key=lambda e: (_round_of(e), e["id"]))
    return evs


def recall_baseline(
    state: Dict[str, Any], agent_id: str, upto: Optional[int] = None
) -> Dict[str, Any]:
    """Mode 1: most recent 8 events, plus 3 loosely related ones."""
    stream = build_stream(state, agent_id, upto)
    recent = stream[-RECENT_K:]
    others = stream[: max(0, len(stream) - RECENT_K)]
    related = _top(others, "这类事情", state, agent_id, RELATED_K) if others else []
    return {
        "mode": "recent_plus_related",
        "model_version": MEMORY_MODEL_VERSION,
        "recent": recent,
        "related": related,
        "stream_n": len(stream),
        "weights": None,
    }


def _top(
    entries: Sequence[Dict[str, Any]],
    query: str,
    state: Dict[str, Any],
    agent_id: str,
    k: int,
    weights: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    w = dict(DEFAULT_WEIGHTS if weights is None else weights)
    cur = int(state["round"])
    scored: List[Dict[str, Any]] = []
    for e in entries:
        rec = _recency(_round_of(e), cur)
        imp = _importance(e, agent_id) / 3.0
        rel = _relevance(query, e.get("text", ""))
        score = (
            w.get("recency", 1.0) * rec
            + w.get("importance", 1.0) * imp
            + w.get("relevance", 1.0) * rel
        )
        scored.append(
            {
                "id": e["id"],
                "round": _round_of(e),
                "actor_id": e.get("actor_id"),
                "kind": e.get("kind"),
                "text": e.get("text"),
                "recency": round(rec, 6),
                "importance": round(imp, 6),
                "relevance": round(rel, 6),
                "score": round(score, 6),
            }
        )
    scored.sort(key=lambda x: (-x["score"], x["id"]))
    return scored[: max(0, k)]


def recall_weighted(
    state: Dict[str, Any],
    agent_id: str,
    query: str,
    k: int = RELATED_K,
    upto: Optional[int] = None,
    weights: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Mode 2: normalised recency + importance + relevance, additive and auditable."""
    if not isinstance(query, str):
        raise bad_request("query must be a string")
    stream = build_stream(state, agent_id, upto)
    hits = _top(stream, query, state, agent_id, k, weights)
    return {
        "mode": "weighted",
        "model_version": MEMORY_MODEL_VERSION,
        "query": query,
        "hits": hits,
        "stream_n": len(stream),
        "weights": dict(DEFAULT_WEIGHTS if weights is None else weights),
        "components": {
            "recency": "0.5 ^ (age_in_rounds / 2), normalised to the current round",
            "importance": "external=1.0, own_speech=0.5, other_speech=1/3 (pre-normalised)",
            "relevance": "bigram-overlap cosine in 0-1 (no model, no index)",
        },
    }


REFLECTION_TRIGGERS = (
    "topic_crossed_threshold",
    "student_request",
    "round_boundary_after_external_event",
)


def reflect(
    state: Dict[str, Any],
    agent_id: str,
    trigger: Optional[str] = None,
    upto: Optional[int] = None,
) -> Dict[str, Any]:
    """Generate a derived reflection **only** when a trigger is supplied.

    The reflection is appended as a new record that cites its sources; the
    underlying events are untouched and are returned verbatim for comparison.
    """
    stream = build_stream(state, agent_id, upto)
    if trigger is None:
        return {
            "generated": False,
            "reason": "no explicit trigger: reflections are never generated implicitly",
            "trigger": None,
            "model_version": MEMORY_MODEL_VERSION,
            "unsourced": False,
        }
    if trigger not in REFLECTION_TRIGGERS:
        raise bad_request(
            f"unknown reflection trigger {trigger!r}; allowed: {list(REFLECTION_TRIGGERS)}"
        )
    if not stream:
        return {
            "generated": False,
            "reason": "nothing has been seen yet, so there is nothing to reflect on",
            "trigger": trigger,
            "model_version": MEMORY_MODEL_VERSION,
            "unsourced": False,
        }

    recent = stream[-RECENT_K:]
    ext = [e for e in stream if e.get("kind") == "external"]
    sp = [e for e in stream if e.get("kind") != "external"]
    sources = [e["id"] for e in recent]
    text = (
        f"（{trigger} 触发的反思，不是新的事实）"
        f"我最近看到 {len(sp)} 条同学发言"
        + (f"和 {len(ext)} 条外部帖子" if ext else "")
        + "。这些内容没有改变我记录下来的事实，只是让我把它们重新排了一次顺序。"
    )
    return {
        "generated": True,
        "trigger": trigger,
        "text": text,
        "source_event_ids": sources,
        "model_version": MEMORY_MODEL_VERSION,
        "kind": "reflection",
        "round": int(state["round"]),
        "note": (
            "a reflection is a new derived memory entry; it never overwrites or "
            "edits the original event records"
        ),
    }


def memory_report(state: Dict[str, Any], agent_id: str, query: str = "门禁") -> Dict[str, Any]:
    """Both modes side by side, for the comparison lesson."""
    return {
        "agent_id": agent_id,
        "round": int(state["round"]),
        "baseline": recall_baseline(state, agent_id),
        "weighted": recall_weighted(state, agent_id, query),
        "reflection_without_trigger": reflect(state, agent_id, None),
        "model_version": MEMORY_MODEL_VERSION,
    }
