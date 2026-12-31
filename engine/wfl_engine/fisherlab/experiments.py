"""Four-world paired counterfactual comparison (`00 / 10 / 01 / 11`) & 20-seed batch runner."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..domain import bad_request
from .contracts import BPS_MAX, require_int, share_bp


def _quartile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 4)


def compute_interaction_pp(y00_bp: int, y10_bp: int, y01_bp: int, y11_bp: int) -> Dict[str, Any]:
    """Exact percentage-point interaction: I = Y11 - Y10 - Y01 + Y00 (inputs in 0..10000 bp)."""
    eff_a = (y10_bp - y00_bp) / 100.0
    eff_b = (y01_bp - y00_bp) / 100.0
    inter = (y11_bp - y10_bp - y01_bp + y00_bp) / 100.0
    return {
        "y00_pct": round(y00_bp / 100.0, 2),
        "y10_pct": round(y10_bp / 100.0, 2),
        "y01_pct": round(y01_bp / 100.0, 2),
        "y11_pct": round(y11_bp / 100.0, 2),
        "effect_a_pp": round(eff_a, 2),
        "effect_b_pp": round(eff_b, 2),
        "interaction_pp": round(inter, 2),
        "formula_zh": f"{round(y11_bp/100,2)} − {round(y10_bp/100,2)} − {round(y01_bp/100,2)} + {round(y00_bp/100,2)} = {round(inter,2)}",
    }


def fl_compare(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compare aligned 2-factor runs (`00`, `10`, `01`, `11`) and forbid mismatched stitching."""
    manifests = payload.get("aligned_run_manifests")
    series = payload.get("metric_series")
    design = payload.get("design") or {}
    if not isinstance(manifests, dict) or not isinstance(series, dict):
        raise bad_request("aligned_run_manifests and metric_series are required")

    required_cells = ("00", "10", "01", "11")
    missing_cells = [c for c in required_cells if c not in manifests or c not in series or manifests[c] is None or series[c] is None]
    warnings: List[str] = []

    if missing_cells:
        return {
            "aligned": False,
            "missing_cells": missing_cells,
            "differences": None,
            "interactions": None,
            "validity_warnings": [f"缺少对照组 {missing_cells}，无法计算交互效应。"],
        }

    # Strict alignment verification across population, graph, seed, round, capacity, mode, version
    check_keys = ("population_hash", "graph_hash", "seed", "round", "capacity_per_round", "mode", "engine_build_id")
    mismatches: List[str] = []
    ref = manifests["00"]
    for key in check_keys:
        ref_val = ref.get(key)
        for cell in ("10", "01", "11"):
            if manifests[cell].get(key) != ref_val:
                mismatches.append(f"{key}: 00={ref_val!r} vs {cell}={manifests[cell].get(key)!r}")
    if mismatches:
        return {
            "aligned": False,
            "missing_cells": [],
            "mismatches": mismatches,
            "differences": None,
            "interactions": None,
            "validity_warnings": ["各组运行基线不一致，禁止拼图或计算交互效应：" + "；".join(mismatches)],
        }

    target_metric = str(design.get("metric", "completed_rate_bp"))
    vals: Dict[str, int] = {}
    for cell in required_cells:
        raw_v = series[cell].get(target_metric) if isinstance(series[cell], dict) else None
        if isinstance(raw_v, bool) or not isinstance(raw_v, int):
            return {
                "aligned": False,
                "missing_cells": [],
                "differences": None,
                "interactions": None,
                "validity_warnings": [f"组 {cell} 缺少整数分点指标 {target_metric!r}。"],
            }
        vals[cell] = raw_v

    inter = compute_interaction_pp(vals["00"], vals["10"], vals["01"], vals["11"])

    # Warn when non-zero interaction may arise from clipping, capacity ceilings, or thresholds
    if abs(inter["interaction_pp"]) > 0:
        warnings.append("非零交互差异也可能来自概率截断（0/10000）、服务办理容量上限或行为阈值阶跃，不能直接视为心理协同。")
    if any(series[c].get("capacity_saturated") for c in required_cells if isinstance(series[c], dict)):
        warnings.append("检测到办理队列出现容量饱和：更高申请意愿可能被每轮名额上限压平。")
    if any(series[c].get("prob_clipped") for c in required_cells if isinstance(series[c], dict)):
        warnings.append("检测到概率触发 0/10000 截断边界，可能产生机械性非线性交互。")
    if str(ref.get("mode", "")).startswith("hybrid") or "model" in str(ref.get("mode", "")):
        warnings.append("模型组包含采样/生成随机性，请与确定性规则批跑分开解读。")

    return {
        "aligned": True,
        "missing_cells": [],
        "metric": target_metric,
        "differences": {
            "effect_a_pp": inter["effect_a_pp"],
            "effect_b_pp": inter["effect_b_pp"],
        },
        "interactions": inter,
        "validity_warnings": warnings,
    }


def summarize_paired_seeds(
    seed_rows: Sequence[Dict[str, Any]],
    *,
    expected_direction: str = "positive",
) -> Dict[str, Any]:
    """Summarize pre-registered paired seeds (e.g. 20 seeds) keeping counterexamples intact."""
    if not seed_rows:
        return {"n_seeds": 0, "valid_n": 0, "mean_interaction_pp": None}
    valid = [r for r in seed_rows if r.get("interaction_pp") is not None]
    vals = sorted(float(r["interaction_pp"]) for r in valid)
    pos_n = sum(1 for v in vals if v > 0)
    neg_n = sum(1 for v in vals if v < 0)
    zero_n = sum(1 for v in vals if v == 0)

    first_counterexample: Optional[Dict[str, Any]] = None
    for r in seed_rows:
        v = r.get("interaction_pp")
        if v is None:
            continue
        fv = float(v)
        if expected_direction == "positive" and fv <= 0:
            first_counterexample = dict(r)
            break
        if expected_direction == "negative" and fv >= 0:
            first_counterexample = dict(r)
            break

    return {
        "n_seeds": len(seed_rows),
        "valid_n": len(valid),
        "missing_n": len(seed_rows) - len(valid),
        "mean_interaction_pp": round(sum(vals) / len(vals), 4) if vals else None,
        "p25": _quartile(vals, 0.25) if vals else None,
        "median": _quartile(vals, 0.50) if vals else None,
        "p75": _quartile(vals, 0.75) if vals else None,
        "min": vals[0] if vals else None,
        "max": vals[-1] if vals else None,
        "positive_n": pos_n,
        "negative_n": neg_n,
        "zero_n": zero_n,
        "first_counterexample": first_counterexample,
        "note_zh": "保留全部正、负、零结果及反例；禁止事后挑种子。",
    }
