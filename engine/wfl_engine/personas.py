"""Read-only persona bank: cleaning, conflict isolation and distribution audit.

The 961-record synthetic persona bank is a **separate asset** from the campus
first lesson: lesson agents are built from a dedicated synthetic student spec,
and nobody's age, occupation or region is ever used to *infer* institutional
trust or cognitive style.  This module exists to audit and serve the original
bank for the later governance scenarios.

Observed facts (verified read-only, see ``docs/persona_audit.json``)::

    961 records, 41 rows with dirty keys
    initial_rust       19   (all 19 collide with an existing initial_trust)
    expression_tyle    19   (duplicate of expression_style)
    initial_ulnerability 1
    expression_estyle   1
    expression_ulture   1
    5 distinct expression_style templates
    eta^2 of stance_type on initial_trust = 0.8682  (~86.8%)

If a later measurement disagrees with these pre-registered observations the
difference is reported, never silently reconciled (``compare_to_declared``).

Rules honoured here:

* the source file is opened read-only and never rewritten;
* a colliding dirty key is **isolated** (kept verbatim under ``conflicts``),
  never merged over the correct field;
* missing values stay missing: no imputation, no NaN in output.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from . import rng
from .domain import no_resource, num

PERSONA_MODEL_VERSION = "persona-1"

#: Dirty key -> the canonical key it should have been.
DIRTY_ALIASES: Dict[str, str] = {
    "initial_rust": "initial_trust",
    "initial_ulnerability": "core_vulnerability",
    "expression_tyle": "expression_style",
    "expression_estyle": "expression_style",
    "expression_ulture": "expression_style",
}

#: Pre-registered observations from the handover document.  These are *claims
#: to be checked*, not expected values to tune towards.
DECLARED = {
    "personas": 961,
    "dirty_rows": 41,
    "initial_rust_rows": 19,
    "rust_conflicts": 18,
    "expression_templates": 5,
    "eta2_expected": 0.868,
}

DEFAULT_PERSONA_FILE = os.path.join(
    os.environ.get("FISHERLAB_CORPUS", os.path.join(os.path.expanduser("~"), ".fisherlab", "data")), "agent_personas.json"
)

_CACHE: Dict[str, List[Dict[str, Any]]] = {}


def persona_path() -> str:
    return os.environ.get("WFL_PERSONA_FILE") or DEFAULT_PERSONA_FILE


def load_raw(path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Read the persona bank read-only; cached per path."""
    p = path or persona_path()
    if p in _CACHE:
        return _CACHE[p]
    if not os.path.isfile(p):
        raise no_resource(
            f"persona bank not found at {p!r}; the campus lesson does not need it, "
            "so the rest of the engine keeps working"
        )
    try:
        with open(p, "r", encoding="utf-8") as fh:
            rows = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        raise no_resource(f"could not read the persona bank: {type(exc).__name__}: {exc}")
    if not isinstance(rows, list):
        raise no_resource("persona bank must be a JSON array of records")
    _CACHE[p] = rows
    return rows


def clean_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Split a record into canonical fields plus an isolated conflict block."""
    std: Dict[str, Any] = {}
    conflicts: List[Dict[str, Any]] = []

    demo = row.get("demographics") if isinstance(row.get("demographics"), dict) else {}
    psy = row.get("psychology") if isinstance(row.get("psychology"), dict) else {}

    std["persona_id"] = row.get("persona_id")
    std["age"] = demo.get("age")
    std["occupation"] = demo.get("occupation")
    std["location"] = demo.get("location")
    std["stance_type"] = psy.get("stance_type")
    std["personality_traits"] = psy.get("personality_traits")
    std["core_vulnerability"] = psy.get("core_vulnerability")
    std["initial_trust"] = num(row.get("initial_trust"))
    std["bio"] = row.get("bio")
    std["expression_style"] = row.get("expression_style")

    for dirty, canon in DIRTY_ALIASES.items():
        if dirty not in row:
            continue
        value = row[dirty]
        current = std.get(canon)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = num(value)
        if canon == "core_vulnerability":
            current = psy.get("core_vulnerability")
        if current == value:
            conflicts.append({"key": dirty, "canonical": canon, "value": value, "verdict": "duplicate"})
        else:
            conflicts.append({"key": dirty, "canonical": canon, "value": value, "verdict": "conflict"})
    out = {"fields": std, "conflicts": conflicts, "dirty": bool(conflicts)}
    return out


def clean_bank(path: Optional[str] = None) -> List[Dict[str, Any]]:
    return [clean_row(r) for r in load_raw(path)]


def _eta_squared(groups: Dict[str, List[float]]) -> Optional[float]:
    """Group variance share of a continuous variable (0-1)."""
    allv = [v for g in groups.values() for v in g]
    if len(allv) < 2:
        return None
    grand = sum(allv) / len(allv)
    ss_total = sum((v - grand) ** 2 for v in allv)
    if ss_total <= 0:
        return None
    ss_between = sum(len(g) * ((sum(g) / len(g)) - grand) ** 2 for g in groups.values() if g)
    return ss_between / ss_total


def audit(path: Optional[str] = None) -> Dict[str, Any]:
    """Measured audit of the raw bank, with a declared-vs-measured diff."""
    rows = load_raw(path)
    measured = _measure(rows, source=path or persona_path())
    measured["declared_comparison"] = compare_to_declared(measured)
    return measured


def _measure(rows: List[Dict[str, Any]], source: Optional[str] = None) -> Dict[str, Any]:
    cleaned = [clean_row(r) for r in rows]
    dirty_rows = [c for c in cleaned if c["dirty"]]
    rust_rows = [c for c in dirty_rows if any(x["key"] == "initial_rust" for x in c["conflicts"])]
    rust_conflicts = [
        c for c in rust_rows if any(x["verdict"] == "conflict" for x in c["conflicts"])
    ]

    styles: Dict[str, int] = {}
    for c in cleaned:
        s = c["fields"].get("expression_style")
        if s is None:
            continue
        styles[str(s)[:40]] = styles.get(str(s)[:40], 0) + 1

    groups: Dict[str, List[float]] = {}
    for c in cleaned:
        st = c["fields"].get("stance_type")
        tr = c["fields"].get("initial_trust")
        if st is None or tr is None:
            continue
        groups.setdefault(str(st), []).append(float(tr))

    trusts = [c["fields"]["initial_trust"] for c in cleaned if c["fields"].get("initial_trust") is not None]

    def band(age: Optional[int]) -> Optional[str]:
        if age is None:
            return None
        if age < 25:
            return "<25"
        if age <= 45:
            return "25-45"
        if age <= 59:
            return "46-59"
        return ">=60"

    age_bands: Dict[str, int] = {}
    for c in cleaned:
        b = band(c["fields"].get("age"))
        if b:
            age_bands[b] = age_bands.get(b, 0) + 1

    return {
        "source": source or persona_path(),
        "model_version": PERSONA_MODEL_VERSION,
        "count": len(cleaned),
        "dirty_rows": len(dirty_rows),
        "initial_rust_rows": len(rust_rows),
        "rust_conflicts": len(rust_conflicts),
        "expression_templates": len(styles),
        "expression_style_counts": styles,
        "eta2_stance_type_on_initial_trust": (
            round(_eta_squared(groups), 4) if _eta_squared(groups) is not None else None
        ),
        "stance_type_counts": {k: len(v) for k, v in sorted(groups.items())},
        "initial_trust": {
            "n": len(trusts),
            "min": min(trusts) if trusts else None,
            "max": max(trusts) if trusts else None,
            "mean": round(sum(trusts) / len(trusts), 4) if trusts else None,
        },
        "age_bands": age_bands,
        "conflicts_isolated": [
            {
                "persona_id": c["fields"]["persona_id"],
                "conflicts": [dict(x) for x in c["conflicts"]],
            }
            for c in rust_conflicts[:50]
        ],
        "notes": [
            "dirty keys are isolated, never merged over the canonical field",
            "no value is imputed; missing data stays null",
            "age, occupation and location are never used to infer institutional "
            "trust or cognitive style",
            "this bank is separate from the campus first lesson, whose 60 students "
            "come from a dedicated synthetic student spec",
        ],
    }


def compare_to_declared(measured: Dict[str, Any]) -> Dict[str, Any]:
    """Report every measured field against the pre-registered observation."""
    eta = measured.get("eta2_stance_type_on_initial_trust")
    pairs: List[Tuple[str, Any, Any]] = [
        ("personas", DECLARED["personas"], measured.get("count")),
        ("dirty_rows", DECLARED["dirty_rows"], measured.get("dirty_rows")),
        ("initial_rust_rows", DECLARED["initial_rust_rows"], measured.get("initial_rust_rows")),
        ("rust_conflicts", DECLARED["rust_conflicts"], measured.get("rust_conflicts")),
        ("expression_templates", DECLARED["expression_templates"], measured.get("expression_templates")),
        (
            "eta2_expected",
            DECLARED["eta2_expected"],
            None if eta is None else round(float(eta), 3),
        ),
    ]
    out: Dict[str, Any] = {}
    for name, declared, actual in pairs:
        if actual is None:
            out[name] = {"declared": declared, "measured": None, "match": None}
        elif isinstance(declared, float):
            ok = math.isclose(float(declared), float(actual), abs_tol=1e-3)
            out[name] = {"declared": declared, "measured": actual, "match": ok}
        else:
            out[name] = {"declared": declared, "measured": actual, "match": declared == actual}
    return out


def declared_mismatches(measured: Dict[str, Any]) -> List[str]:
    cmp = measured.get("declared_comparison") or compare_to_declared(measured)
    return [
        f"{k}: declared {v['declared']!r}, measured {v['measured']!r}"
        for k, v in cmp.items()
        if v.get("match") is False
    ]


# --------------------------------------------------------------------------
# three distributions, for the D4 comparison task
# --------------------------------------------------------------------------


def independent_trust(n: int, seed: int, lo: float = 1.5, hi: float = 10.0) -> List[float]:
    """Distribution 1: trust fully independent of every other attribute."""
    return [round(lo + (hi - lo) * rng.uniform01(seed, "persona-trust", i), 4) for i in range(n)]


def _real_category_means() -> Tuple[Dict[str, float], float, Dict[str, float]]:
    """Category -> mean(trust), grand mean and within-category sd, from the real bank."""
    rows = load_raw()
    groups: Dict[str, List[float]] = {}
    for r in rows:
        c = clean_row(r)
        st = c["fields"].get("stance_type")
        tr = c["fields"].get("initial_trust")
        if st is None or tr is None:
            continue
        groups.setdefault(str(st), []).append(float(tr))
    means = {k: sum(v) / len(v) for k, v in groups.items() if v}
    allv = [x for v in groups.values() for x in v]
    grand = sum(allv) / len(allv) if allv else 5.75
    sds: Dict[str, float] = {}
    for k, v in groups.items():
        if len(v) > 1:
            m = means[k]
            sds[k] = math.sqrt(sum((x - m) ** 2 for x in v) / len(v))
        else:
            sds[k] = 0.0
    return means, grand, sds


def controlled_lift_trust(
    n: int, seed: int, stance_types: List[str], strength: float = 0.35
) -> List[float]:
    """Distribution 2: trust independent of demographics but *weakly* shifted by category.

    A controlled lift ``strength * (category_mean - grand_mean)`` is added to
    an otherwise independent draw.  ``strength=0`` is the independent
    distribution; ``strength=1`` reproduces the original bank's group means.
    No age, occupation or region is used anywhere.
    """
    means, grand, _ = _real_category_means()
    base = independent_trust(n, seed, 1.5, 10.0)
    out: List[float] = []
    for i in range(n):
        st = stance_types[i % len(stance_types)] if stance_types else "unknown"
        shift = strength * (means.get(st, grand) - grand)
        out.append(round(max(1.5, min(10.0, base[i] + shift)), 4))
    return out


def template_trust(n: int, seed: int, stance_types: List[str]) -> List[float]:
    """Distribution 3: the original bank's category->trust template, resampled.

    Draws each person's trust from their category's real mean and within-group
    spread, with independent noise.  This is the high-coupling end: the
    category practically determines the value, exactly like the original bank.
    """
    means, grand, sds = _real_category_means()
    base = independent_trust(n, seed, -1.0, 1.0)  # standard-normal-ish noise
    out: List[float] = []
    for i in range(n):
        st = stance_types[i % len(stance_types)] if stance_types else "unknown"
        m = means.get(st, grand)
        sd = sds.get(st, 1.0)
        out.append(round(max(1.5, min(10.0, m + sd * base[i])), 4))
    return out


def distribution_report(n: int = 961, seed: int = 42) -> Dict[str, Any]:
    """Compare the three construction strategies on the real category mix."""
    rows = load_raw()
    cleaned = [clean_row(r) for r in rows]
    stances = [str(c["fields"].get("stance_type") or "unknown") for c in cleaned]
    n = min(n, len(stances)) or n
    stances = stances[:n]

    real = [c["fields"]["initial_trust"] for c in cleaned[:n]]
    real_v = [v for v in real if v is not None]

    def stats(values: List[float]) -> Dict[str, Any]:
        if not values:
            return {"n": 0, "mean": None, "sd": None, "min": None, "max": None}
        m = sum(values) / len(values)
        var = sum((v - m) ** 2 for v in values) / len(values)
        return {
            "n": len(values),
            "mean": round(m, 4),
            "sd": round(math.sqrt(var), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
        }

    def eta_by_group(values: List[float], labels: List[str]) -> Optional[float]:
        groups: Dict[str, List[float]] = {}
        for v, lab in zip(values, labels):
            groups.setdefault(lab, []).append(v)
        e = _eta_squared(groups)
        return round(e, 4) if e is not None else None

    indep = independent_trust(len(stances), seed)
    medi = controlled_lift_trust(len(stances), seed, stances, strength=0.35)
    tmpl = template_trust(len(stances), seed, stances)

    return {
        "model_version": PERSONA_MODEL_VERSION,
        "n": len(stances),
        "distributions": {
            "independent_synthetic": {
                **stats(indep),
                "eta2_by_category": eta_by_group(indep, stances),
            },
            "controlled_weak": {
                **stats(medi),
                "eta2_by_category": eta_by_group(medi, stances),
                "strength": 0.35,
            },
            "original_bank": {
                **stats(real_v),
                "eta2_by_category": eta_by_group(real_v, stances[: len(real_v)]),
            },
            "original_template_resampled": {
                **stats(tmpl),
                "eta2_by_category": eta_by_group(tmpl, stances),
            },
        },
        "reading": (
            "eta2 is the share of trust variance explained by the category label. "
            "The original bank couples category and trust tightly (~0.87); the "
            "controlled construction keeps the same categories while lowering that "
            "share (strength=0.35 -> about 0.075), and the independent draw removes "
            "it.  This is a comparison of construction choices, not a claim about "
            "real populations."
        ),
    }


def summarise_personas_for_view(limit: int = 0) -> Dict[str, Any]:
    """Small, non-sensitive summary usable by a UI without loading everything."""
    rows = load_raw()
    c = [clean_row(r) for r in rows]
    return {
        "model_version": PERSONA_MODEL_VERSION,
        "count": len(c),
        "dirty_rows": sum(1 for x in c if x["dirty"]),
        "conflicts": sum(1 for x in c for y in x["conflicts"] if y["verdict"] == "conflict"),
        "isolated_examples": [
            {"persona_id": x["fields"]["persona_id"], "keys": [y["key"] for y in x["conflicts"]]}
            for x in c
            if x["dirty"]
        ][: max(0, limit) or 10],
    }
