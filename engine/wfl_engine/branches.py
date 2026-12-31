"""Immutable counterfactual branching.

A fork copies the parent state at the current round and records at most one
*external* event, which becomes visible for exactly one round: the round
produced by the next :func:`simulation.step`.  Branch A (``kind="none"``)
carries no scheduled event at all.

Exogeneity rules (docs/MODEL.md):

* the branch label (``branch_id``) is **not** part of any random address;
* neither request order nor log length enters an address;
* the fixed audience of a post is drawn from a stable address
  ``(seed, "fork-reach", parent_round)`` so both branches would receive the
  same audience if both posted;
* the child keeps its own ``branch_id`` for display only.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from . import rng
from .domain import (
    OPPOSE,
    SUPPORT,
    bad_request,
    canon,
    out_of_range,
    seal,
)

#: The student is an *external* commentator.  That identity keeps them out of
#: the 60-member denominator: ``population_n`` stays 60, ``speaker_n`` counts
#: only the simulated students.
EXTERNAL_ACTOR = "external_student"

#: ``kind`` for the student's post (WFL/1.0).  Older studio builds looked for
#: ``external_post``; the value below is the frozen protocol value.
EXTERNAL_KIND = "external"


def _next_branch_id(
    parent: Dict[str, Any], label: Optional[str], intervention: Dict[str, Any]
) -> str:
    """A display label for the child.  Never used as a random address."""
    if isinstance(label, str) and label:
        clean = "".join(ch for ch in label if ch.isalnum() or ch in "-_.")
        if clean:
            return clean[:48]
    tag = rng.uniform01(
        parent.get("checksum", ""), "branch-label", canon(intervention)
    )
    return f"{parent['branch_id']}-{int(tag * 16**6):06x}"[:48]


def _audience(state: Dict[str, Any], reach: int) -> List[str]:
    """A fixed, stable audience for an external post.

    Drawn from an address that contains only the world seed and the parent
    round, so it is identical in every sibling branch and independent of the
    number of requests served before it.
    """
    all_ids = sorted(a["id"] for a in state["agents"])
    if reach >= len(all_ids):
        return all_ids
    return rng.sample_without_replacement(
        all_ids, reach, state["seed"], "fork-reach", state["round"]
    )


def fork(
    snapshot: Dict[str, Any],
    intervention: Optional[Dict[str, Any]] = None,
    branch_label: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a child branch; the parent snapshot is never modified."""
    interv = intervention if intervention is not None else {"kind": "none"}
    if not isinstance(interv, dict):
        raise bad_request("intervention must be a JSON object")

    kind = interv.get("kind", "none")
    if kind not in ("none", "post"):
        raise bad_request(
            f"intervention.kind must be 'none' or 'post', got {kind!r}"
        )

    child = copy.deepcopy(snapshot)
    child.pop("checksum", None)
    parent_branch = snapshot["branch_id"]
    parent_checksum = snapshot.get("checksum")
    rnd = int(snapshot["round"])

    # A child never inherits pending scheduled events: an intervention belongs
    # to the branch that scheduled it, and a fork must not leak an event that
    # the parent has not injected yet.
    child["branch_id"] = _next_branch_id(snapshot, branch_label, interv)
    child["scheduled"] = []
    child["lineage"] = {
        "parent_branch": parent_branch,
        "parent_checksum": parent_checksum,
        "fork_round": rnd,
        "interventions": list(snapshot.get("lineage", {}).get("interventions", [])),
        "children": [],
    }

    warnings: List[str] = []
    applied: Optional[Dict[str, Any]] = None

    if kind == "post":
        stance = interv.get("stance")
        if stance not in (SUPPORT, OPPOSE):
            raise bad_request(
                f"intervention.stance must be 'support' or 'oppose', got {stance!r}"
            )
        text = interv.get("text")
        if not isinstance(text, str) or not text.strip():
            raise bad_request("intervention.text must be a non-empty string")
        if len(text) > 4000:
            raise out_of_range("intervention.text must be at most 4000 characters")

        reach = interv.get("reach", 30)
        if isinstance(reach, bool) or not isinstance(reach, int):
            raise bad_request("intervention.reach must be an integer")
        if reach < 0:
            raise out_of_range("intervention.reach must be >= 0")

        audience = _audience(snapshot, reach)
        target_round = rnd + 1
        event_id = f"E{target_round:02d}-{EXTERNAL_ACTOR}"
        scheduled = {
            "id": event_id,
            "actor_id": EXTERNAL_ACTOR,
            "kind": EXTERNAL_KIND,
            "text": text.strip(),
            "stance": stance,
            "target_round": target_round,
            "round": target_round,
            "targets": audience,
            "reach": len(audience),
        }
        child["scheduled"] = [scheduled]
        applied = {
            "kind": "post",
            "actor_id": EXTERNAL_ACTOR,
            "event_kind": EXTERNAL_KIND,
            "event_id": event_id,
            "stance": stance,
            "reach": len(audience),
            "target_ids": audience,
            "injected_round": target_round,
            "note": (
                "the post is an external event: it is visible once, in round "
                f"{target_round}, and never counts towards the 60 students' "
                "speech denominators"
            ),
        }
        if target_round > int(snapshot["rounds"]):
            warnings.append(
                f"the fork happened in the final round {rnd}; there is no round "
                f"{target_round}, so the post can never be injected"
            )
        if len(audience) < reach:
            warnings.append(
                f"reach={reach} exceeds the {snapshot['n']}-person world; "
                f"only {len(audience)} people can see the post"
            )
        warnings.append(
            "the post fixes the audience, not the behaviour: each member still "
            "decides with their own draw whether to respond"
        )
    else:
        child["scheduled"] = []

    child["lineage"]["interventions"] = list(child["lineage"]["interventions"]) + (
        [applied] if applied else []
    )
    child.setdefault("interventions", [])
    if applied:
        child["interventions"] = list(snapshot.get("interventions", [])) + [applied]

    # The parent object is never mutated: it is the caller's immutable snapshot.
    return {"snapshot": seal(child), "intervention": applied, "warnings": warnings}


def first_divergence(
    a: Dict[str, Any], b: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """First (round, agent) whose structured decision differs between branches.

    Comparison uses only structured fields -- probability, draw, exposure set,
    spoken -- and ignores branch labels, wall-clock time and record order.  It
    never includes private stances.  The studio may compute this itself; this
    helper exists so the engine's own tests can pin the pairing contract.
    """
    def key(d: Dict[str, Any]) -> tuple:
        return (
            int(d["round"]),
            str(d["agent_id"]),
            float(d["probability"]),
            float(d["draw"]),
            tuple(sorted(d.get("exposure_ids", []))),
            bool(d["spoken"]),
        )

    da = {key(d): d for d in a.get("decisions", [])}
    db = {key(d): d for d in b.get("decisions", [])}
    only_a = sorted(set(da) - set(db))
    only_b = sorted(set(db) - set(da))
    if not only_a and not only_b:
        return None
    first = min(only_a + only_b, key=lambda k: (k[0], k[1]))
    return {
        "round": first[0],
        "agent_id": first[1],
        "a_spoken": bool(da[first]["spoken"]) if first in da else None,
        "b_spoken": bool(db[first]["spoken"]) if first in db else None,
    }
