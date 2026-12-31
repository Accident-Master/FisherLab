"""Legacy-tool adaptation for custom worlds (``sandbox.v1``).

The original survey/reveal/interview/memory/fork helpers were written for the
campus lesson, whose agents have a two-way private stance and a fixed 36/60
split.  Custom worlds are different: stances can be support / oppose /
neutral, there is no fixed majority, and a world may have no ``proposition``
at all (then no support rate may be computed).

This module keeps the *same* four-stage survey pipeline, decomposition and
read-only guarantees, but derives everything from the custom snapshot:

* ``mean_stance``: support→1, neutral→0.5, oppose→0 over the current private
  stances (which model intents may have moved, within bounds).
* ``public`` evidence = the current round's distinct speakers of
  comment/reply/quote (likes/reposts are not speech).
* ``active`` frame = the same speakers; ``srs``/``census``/``stratified`` over
  all ``n`` residents.
* When the world has no proposition, a survey design that asks for a support
  rate is rejected with ``UNSUPPORTED`` (never guessed).
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import rng
from .custom import (
    CUSTOM_SCENARIO,
    round_metrics,
    world_revision,
)
from .domain import (
    NEUTRAL,
    OPPOSE,
    SUPPORT,
    WflError,
    bad_request,
    clamp,
    num,
    out_of_range,
    unsupported,
)
from .metrics import decompose
from .survey import (
    ACQUIESCENCE_P,
    DESIRABILITY_P,
    METHODS,
    RESPONSES,
    SILENCE_P,
    SPEAKER_RESPONSE_P,
    SILENT_RESPONSE_P,
    STRATA_FIELDS,
    WORDINGS,
    _rate,
)

CUSTOM_REPORT_MODEL_VERSION = "report-1"


def _has_proposition(state: Dict[str, Any]) -> bool:
    return bool((state.get("config") or {}).get("proposition"))


def mean_stance(state: Dict[str, Any], ids: Sequence[str]) -> Optional[float]:
    if not ids:
        return None
    vs = {a["id"]: a["private_stance"] for a in state["agents"]}
    total = 0.0
    for i in ids:
        st = vs.get(i)
        if st == SUPPORT:
            total += 1.0
        elif st == "neutral":
            total += 0.5
    return total / len(ids)


def _speakers(state: Dict[str, Any], rnd: Optional[int] = None) -> List[Dict[str, Any]]:
    r = state["round"] if rnd is None else rnd
    evs = [e for e in state["events"] if e["round"] == r and e["kind"] in ("comment", "reply", "quote")]
    seen: Dict[str, Dict[str, Any]] = {}
    for e in sorted(evs, key=lambda e: e["id"]):
        seen.setdefault(e["actor_id"], e)
    return list(seen.values())


def _norm_design(design: Any, state: Dict[str, Any]) -> Dict[str, Any]:
    if design is None:
        design = {}
    if not isinstance(design, dict):
        raise bad_request("design must be a JSON object")
    method = design.get("method", "srs")
    if method not in METHODS:
        raise bad_request(f"design.method must be one of {list(METHODS)}, got {method!r}")
    if not _has_proposition(state) and method != "public":
        # Pure narrative without a proposition: a support rate has no defined
        # referent.  Observation (public) and interviews stay available.
        raise unsupported(
            "this world has no proposition, so a support-rate survey is not defined; "
            "public observation and interviews remain available (add a proposition in a new experiment)"
        )
    response = design.get("response", "full")
    if response not in RESPONSES:
        raise bad_request(f"design.response must be one of {list(RESPONSES)}, got {response!r}")
    wording = design.get("wording", "neutral")
    if wording not in WORDINGS:
        raise bad_request(f"design.wording must be one of {list(WORDINGS)}, got {wording!r}")
    anonymous = design.get("anonymous", True)
    if not isinstance(anonymous, bool):
        raise bad_request("design.anonymous must be a boolean")
    seed = design.get("seed", state["seed"])
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise bad_request("design.seed must be an integer")
    warnings: List[str] = []
    strata_field = design.get("strata_field", "class_group")
    allocation = design.get("allocation", "proportional")
    if method == "stratified":
        if strata_field not in STRATA_FIELDS:
            raise bad_request(
                f"design.strata_field must be one of {list(STRATA_FIELDS)}, got {strata_field!r}"
            )
        if allocation not in ("proportional", "equal"):
            raise bad_request("design.allocation must be proportional|equal")
    else:
        strata_field = None
        allocation = None
    raw_n = design.get("n", None)
    if method in ("public", "census"):
        if raw_n is not None:
            warnings.append(f"design.n is null for method={method}; the passed value was ignored")
        n: Optional[int] = None
    else:
        if raw_n is None:
            n = 20
        else:
            if isinstance(raw_n, bool) or not isinstance(raw_n, int):
                raise bad_request("design.n must be an integer or null")
            if raw_n < 0:
                raise out_of_range("design.n must be >= 0")
            n = raw_n
    return {"method": method, "n": n, "seed": seed, "response": response, "wording": wording,
            "anonymous": anonymous, "strata_field": strata_field, "allocation": allocation,
            "warnings": warnings}


def run_custom_survey(state: Dict[str, Any], design_raw: Any) -> Dict[str, Any]:
    """The four-stage survey pipeline over a custom snapshot (read-only)."""
    design = _norm_design(design_raw, state)
    method = design["method"]
    seed = design["seed"]
    rnd = int(state["round"])
    all_ids = sorted(a["id"] for a in state["agents"])
    warnings = list(design["warnings"])

    if method == "public":
        spk = _speakers(state, rnd)
        frame_ids = [e["actor_id"] for e in spk]
        invited = list(frame_ids)
        responded = list(frame_ids)
        reports = {e["actor_id"]: e.get("stance") for e in spk} if _has_proposition(state) else {}
        valid = list(frame_ids)
        warnings.append(
            "public observation: invited_n/responded_n/response_rate are null by definition; "
            "counts are distinct speakers of comment/reply/quote this round (likes/reposts excluded)"
        )
    elif method == "census":
        frame_ids = list(all_ids)
        invited = list(all_ids)
        responded = _respond(state, design, invited, warnings)
        reports = _reports(state, design, responded)
        valid = list(responded)
    elif method == "srs":
        frame_ids = list(all_ids)
        k = min(int(design["n"]), len(frame_ids))
        if int(design["n"]) > len(frame_ids):
            warnings.append(f"requested n={design['n']} exceeds the frame ({len(frame_ids)}); only {k} invited")
        invited = rng.sample_without_replacement(frame_ids, k, seed, "sample", "srs", rnd)
        responded = _respond(state, design, invited, warnings)
        reports = _reports(state, design, responded)
        valid = list(responded)
    elif method == "active":
        spk = _speakers(state, rnd)
        frame_ids = [e["actor_id"] for e in spk]
        want = int(design["n"])
        invited = frame_ids[:want]
        if want > len(frame_ids):
            warnings.append(
                f"active frame has only {len(frame_ids)} speakers this round; requested {want}, "
                f"so {want - len(invited)} invitations could not be filled (coverage gap)"
            )
        responded = _respond(state, design, invited, warnings)
        reports = _reports(state, design, responded)
        valid = list(responded)
        warnings.append(
            "the active frame contains speakers only: enlarging the sample can never reach silent "
            "members, so this design cannot fix frame bias"
        )
    elif method == "stratified":
        field = design["strata_field"]
        groups: Dict[str, List[str]] = {}
        for a in sorted(state["agents"], key=lambda a: a["id"]):
            groups.setdefault(str(a.get(field) or "未分组"), []).append(a["id"])
        frame_ids = list(all_ids)
        strata_names = sorted(groups)
        sizes = {s: len(groups[s]) for s in strata_names}
        total = len(frame_ids)
        want = int(design["n"]) if design["n"] is not None else 20
        quotas = _allocate(want, strata_names, sizes, total, design["allocation"])
        invited = []
        for s in strata_names:
            q = quotas[s]
            if q > 0:
                invited.extend(rng.sample_without_replacement(
                    groups[s], q, seed, "sample", "stratified", rnd, field, s))
        invited = sorted(invited)
        responded = _respond(state, design, invited, warnings)
        reports = _reports(state, design, responded)
        valid = list(responded)
        plan = {"strata": strata_names, "sizes": sizes, "groups": groups}
    else:  # pragma: no cover
        raise bad_request(f"unknown method {method!r}")

    has_prop = _has_proposition(state)
    support_n = sum(1 for a in valid if reports.get(a) == SUPPORT) if has_prop else None
    valid_n = len(valid)
    support_rate = _rate(support_n, valid_n) if has_prop else None
    if method == "public":
        invited_out = responded_out = None
        response_rate = None
    else:
        invited_out = len(invited)
        responded_out = len(responded)
        response_rate = _rate(responded_out, invited_out)

    result: Dict[str, Any] = {
        "method": method,
        "frame_n": len(frame_ids),
        "invited_n": invited_out,
        "responded_n": responded_out,
        "valid_n": valid_n,
        "support_n": support_n if has_prop else None,
        "response_rate": num(response_rate),
        "support_rate": num(support_rate),
        "warnings": warnings,
    }
    ctx = {"design": design, "frame_ids": frame_ids, "invited_ids": invited,
           "responded_ids": responded, "valid_ids": valid, "reports": reports, "all_ids": all_ids}

    if method == "stratified":
        rows = []
        for s in strata_names:
            members = set(groups[s])
            v_ids = [i for i in valid if i in members]
            r_n = len(v_ids)
            s_n = sum(1 for i in v_ids if reports.get(i) == SUPPORT)
            rows.append({"stratum": s, "stratum_n": sizes[s],
                         "invited_n": sum(1 for i in invited if i in members),
                         "responded_n": sum(1 for i in responded if i in members),
                         "valid_n": r_n, "support_n": s_n,
                         "support_rate": num(_rate(s_n, r_n))})
        result["strata_breakdown"] = rows
        missing = [r["stratum"] for r in rows if r["valid_n"] == 0]
        if missing:
            result["poststratified_support_rate"] = None
            warnings.append(f"poststratified_support_rate is null: strata with no valid answer: {missing}")
        else:
            result["poststratified_support_rate"] = num(sum(
                (r["stratum_n"] / total) * (r["support_rate"] or 0.0) for r in rows
            ))
    return {"result": result, "context": ctx}


def _allocate(want: int, names: List[str], sizes: Dict[str, int], total: int, allocation: str) -> Dict[str, int]:
    if allocation == "equal":
        base = want // len(names)
        quotas = {s: min(base, sizes[s]) for s in names}
        rem = want - sum(quotas.values())
        i = 0
        while rem > 0 and i < len(names) * max(1, max(sizes.values())):
            s = names[i % len(names)]
            if quotas[s] < sizes[s]:
                quotas[s] += 1
                rem -= 1
            i += 1
        return quotas
    exact = {s: want * sizes[s] / total for s in names}
    quotas = {s: min(sizes[s], int(exact[s])) for s in names}
    rem = want - sum(quotas.values())
    for s in sorted(names, key=lambda s: (-(exact[s] - int(exact[s])), s)):
        if rem <= 0:
            break
        if quotas[s] < sizes[s]:
            quotas[s] += 1
            rem -= 1
    i = 0
    while rem > 0 and i < len(names) * max(1, max(sizes.values())):
        s = names[i % len(names)]
        if quotas[s] < sizes[s]:
            quotas[s] += 1
            rem -= 1
        i += 1
    return quotas


def _respond(state: Dict[str, Any], design: Dict[str, Any], invited: Sequence[str], warnings: List[str]) -> List[str]:
    mode = design["response"]
    seed = design["seed"]
    rnd = int(state["round"])
    if mode == "none":
        warnings.append("response=none: nobody answers, so the support rate is undefined rather than zero")
        return []
    if mode == "full":
        return list(invited)
    speakers = {e["actor_id"] for e in _speakers(state, rnd)}
    out = []
    for aid in invited:
        p = SPEAKER_RESPONSE_P if aid in speakers else SILENT_RESPONSE_P
        if rng.uniform01(seed, "respond", "differential", rnd, aid) < p:
            out.append(aid)
    warnings.append(
        f"response=differential (report-1 teaching assumption): speakers answer with p={SPEAKER_RESPONSE_P}, "
        f"silent members with p={SILENT_RESPONSE_P}"
    )
    return out


def _reports(state: Dict[str, Any], design: Dict[str, Any], responded: Sequence[str]) -> Dict[str, str]:
    seed = design["seed"]
    rnd = int(state["round"])
    wording = design["wording"]
    anonymous = design["anonymous"]
    stances = {a["id"]: a["private_stance"] for a in state["agents"]}
    out: Dict[str, str] = {}
    for aid in responded:
        st = stances.get(aid, NEUTRAL)
        rep = st
        if st in (SUPPORT, OPPOSE):
            if wording == "leading" and st == OPPOSE:
                if rng.uniform01(seed, "report", "acquiesce", rnd, aid) < ACQUIESCENCE_P:
                    rep = SUPPORT
            if not anonymous:
                if st == OPPOSE and rng.uniform01(seed, "report", "desirability", rnd, aid) < DESIRABILITY_P:
                    rep = SUPPORT
                elif st == SUPPORT and rng.uniform01(seed, "report", "silence", rnd, aid) < SILENCE_P:
                    rep = OPPOSE
        out[aid] = rep
    return out


def audit_custom(state: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Four-term decomposition for a custom world; ``support_rate`` counts only
    reported support among valid answers (neutral reports count in the denominator)."""
    design = ctx["design"]
    population_mean = mean_stance(state, ctx["all_ids"])
    frame_mean = mean_stance(state, ctx["frame_ids"])
    invited_mean = mean_stance(state, ctx["invited_ids"])
    responded_mean = mean_stance(state, ctx["responded_ids"])
    valid_ids = ctx["valid_ids"]
    reports = ctx["reports"]
    report_mean = (
        sum(
            1.0 if reports.get(a) == SUPPORT else (0.5 if reports.get(a) == "neutral" else 0.0)
            for a in valid_ids
        ) / len(valid_ids)
        if valid_ids else None
    )
    out = decompose(
        {"frame_ids": ctx["frame_ids"], "invited_ids": ctx["invited_ids"],
         "responded_ids": ctx["responded_ids"], "valid_ids": valid_ids,
         "frame_mean": frame_mean, "invited_mean": invited_mean,
         "responded_mean": responded_mean, "report_mean": report_mean},
        population_mean,
    )
    out = {"method": design["method"], **out}
    if design["method"] == "public":
        out["reason"] = (
            "public observation: frame, invited and respondent sets are the same speakers, "
            "so sampling/nonresponse/reporting are structurally zero; only coverage is empirical"
        )
    elif design["method"] == "census" and out["total_pp"] == 0.0:
        out["reason"] = (
            "census with full response and a truthful neutral questionnaire: all four components "
            "are zero by construction"
        )
    return out


def _stance_transition_matrix(state: Dict[str, Any]) -> Dict[str, Any]:
    """R0 -> current round 3x3 private stance transition matrix (authorized reveal only)."""
    labels = [SUPPORT, "neutral", OPPOSE]
    idx_of = {lbl: i for i, lbl in enumerate(labels)}
    mat = [[0, 0, 0] for _ in range(3)]
    changed_n = 0
    for a in state["agents"]:
        s0 = a.get("initial_stance") or a.get("private_stance") or "neutral"
        s1 = a.get("private_stance") or "neutral"
        i0 = idx_of.get(s0, 1)
        i1 = idx_of.get(s1, 1)
        mat[i0][i1] += 1
        if i0 != i1:
            changed_n += 1
    by_label = {
        labels[r]: {labels[c]: mat[r][c] for c in range(3)}
        for r in range(3)
    }
    return {
        "labels": labels,
        "matrix": mat,
        "by_label": by_label,
        "changed_n": changed_n,
        "total_n": len(state["agents"]),
    }


def _gap_by_community(state: Dict[str, Any], has_prop: bool) -> List[Dict[str, Any]]:
    """Per-community public vs private support rate gap (authorized reveal only)."""
    rnd = int(state["round"])
    comms: Dict[str, List[Dict[str, Any]]] = {}
    for a in state["agents"]:
        cid = str(a.get("community_id") or "C1")
        comms.setdefault(cid, []).append(a)
    speech_by_actor: Dict[str, Dict[str, Any]] = {}
    for e in sorted(state["events"], key=lambda x: x["id"]):
        if int(e["round"]) == rnd and e["kind"] in ("comment", "reply", "quote"):
            speech_by_actor.setdefault(e["actor_id"], e)
    rows: List[Dict[str, Any]] = []
    for cid in sorted(comms):
        members = comms[cid]
        cn = len(members)
        sp = [speech_by_actor[a["id"]] for a in members if a["id"] in speech_by_actor]
        sp_n = len(sp)
        if not has_prop:
            rows.append({
                "community_id": cid,
                "n": cn,
                "speaker_n": sp_n,
                "private_support_n": None,
                "private_support_rate": None,
                "public_support_n": None,
                "public_support_rate": None,
                "gap_pp": None,
            })
            continue
        priv_sup = sum(1 for a in members if a.get("private_stance") == SUPPORT)
        pub_sup = sum(1 for e in sp if e.get("stance") == SUPPORT)
        priv_rate = (priv_sup / cn) if cn else None
        pub_rate = (pub_sup / sp_n) if sp_n else None
        gap = round((pub_rate - priv_rate) * 100.0, 3) if (pub_rate is not None and priv_rate is not None) else None
        rows.append({
            "community_id": cid,
            "n": cn,
            "speaker_n": sp_n,
            "private_support_n": priv_sup,
            "private_support_rate": num(priv_rate),
            "public_support_n": pub_sup,
            "public_support_rate": num(pub_rate),
            "gap_pp": gap,
        })
    return rows


def reveal_custom(state: Dict[str, Any], designs: Any) -> Dict[str, Any]:
    if not isinstance(designs, list):
        raise bad_request("payload.designs must be an array")
    n = int(state["n"])
    priv_counts = {
        SUPPORT: sum(1 for a in state["agents"] if a["private_stance"] == SUPPORT),
        "neutral": sum(1 for a in state["agents"] if a["private_stance"] == "neutral"),
        OPPOSE: sum(1 for a in state["agents"] if a["private_stance"] == OPPOSE),
    }
    if not _has_proposition(state):
        # no proposition: there is no "support" truth to reveal
        return {
            "truth": {"n": n, "support_n": None, "support_rate": None},
            "audits": [
                {"method": (d or {}).get("method") if isinstance(d, dict) else None,
                 "coverage_pp": None, "sampling_pp": None, "nonresponse_pp": None,
                 "reporting_pp": None, "total_pp": None,
                 "reason": "no proposition in this world: support-rate decomposition is undefined"}
                for d in designs
            ],
            "private_nodes": [{"id": a["id"], "private_stance": a["private_stance"]} for a in state["agents"]],
            "decisions": [
                {"agent_id": d["agent_id"], "round": d["round"], "probability": num(d.get("probability")),
                 "draw": num(d.get("draw")), "exposure_ids": list(d.get("exposure_ids") or []),
                 "spoken": d.get("action") in ("comment", "reply", "quote")}
                for d in state.get("decisions", [])
            ],
            "private_stance_counts": {"support": None, "neutral": None, "oppose": None},
            "stance_transition_matrix": _stance_transition_matrix(state),
            "public_vs_private_gap_by_community": _gap_by_community(state, has_prop=False),
            "round": int(state["round"]),
            "warnings": ["no proposition: support truth and audits are null (undefined), not zero"],
        }
    support_n = priv_counts[SUPPORT]
    truth = {"n": n, "support_n": support_n, "support_rate": (support_n / n) if n else None}
    audits: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for i, d in enumerate(designs):
        try:
            out = run_custom_survey(state, d)
            audits.append(audit_custom(state, out["context"]))
        except WflError as exc:
            audits.append({"method": (d or {}).get("method") if isinstance(d, dict) else None,
                           "coverage_pp": None, "sampling_pp": None, "nonresponse_pp": None,
                           "reporting_pp": None, "total_pp": None,
                           "reason": f"design {i} could not be run: {exc.message}"})
            warnings.append(f"design[{i}]: {exc.code}: {exc.message}")
    return {
        "truth": truth,
        "audits": audits,
        "private_nodes": [{"id": a["id"], "private_stance": a["private_stance"]} for a in state["agents"]],
        "decisions": [
            {"agent_id": d["agent_id"], "round": d["round"], "probability": num(d.get("probability")),
             "draw": num(d.get("draw")), "exposure_ids": list(d.get("exposure_ids") or []),
             "spoken": d.get("action") in ("comment", "reply", "quote")}
            for d in state.get("decisions", [])
        ],
        "private_stance_counts": priv_counts,
        "stance_transition_matrix": _stance_transition_matrix(state),
        "public_vs_private_gap_by_community": _gap_by_community(state, has_prop=True),
        "round": int(state["round"]),
        "warnings": warnings,
    }


def _short(text: Any, limit: int = 80) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _visible_for_agent(state: Dict[str, Any], agent: Dict[str, Any], rnd: int) -> List[Dict[str, Any]]:
    """What the agent could have seen up to and including ``rnd`` (read-only)."""
    trimmed = copy.deepcopy(state)
    trimmed["events"] = [e for e in state["events"] if e["round"] <= rnd]
    from .custom import state_with_due, visible_events as _vis

    if any(s.get("effective_round", 0) <= rnd for s in state.get("scheduled", [])):
        trimmed = state_with_due(trimmed, rnd)
    return _vis(trimmed, agent, rnd + 1)


def interview_custom(state: Dict[str, Any], agent_id: Any, question: Any, history: Any = None) -> Dict[str, Any]:
    if not isinstance(agent_id, str) or not agent_id:
        raise bad_request("payload.agent_id must be a non-empty string")
    agent = next((a for a in state["agents"] if a["id"] == agent_id), None)
    if agent is None:
        raise out_of_range(f"unknown agent_id {agent_id!r}")
    if not isinstance(question, str) or not question.strip():
        raise bad_request("payload.question must be a non-empty string")
    if history is not None and not isinstance(history, list):
        raise bad_request("history must be an array")
    rnd = int(state["round"])
    evs = _visible_for_agent(state, agent, rnd)
    sp = [e for e in evs if e["kind"] in ("comment", "reply", "quote")]
    ext = [e for e in evs if e["kind"] in ("root", "user_post")]
    q = question.strip()
    facts = [
        f"第 {e['round']} 轮，{('你' if e['actor_id'] in (agent_id,) else '一位居民')}说：{_short(e['text'], 60)}（{e['id']}）"
        for e in evs[-8:] if e.get("text")
    ]

    if not evs or (not sp and not ext):
        answer = "我还不知道这件事：到目前为止我没有看到任何相关的发言或帖子。"
        ids: List[str] = []
    elif any(w in q for w in ("看到", "听说", "注意", "了解", "知道")):
        ids = [e["id"] for e in sp + ext]
        answer = f"截至第 {rnd} 轮，我看到了 {len(sp)} 条居民的发言和 {len(ext)} 条相关帖子。我可以把这些事件的编号给你。"
    elif any(w in q for w in ("为什么", "没有说", "没说", "沉默", "不发言", "没发言")):
        mine = [e for e in sp if e["actor_id"] == agent_id]
        if mine:
            ids = [e["id"] for e in mine]
            answer = f"我在第 {mine[-1]['round']} 轮其实说过话，你可以核对我那条发言。"
        elif not sp:
            ids = [e["id"] for e in ext]
            answer = "我没有发言，因为我看到的讨论还很少，我也还没想清楚该说什么。"
        else:
            same = sum(1 for e in sp if e.get("stance") == agent["private_stance"])
            ids = [e["id"] for e in sp]
            answer = (
                f"我没有发言。我看到 {len(sp)} 条发言，其中 {same} 条和我的想法比较接近；"
                "我说不好自己的想法在这个场合是不是合适，所以选择了先不说。这只是我的自述，不代表我最终的立场。"
            )
    elif any(w in q for w in ("改变", "什么条件下", "会不会")):
        ids = [e["id"] for e in (ext + sp)]
        answer = (
            "如果看到更多和我处境相似的人公开说出他们的想法，或者有人把具体的执行细节讲清楚，"
            "我可能会更愿意说。不过这只是我现在这么想，不一定会发生。"
        )
    elif any(w in q for w in ("支持", "反对", "态度", "立场", "赞成")):
        if not sp:
            ids = [e["id"] for e in ext]
            answer = "我对这件事还没有形成可以清楚说出来的看法；我还在听别人怎么说。"
        else:
            ids = [e["id"] for e in sp]
            answer = (
                "我只能说我自己现在愿意讲的部分：我还在权衡。"
                "公开场合的发言和问卷里的回答都可能和私下不完全一样，这一点我不想假装。"
            )
    else:
        ids = [e["id"] for e in evs[-5:]]
        answer = (
            f"这个问题我可能答不好。我只能依据我在第 {rnd} 轮之前实际看到的内容说话；"
            f"我现在看到 {len(evs)} 条相关事件。你可以在追问里问我具体看到了什么。"
        )
    return {
        "answer": answer,
        "evidence_ids": ids,
        "source": "rule",
        "visible_facts": facts,
        "agent_id": agent_id,
        "round": rnd,
        "model_version": "interview-1",
        "warnings": [],
    }


def memory_custom(state: Dict[str, Any], agent_id: Any, mode: Any, query: Any, k: Any = 3,
                  trigger: Any = None) -> Dict[str, Any]:
    """Read-only memory projection over the custom world's visible history."""
    if not isinstance(agent_id, str) or not agent_id:
        raise bad_request("payload.agent_id must be a non-empty string")
    agent = next((a for a in state["agents"] if a["id"] == agent_id), None)
    if agent is None:
        raise out_of_range(f"unknown agent_id {agent_id!r}")
    if mode not in ("baseline", "weighted", "reflect", "report"):
        raise bad_request("payload.mode must be baseline|weighted|reflect|report")
    rnd = int(state["round"])
    evs = _visible_for_agent(state, agent, rnd)

    def scored(query_s: str) -> List[Dict[str, Any]]:
        out = []
        qterms = set(_bigrams(query_s))
        for e in evs:
            if not e.get("text"):
                continue
            age = max(0, rnd - e["round"])
            rec = 0.5 ** (age / 2.0)
            imp = 1.0 if e["kind"] in ("root", "user_post") else 1.0 / 3.0
            dt = set(_bigrams(e["text"]))
            rel = (len(qterms & dt) / (len(qterms) ** 0.5 * len(dt) ** 0.5)) if (qterms and dt) else 0.0
            out.append({"id": e["id"], "round": e["round"], "kind": e["kind"], "text": e["text"],
                        "recency": round(rec, 6), "importance": round(imp, 6),
                        "relevance": round(rel, 6), "score": round(rec + imp + rel, 6)})
        out.sort(key=lambda x: (-x["score"], x["id"]))
        return out

    q = query if isinstance(query, str) and query else ((state.get("config") or {}).get("topic") or "")
    if mode == "baseline":
        return {"mode": "recent_plus_related", "model_version": "memory-1",
                "recent": evs[-8:], "related": scored(q)[: max(0, k)],
                "stream_n": len(evs), "weights": None, "warnings": []}
    if mode == "weighted":
        return {"mode": "weighted", "model_version": "memory-1", "query": q,
                "hits": scored(q)[: max(0, k)], "stream_n": len(evs),
                "weights": {"recency": 1.0, "importance": 1.0, "relevance": 1.0},
                "warnings": []}
    if mode == "reflect":
        if trigger is None:
            return {"generated": False,
                    "reason": "no explicit trigger: reflections are never generated implicitly",
                    "trigger": None, "model_version": "memory-1", "warnings": []}
        if not evs:
            return {"generated": False, "reason": "nothing has been seen yet", "trigger": trigger,
                    "model_version": "memory-1", "warnings": []}
        recent = evs[-8:]
        return {"generated": True, "trigger": trigger,
                "text": f"（{trigger} 触发的反思，不是新的事实）我最近看到了 {len(evs)} 条与这件事有关的内容。",
                "source_event_ids": [e["id"] for e in recent], "model_version": "memory-1",
                "kind": "reflection", "round": rnd,
                "note": "a reflection is a new derived memory entry; it never overwrites the originals",
                "warnings": []}
    return {"agent_id": agent_id, "round": rnd,
            "baseline": {"mode": "recent_plus_related", "recent": evs[-8:],
                         "related": scored(q)[: max(0, k)], "stream_n": len(evs)},
            "weighted": {"mode": "weighted", "query": q, "hits": scored(q)[: max(0, k)]},
            "reflection_without_trigger": {"generated": False},
            "model_version": "memory-1", "warnings": []}


def _bigrams(text: str) -> List[str]:
    t = "".join(ch for ch in str(text or "") if not ch.isspace())
    if len(t) < 2:
        return [t] if t else []
    return [t[i:i + 2] for i in range(len(t) - 1)]
