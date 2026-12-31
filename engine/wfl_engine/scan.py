"""Offline parameter-grid x seed scanning.

``scan`` is the falsification workhorse of the third lesson: the caller hands in
a *complete* grid of parameter objects and a list of seeds, and gets back one row
per (grid cell, seed) in input order.  Nothing is filtered, nothing is
summarised away, and a cell whose metric cannot be computed is returned as
``undefined`` rather than dropped -- the denominator is public.

The scan runs entirely inside this call (no server, no scheduling), so Helium
can drive it in small batches by simply partitioning ``grid``/``seeds`` itself.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import simulation
from .domain import (
    bad_request,
    build_world,
    make_view,
    normalise_params,
    num,
    out_of_range,
    scenario_spec,
)
from .metrics import classify


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise bad_request(f"{name} must be an integer")
    return value


def _metric_value(state: Dict[str, Any], metric: str) -> Optional[float]:
    """Public metric of the *last completed round*, in percentage points."""
    hist = state.get("history") or []
    if not hist:
        return None
    last = hist[-1]
    rnd = int(last["round"])
    evs = [
        e
        for e in state["events"]
        if e["round"] == rnd and e["kind"] == "speech"
    ]
    speakers: List[Dict[str, Any]] = []
    seen = set()
    for e in evs:
        if e["actor_id"] not in seen:
            seen.add(e["actor_id"])
            speakers.append(e)
    support_speakers = sum(1 for e in speakers if e.get("stance") == "support")
    public_rate = (support_speakers / len(speakers)) if speakers else None

    private_n = state["n"]
    private_support = sum(
        1 for a in state["agents"] if a["private_stance"] == "support"
    )
    private_rate = (private_support / private_n) if private_n else None

    if metric == "public_gap_pp":
        if public_rate is None or private_rate is None:
            return None
        return num(round((public_rate - private_rate) * 100.0, 6))
    if metric == "public_support_rate_pp":
        if public_rate is None:
            return None
        return num(round(public_rate * 100.0, 6))
    if metric == "speaker_n":
        if public_rate is None:
            return None
        return num(float(len(speakers)))
    if metric == "support_speaker_n":
        if public_rate is None:
            return None
        return num(float(support_speakers))
    raise bad_request(
        f"unknown metric {metric!r}; supported: public_gap_pp, "
        "public_support_rate_pp, speaker_n, support_speaker_n"
    )


def run_scan(payload: Dict[str, Any]) -> Dict[str, Any]:
    scenario = payload.get("scenario", "campus_gate")
    if not isinstance(scenario, str):
        raise bad_request("payload.scenario must be a string")
    scenario_spec(scenario)

    seeds = payload.get("seeds")
    if not isinstance(seeds, list) or not seeds:
        raise bad_request("payload.seeds must be a non-empty array of integers")
    seeds = [_int(s, "payload.seeds[]") for s in seeds]

    grid = payload.get("grid")
    if not isinstance(grid, list) or not grid:
        raise bad_request("payload.grid must be a non-empty array of param objects")

    n = _int(payload.get("n", 60), "payload.n")
    rounds = _int(payload.get("rounds", 6), "payload.rounds")
    if n < 2:
        raise out_of_range("payload.n must be >= 2")
    if rounds < 1:
        raise out_of_range("payload.rounds must be >= 1")

    metric = payload.get("metric", "public_gap_pp")
    if not isinstance(metric, str):
        raise bad_request("payload.metric must be a string")
    band = num(payload.get("band_pp", 5))
    if band is None:
        raise bad_request("payload.band_pp must be a finite number")

    rows: List[Dict[str, Any]] = []
    warnings: List[str] = []
    undefined_count = 0

    for cell_index, cell in enumerate(grid):
        if not isinstance(cell, dict):
            raise bad_request(f"payload.grid[{cell_index}] must be an object")
        params, cell_warnings = normalise_params(cell, scenario)
        for w in cell_warnings:
            warnings.append(f"grid[{cell_index}]: {w}")

        for seed in seeds:
            run_id = f"scan-{cell_index}-{seed}"
            try:
                state = build_world(scenario, seed, n, rounds, params, run_id)
                for _ in range(rounds):
                    state = simulation.step(state)
                value = _metric_value(state, metric)
            except Exception as exc:  # noqa: BLE001 - one bad cell must not abort
                rows.append(
                    {
                        "params": dict(params),
                        "seed": seed,
                        "value_pp": None,
                        "category": "undefined",
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
                undefined_count += 1
                continue

            # A final round in which nobody spoke yields no measurement.  It is
            # kept and labelled ``undefined``; it is never counted as "no effect".
            reason = "last round had no speakers" if value is None else ""
            if value is None:
                undefined_count += 1
            rows.append(
                {
                    "params": dict(params),
                    "seed": seed,
                    "value_pp": value,
                    "category": classify(value, float(band)),
                    "reason": reason,
                }
            )

    if undefined_count:
        warnings.append(
            f"{undefined_count} of {len(rows)} rows are undefined and are kept "
            "in place; none were dropped"
        )

    return {
        "rows": rows,
        "metric": metric,
        "band_pp": float(band),
        "n": n,
        "rounds": rounds,
        "total_rows": len(rows),
        "undefined_rows": undefined_count,
        "warnings": warnings,
    }
