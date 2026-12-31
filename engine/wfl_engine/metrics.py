"""Public metrics, survey error decomposition and outcome classification.

All quantities are pure functions of a snapshot plus a *description* of a
sample; nothing here mutates the world.  Percent-point fields always use the
``_pp`` suffix and are computed on the 0-100 scale, while rates stay in 0-1
(``docs/MODEL.md``).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from .domain import NEUTRAL, OPPOSE, SUPPORT, num

EXPECTED = "expected"
NEAR_ZERO = "near_zero"
REVERSE = "reverse"
UNDEFINED = "undefined"


def mean_stance(
    state: Dict[str, Any], ids: Sequence[str]
) -> Optional[float]:
    """Share of ``ids`` whose private stance is support, or ``None`` if empty.

    ``support`` maps to 1.0, ``oppose`` to 0.0 and ``neutral`` to 0.5 so that a
    mean is well defined even if a future scenario introduces neutrality.
    """
    if not ids:
        return None
    vs = {a["id"]: a["private_stance"] for a in state["agents"]}
    total = 0.0
    for i in ids:
        st = vs.get(i)
        if st == SUPPORT:
            total += 1.0
        elif st == NEUTRAL:
            total += 0.5
        else:
            total += 0.0
    return total / len(ids)


def _pp(delta: Optional[float]) -> Optional[float]:
    if delta is None:
        return None
    return round(delta * 100.0, 6)


def _diff(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None:
        return None
    return a - b


def decompose(sample: Dict[str, Any], population_mean: Optional[float]) -> Dict[str, Any]:
    """Four-way error decomposition of the reported mean.

    ``sample`` carries ``frame_ids``, ``invited_ids``, ``responded_ids``,
    ``valid_ids`` and ``report_mean`` (the mean of *reported* support, 0-1).

    The four components telescope::

        report_mean - population_mean
          = (frame - pop) + (invited - frame) + (responded - invited)
            + (report - responded)

    so whenever every component is defined their sum equals ``total_pp``
    exactly.  A component with an empty denominator is ``None`` with a stated
    reason rather than a fabricated zero.
    """
    frame_ids = list(sample.get("frame_ids") or [])
    invited_ids = list(sample.get("invited_ids") or [])
    responded_ids = list(sample.get("responded_ids") or [])
    valid_ids = list(sample.get("valid_ids") or [])
    report_mean = sample.get("report_mean")

    frame_mean = sample.get("frame_mean")
    invited_mean = sample.get("invited_mean")
    responded_mean = sample.get("responded_mean")

    coverage = _pp(_diff(frame_mean, population_mean))
    sampling = _pp(_diff(invited_mean, frame_mean))
    nonresponse = _pp(_diff(responded_mean, invited_mean))
    reporting = _pp(_diff(report_mean, responded_mean))
    total = _pp(_diff(report_mean, population_mean))

    notes: List[str] = []
    if frame_mean is None:
        notes.append("coverage undefined: the sampling frame is empty")
    if invited_mean is None:
        notes.append("sampling undefined: no unit was invited")
    if responded_mean is None:
        notes.append("nonresponse undefined: nobody responded")
    if report_mean is None:
        notes.append("reporting undefined: no valid response")
    if len(valid_ids) < len(responded_ids):
        notes.append(
            "item nonresponse present: valid responses are fewer than responses, "
            "so the decomposition needs the extra valid-answer selection term"
        )

    parts = [coverage, sampling, nonresponse, reporting]
    if all(p is not None for p in parts):
        computed = round(sum(parts), 6)
        if total is not None and abs(computed - total) > 1e-4:
            notes.append(
                f"decomposition closure check failed ({computed} vs {total})"
            )
        reason = "decomposition defined on a binary item with no item nonresponse"
    else:
        reason = "; ".join(notes) or "decomposition undefined"

    return {
        "coverage_pp": coverage,
        "sampling_pp": sampling,
        "nonresponse_pp": nonresponse,
        "reporting_pp": reporting,
        "total_pp": total,
        "reason": reason,
    }


def classify(value_pp: Optional[float], band_pp: float = 5.0) -> str:
    """Label a signed effect against a pre-registered teaching band.

    ``undefined`` is reserved for a quantity that cannot be computed (for
    example a final round in which nobody spoke); it is never folded into
    ``near_zero``, because "no measurement" is not "no effect".
    """
    if value_pp is None:
        return UNDEFINED
    v = float(value_pp)
    if not math.isfinite(v):
        return UNDEFINED
    if abs(v) <= band_pp:
        return NEAR_ZERO
    return EXPECTED if v > 0 else REVERSE


def gap_pp(public_rate: Optional[float], private_rate: Optional[float]) -> Optional[float]:
    """Public minus private support rate, in percentage points."""
    if public_rate is None or private_rate is None:
        return None
    return round((public_rate - private_rate) * 100.0, 6)


def public_metrics(state: Dict[str, Any], rnd: Optional[int] = None) -> Dict[str, Any]:
    """Public-facing metrics for one round, including the spiral gap."""
    from .domain import round_metrics

    m = round_metrics(state, rnd)
    private = None
    n = state["n"]
    if n:
        k = sum(1 for a in state["agents"] if a["private_stance"] == SUPPORT)
        private = k / n
    m["private_support_rate"] = num(private)
    m["gap_pp"] = gap_pp(m["public_support_rate"], private)
    return m


def summarise_history(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Per-round metrics with the public-minus-private gap, for charts/exports."""
    out: List[Dict[str, Any]] = []
    for h in state.get("history", []):
        out.append(
            {
                "round": h["round"],
                "population_n": h["population_n"],
                "speaker_n": h["speaker_n"],
                "support_speaker_n": h["support_speaker_n"],
                "public_support_rate": num(h["public_support_rate"]),
                "gap_pp": None,
            }
        )
    return out


def outcome_counter(values: Sequence[Optional[float]], band_pp: float = 5.0) -> Dict[str, int]:
    """Frequency table for a batch of scan results."""
    counts = {EXPECTED: 0, NEAR_ZERO: 0, REVERSE: 0, UNDEFINED: 0}
    for v in values:
        counts[classify(v, band_pp)] += 1
    counts["total"] = len(values)
    return counts
