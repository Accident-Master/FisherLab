"""The survey pipeline: four independent, separately testable stages.

    sample_invited  -> draw the invitation list from a declared sampling frame
    simulate_response -> decide who actually answers
    generate_reports -> produce the *reported* answer of each respondent
    audit_decomposition -> split the resulting error into named components

Splitting the stages is the whole point of the lesson: a student must be able
to change one mechanism (say the response rule) while holding the sampled
people fixed, and see that the drawing of the sample did not move.

Stages are pure: they read a snapshot, never write to it, and never consume a
mutable RNG.  All randomness is addressed by ``(design seed, stage, ...)`` and
is therefore fully outside the social-evolution random stream
(``docs/MODEL.md``, "Survey random stream").
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import rng
from .domain import (
    NEUTRAL,
    OPPOSE,
    REPORT_MODEL_VERSION,
    SUPPORT,
    bad_request,
    num,
    out_of_range,
    round_events,
)

METHODS = ("public", "srs", "active", "census", "stratified")
RESPONSES = ("full", "differential", "none")
WORDINGS = ("neutral", "leading")
ALLOCATIONS = ("proportional", "equal")

#: Non-sensitive, known covariates a stratified design may use.  Private
#: stance / anything hidden is explicitly *not* here and is rejected.
STRATA_FIELDS = ("class_group",)
FORBIDDEN_STRATA_FIELDS = (
    "private_stance", "stance", "private_nodes", "truth", "opinion",
    "private_support", "support", "watch", "threshold",
)

#: Teaching assumptions of ``report-1`` (see docs/MODEL.md).  They are switched
#: on only when the design asks for them; the neutral + anonymous baseline is
#: always a truthful answer.
ACQUIESCENCE_P = 0.20  # leading wording: an opponent reports support
DESIRABILITY_P = 0.10  # non-anonymous: an opponent self-censors to support
SILENCE_P = 0.05  # non-anonymous: a supporter hides behind "oppose"

#: Differential response: speakers answer far more readily than silent members.
SPEAKER_RESPONSE_P = 0.9
SILENT_RESPONSE_P = 0.5


# --------------------------------------------------------------------------
# design validation
# --------------------------------------------------------------------------


def normalise_design(design: Any, state: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a survey design; returns a canonical dict plus warnings."""
    if design is None:
        design = {}
    if not isinstance(design, dict):
        raise bad_request("design must be a JSON object")

    method = design.get("method", "srs")
    if method not in METHODS:
        raise bad_request(
            f"design.method must be one of {list(METHODS)}, got {method!r}"
        )
    response = design.get("response", "full")
    if response not in RESPONSES:
        raise bad_request(
            f"design.response must be one of {list(RESPONSES)}, got {response!r}"
        )
    wording = design.get("wording", "neutral")
    if wording not in WORDINGS:
        raise bad_request(
            f"design.wording must be one of {list(WORDINGS)}, got {wording!r}"
        )
    anonymous = design.get("anonymous", True)
    if not isinstance(anonymous, bool):
        raise bad_request("design.anonymous must be a boolean")

    seed = design.get("seed", state["seed"])
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise bad_request("design.seed must be an integer")

    warnings: List[str] = []
    # -- stratified design options (optional, ignored for other methods) -----
    strata_field = design.get("strata_field", "class_group")
    allocation = design.get("allocation", "proportional")
    if method == "stratified":
        if not isinstance(strata_field, str) or not strata_field:
            raise bad_request("design.strata_field must be a non-empty string")
        if strata_field in FORBIDDEN_STRATA_FIELDS or strata_field.startswith("private_"):
            raise bad_request(
                f"design.strata_field={strata_field!r} is private/hidden and may "
                f"never be used for stratification; allowed: {list(STRATA_FIELDS)}"
            )
        if strata_field not in STRATA_FIELDS:
            raise bad_request(
                f"design.strata_field must be one of {list(STRATA_FIELDS)}, got {strata_field!r}"
            )
        if allocation not in ALLOCATIONS:
            raise bad_request(
                f"design.allocation must be one of {list(ALLOCATIONS)}, got {allocation!r}"
            )
    else:
        if "strata_field" in design or "allocation" in design:
            warnings.append(
                "strata_field/allocation are only used by method='stratified' and "
                "were ignored"
            )
        strata_field = None
        allocation = None
    raw_n = design.get("n", None)
    if method in ("public", "census"):
        if raw_n is not None:
            warnings.append(
                f"design.n is null for method={method}; the passed value {raw_n!r} "
                "was ignored"
            )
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

    return {
        "method": method,
        "n": n,
        "seed": seed,
        "response": response,
        "wording": wording,
        "anonymous": anonymous,
        "strata_field": strata_field,
        "allocation": allocation,
        "warnings": warnings,
        "report_model_version": REPORT_MODEL_VERSION,
    }


# --------------------------------------------------------------------------
# stage 1: sampling frame and invitation list
# --------------------------------------------------------------------------


def _speakers(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Distinct speakers of the current round, in reproducible event order.

    Convenience ordering is by event id ``E<round>-<agent>``, i.e. the visible
    speaking time and event number.  It is deliberately *not* ordered by
    private stance, which would smuggle the answer into the sample.
    """
    evs = [e for e in round_events(state, state["round"]) if e["kind"] == "speech"]
    seen: Dict[str, Dict[str, Any]] = {}
    for e in sorted(evs, key=lambda e: e["id"]):
        seen.setdefault(e["actor_id"], e)
    return list(seen.values())


def sample_invited(
    state: Dict[str, Any], design: Dict[str, Any]
) -> Dict[str, Any]:
    """Stage 1.  Build the sampling frame and draw the invitation list."""
    method = design["method"]
    seed = design["seed"]
    rnd = state["round"]
    warnings = list(design.get("warnings") or [])
    all_ids = sorted(a["id"] for a in state["agents"])
    strata_plan: Optional[Dict[str, Any]] = None

    if method == "census":
        frame_ids = list(all_ids)
        invited_ids = list(all_ids)
    elif method == "srs":
        frame_ids = list(all_ids)
        k = min(int(design["n"]), len(frame_ids))
        if int(design["n"]) > len(frame_ids):
            warnings.append(
                f"requested n={design['n']} exceeds the frame ({len(frame_ids)}); "
                f"only {k} were invited"
            )
        # The invitation address deliberately contains no response/wording key,
        # so switching the response mechanism cannot move the sample.
        invited_ids = rng.sample_without_replacement(
            frame_ids, k, seed, "sample", "srs", rnd
        )
    elif method == "active":
        spk = _speakers(state)
        frame_ids = [e["actor_id"] for e in spk]
        want = int(design["n"])
        invited_ids = frame_ids[:want]
        if want > len(frame_ids):
            warnings.append(
                f"active frame has only {len(frame_ids)} speakers this round; "
                f"requested {want}, so {len(frame_ids) - len(invited_ids)} "
                "invitations could not be filled (coverage gap)"
            )
    elif method == "public":
        spk = _speakers(state)
        frame_ids = [e["actor_id"] for e in spk]
        invited_ids = list(frame_ids)
    elif method == "stratified":
        # Frame = everyone; strata = a *known, non-sensitive* covariate only.
        field = design.get("strata_field") or "class_group"
        if field not in STRATA_FIELDS:
            raise bad_request(
                f"strata_field={field!r} is not an allowed known covariate: {list(STRATA_FIELDS)}"
            )
        groups: Dict[str, List[str]] = {}
        for a in sorted(state["agents"], key=lambda a: a["id"]):
            groups.setdefault(str(a.get(field) or "未分组"), []).append(a["id"])
        frame_ids = list(all_ids)
        strata_names = sorted(groups)
        sizes = {s: len(groups[s]) for s in strata_names}
        total = len(frame_ids)
        want = int(design["n"]) if design["n"] is not None else 20
        allocation = design.get("allocation") or "proportional"
        # -- allocation of the invitation quota across strata -----------------
        if allocation == "equal":
            base = want // len(strata_names)
            quotas = {s: min(base, sizes[s]) for s in strata_names}
            # distribute the remainder in stratum-name order
            rem = want - sum(quotas.values())
            i = 0
            while rem > 0 and i < len(strata_names) * max(1, max(sizes.values())):
                s = strata_names[i % len(strata_names)]
                if quotas[s] < sizes[s]:
                    quotas[s] += 1
                    rem -= 1
                i += 1
        else:  # proportional (largest remainder)
            exact = {s: want * sizes[s] / total for s in strata_names}
            quotas = {s: min(sizes[s], int(exact[s])) for s in strata_names}
            rem = want - sum(quotas.values())
            order = sorted(strata_names, key=lambda s: (-(exact[s] - int(exact[s])), s))
            for s in order:
                if rem <= 0:
                    break
                if quotas[s] < sizes[s]:
                    quotas[s] += 1
                    rem -= 1
            i = 0
            while rem > 0 and i < len(strata_names) * max(1, max(sizes.values())):
                s = strata_names[i % len(strata_names)]
                if quotas[s] < sizes[s]:
                    quotas[s] += 1
                    rem -= 1
                i += 1
        if want > total:
            warnings.append(
                f"requested n={want} exceeds the frame ({total}); the strata quotas "
                f"sum to {sum(quotas.values())}"
            )
        # Each stratum is drawn independently with a stable address that does
        # not depend on private stance or on the response/wording rules.
        invited_ids: List[str] = []
        for s in strata_names:
            q = quotas[s]
            if q <= 0:
                continue
            invited_ids.extend(
                rng.sample_without_replacement(
                    groups[s], q, seed, "sample", "stratified", rnd, field, s
                )
            )
        invited_ids = sorted(invited_ids)
        # per-stratum quota plan, carried to the result stage for the breakdown
        strata_plan = {
            "field": field,
            "allocation": allocation,
            "strata": {s: {"stratum_n": sizes[s], "quota": quotas[s]} for s in strata_names},
            "members": {s: list(groups[s]) for s in strata_names},
        }
    else:  # pragma: no cover - normalise_design already rejects this
        raise bad_request(f"unknown method {method!r}")

    if method in ("public", "active"):
        n_posts = len(
            [e for e in round_events(state, state["round"]) if e["kind"] == "speech"]
        )
        warnings.append(
            f"public frame counts {len(frame_ids)} distinct speakers this round; "
            f"by post there are {n_posts} posts (posts and speakers differ when "
            "one person speaks twice)"
        )
        if method == "active":
            warnings.append(
                "the active frame contains speakers only: enlarging the sample "
                "can never reach members who did not speak, so this design "
                "cannot fix frame bias"
            )

    return {
        "frame_ids": frame_ids,
        "invited_ids": invited_ids,
        "warnings": warnings,
        "strata_plan": strata_plan,
    }


# --------------------------------------------------------------------------
# stage 2: who answers
# --------------------------------------------------------------------------


def simulate_response(
    state: Dict[str, Any], design: Dict[str, Any], invited_ids: Sequence[str]
) -> Dict[str, Any]:
    """Stage 2.  Decide who answers; depends on the response rule only."""
    mode = design["response"]
    seed = design["seed"]
    rnd = state["round"]
    warnings: List[str] = []

    if mode == "none":
        warnings.append(
            "response=none: nobody answers, so the support rate is undefined "
            "rather than zero"
        )
        return {"responded_ids": [], "warnings": warnings}

    if mode == "full":
        return {"responded_ids": list(invited_ids), "warnings": warnings}

    speakers = {e["actor_id"] for e in _speakers(state)}
    responded: List[str] = []
    for aid in invited_ids:
        p = SPEAKER_RESPONSE_P if aid in speakers else SILENT_RESPONSE_P
        if rng.uniform01(seed, "respond", "differential", rnd, aid) < p:
            responded.append(aid)
    warnings.append(
        f"response=differential (report-1 teaching assumption): speakers answer "
        f"with p={SPEAKER_RESPONSE_P}, silent members with p={SILENT_RESPONSE_P}"
    )
    return {"responded_ids": responded, "warnings": warnings}


# --------------------------------------------------------------------------
# stage 3: what they report
# --------------------------------------------------------------------------


def generate_reports(
    state: Dict[str, Any],
    design: Dict[str, Any],
    responded_ids: Sequence[str],
) -> Dict[str, Any]:
    """Stage 3.  Turn each respondent's private stance into a reported answer."""
    seed = design["seed"]
    rnd = state["round"]
    wording = design["wording"]
    anonymous = design["anonymous"]
    stances = {a["id"]: a["private_stance"] for a in state["agents"]}
    warnings: List[str] = []

    reports: Dict[str, str] = {}
    for aid in responded_ids:
        st = stances.get(aid, NEUTRAL)
        reported = st
        if wording == "leading" and st == OPPOSE:
            if rng.uniform01(seed, "report", "acquiesce", rnd, aid) < ACQUIESCENCE_P:
                reported = SUPPORT
        if not anonymous:
            if st == OPPOSE:
                if rng.uniform01(seed, "report", "desirability", rnd, aid) < DESIRABILITY_P:
                    reported = SUPPORT
            elif st == SUPPORT:
                if rng.uniform01(seed, "report", "silence", rnd, aid) < SILENCE_P:
                    reported = OPPOSE
        reports[aid] = reported

    if wording == "leading":
        warnings.append(
            f"wording=leading (report-1): opponents report support with "
            f"p={ACQUIESCENCE_P}; the invitation list is unchanged"
        )
    if not anonymous:
        warnings.append(
            f"anonymous=false (report-1): opponents shift to support with "
            f"p={DESIRABILITY_P}, supporters shift to oppose with p={SILENCE_P}"
        )
    if wording == "neutral" and anonymous:
        warnings.append(
            "wording=neutral and anonymous=true: respondents answer truthfully "
            "(the lesson baseline)"
        )

    # No item nonresponse is modelled in report-1, so every respondent yields a
    # valid answer.  If a future rule adds missingness this is the single place
    # to express it, and the audit will add the valid-answer selection term.
    valid_ids = list(reports.keys())

    return {
        "reports": reports,
        "valid_ids": valid_ids,
        "warnings": warnings,
    }


# --------------------------------------------------------------------------
# stage 4: the result table and the error decomposition
# --------------------------------------------------------------------------


def _rate(numer: int, denom: int) -> Optional[float]:
    if denom <= 0:
        return None
    return numer / denom


def build_result(
    design: Dict[str, Any],
    sample: Dict[str, Any],
    response: Dict[str, Any],
    reports: Dict[str, Any],
    warnings: Sequence[str],
    strata_breakdown: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Assemble the fixed ``result`` object of the protocol."""
    method = design["method"]
    frame_n = len(sample["frame_ids"])
    invited_n = len(sample["invited_ids"])
    responded_n = len(response["responded_ids"])
    valid_ids = list(reports["valid_ids"])
    valid_n = len(valid_ids)

    support_n = sum(1 for a in valid_ids if reports["reports"].get(a) == SUPPORT)
    support_rate = _rate(support_n, valid_n)

    if method == "public":
        invited_out: Optional[int] = None
        responded_out: Optional[int] = None
        response_rate: Optional[float] = None
    else:
        invited_out = invited_n
        responded_out = responded_n
        response_rate = _rate(responded_n, invited_n)

    out = {
        "method": method,
        "frame_n": frame_n,
        "invited_n": invited_out,
        "responded_n": responded_out,
        "valid_n": valid_n,
        "support_n": support_n,
        "response_rate": num(response_rate),
        "support_rate": num(support_rate),
        "warnings": list(warnings),
    }
    if strata_breakdown is not None:
        # Optional additive field for method="stratified".
        out["strata_breakdown"] = strata_breakdown
    return out


def stratified_breakdown(
    design: Dict[str, Any],
    sample: Dict[str, Any],
    response: Dict[str, Any],
    reports: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Optional[float], List[str]]:
    """Per-stratum counts and a **separate** weighted estimate (never imputed).

    Returns ``(rows, weighted_rate, warnings)``.  If any stratum has no valid
    answer its own ``support_rate`` is ``None`` and so is the weighted overall
    rate -- a stratum with zero responses is never silently filled in.
    """
    plan = sample.get("strata_plan")
    if not plan:
        return [], None, []
    reports_map = reports["reports"]
    responded_set = set(response["responded_ids"])
    valid_set = set(reports["valid_ids"])
    rows: List[Dict[str, Any]] = []
    warnings: List[str] = []
    missing_strata: List[str] = []
    total_stratum = sum(v["stratum_n"] for v in plan["strata"].values())
    weighted_num = 0.0
    weighted_ok = True
    for s in sorted(plan["strata"]):
        members = set(plan["members"][s])
        stratum_n = len(members)
        invited_n = len([i for i in sample["invited_ids"] if i in members])
        responded_n = len([i for i in responded_set if i in members])
        valid_ids = [i for i in reports["valid_ids"] if i in members]
        valid_n = len(valid_ids)
        support_n = sum(1 for i in valid_ids if reports_map.get(i) == SUPPORT)
        rate = _rate(support_n, valid_n)
        rows.append(
            {
                "stratum": s,
                "stratum_n": stratum_n,
                "invited_n": invited_n,
                "responded_n": responded_n,
                "valid_n": valid_n,
                "support_n": support_n,
                "support_rate": num(rate),
            }
        )
        if valid_n == 0:
            missing_strata.append(s)
            weighted_ok = False
        elif total_stratum > 0:
            weighted_num += (stratum_n / total_stratum) * (rate or 0.0)
    if not weighted_ok:
        weights_note = (
            "weighted support_rate is null because these strata have no valid "
            f"answer: {missing_strata}; no value was imputed for them"
        )
        warnings.append(weights_note)
        return rows, None, warnings
    return rows, weighted_num, warnings


def run_survey(state: Dict[str, Any], design_raw: Any) -> Dict[str, Any]:
    """Run all stages and return the protocol payload for ``survey``."""
    design = normalise_design(design_raw, state)
    all_ids = sorted(a["id"] for a in state["agents"])

    if design["method"] == "public":
        # Public observation is not a survey: the "sample" is every distinct
        # speaker and nobody has to be persuaded to answer.
        spk = _speakers(state)
        frame_ids = [e["actor_id"] for e in spk]
        sample = {"frame_ids": frame_ids, "invited_ids": list(frame_ids),
                  "warnings": list(design["warnings"])}
        response = {"responded_ids": list(frame_ids), "warnings": []}
        reported = {e["actor_id"]: e.get("stance", NEUTRAL) for e in spk}
        reports = {"reports": reported, "valid_ids": list(frame_ids), "warnings": []}
        warnings = list(sample["warnings"])
        warnings.append(
            "public observation: invited_n/responded_n/response_rate are null by "
            "definition, and no sampling interval applies"
        )
        if not reported:
            warnings.append("nobody spoke this round, so there is nothing to observe")
    else:
        sample = sample_invited(state, design)
        response = simulate_response(state, design, sample["invited_ids"])
        reports = generate_reports(state, design, response["responded_ids"])
        warnings = list(design["warnings"]) + list(sample["warnings"]) + list(
            response["warnings"]
        ) + list(reports["warnings"])

    strata_rows: Optional[List[Dict[str, Any]]] = None
    weighted_rate: Optional[float] = None
    if design["method"] == "stratified":
        strata_rows, weighted_rate, strata_warnings = stratified_breakdown(
            design, sample, response, reports
        )
        warnings.extend(strata_warnings)
        if strata_rows and weighted_rate is not None:
            warnings.append(
                "poststratified_support_rate weights each stratum by its known "
                "size (proportional allocation reproduces the pooled rate when "
                "response is complete); support_rate itself remains the raw "
                "pooled rate, and each stratum's own rate is in strata_breakdown"
            )

    result = build_result(
        design, sample, response, reports, warnings, strata_breakdown=strata_rows
    )
    if design["method"] == "stratified":
        # support_rate stays the *raw* pooled rate (same meaning as every other
        # method); the post-stratified estimate is an explicit extra field.
        result["poststratified_support_rate"] = num(weighted_rate)

    context = {
        "design": design,
        "frame_ids": sample["frame_ids"],
        "invited_ids": sample["invited_ids"],
        "responded_ids": response["responded_ids"],
        "valid_ids": reports["valid_ids"],
        "reports": reports["reports"],
        "all_ids": all_ids,
    }
    return {"result": result, "context": context}


def audit_decomposition(state: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Decompose ``report_mean - population_mean`` into four named components."""
    from .metrics import decompose, mean_stance

    design = ctx["design"]
    population_mean = mean_stance(state, ctx["all_ids"])
    frame_mean = mean_stance(state, ctx["frame_ids"])
    invited_mean = mean_stance(state, ctx["invited_ids"])
    responded_mean = mean_stance(state, ctx["responded_ids"])

    valid_ids = ctx["valid_ids"]
    reports = ctx["reports"]
    if valid_ids:
        s = sum(
            1.0 if reports.get(a) == SUPPORT else 0.0
            for a in valid_ids
        )
        report_mean: Optional[float] = s / len(valid_ids)
    else:
        report_mean = None

    sample = {
        "frame_ids": ctx["frame_ids"],
        "invited_ids": ctx["invited_ids"],
        "responded_ids": ctx["responded_ids"],
        "valid_ids": valid_ids,
        "frame_mean": frame_mean,
        "invited_mean": invited_mean,
        "responded_mean": responded_mean,
        "report_mean": report_mean,
    }
    out = decompose(sample, population_mean)
    out = {"method": design["method"], **out}

    # Note the degenerate-but-defined case explicitly, so nobody reads a
    # structural zero as an empirical finding.
    if design["method"] == "public":
        out["reason"] = (
            "public observation: frame, invited set and respondent set are the "
            "same people, so sampling/nonresponse/reporting are structurally "
            "zero; only coverage is an empirical quantity"
        )
    elif design["method"] == "census" and out["total_pp"] is not None and out["total_pp"] == 0.0:
        out["reason"] = (
            "census with full response and a truthful neutral questionnaire: all "
            "four components are zero by construction"
        )
    elif design["method"] == "stratified":
        out["reason"] = (
            "stratified SRS within each known class stratum (post-stratified "
            "estimate available as poststratified_support_rate); the four-term "
            "decomposition uses the raw pooled respondent mean"
        )
    return out
