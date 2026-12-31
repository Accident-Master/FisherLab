"""Draw a fresh population exclusively from broad distributions, separate from policy fit."""

import random, re
from collections import Counter
from .contracts import sha256_digest
from .population import build_role_summary, audit_population


def draw_background(rng, tables):
    person = {}
    fallback = 0
    for dims in (
        "age_band",
        "gender",
        "age_band education",
        "age_band marital",
        "age_band employment",
        "age_band urban",
        "urban employment occupation",
        "hukou",
    ):
        keys = dims.split()
        prefix = "".join(person[k] + "|" for k in keys[:-1])
        choices = {
            k.split("|")[-1]: v for k, v in tables[dims].items() if k.startswith(prefix)
        }
        if not choices:
            fallback += 1
            choices = tables[keys[-1]]
        person[keys[-1]] = rng.choices(list(choices), list(choices.values()))[0]
    return person, fallback


def fit_policy(p, policy):
    # Monetary assumptions in yuan/month, 2 yuan per ride. No policy-name seed.
    text = policy["text"] + " " + policy["target_action"]
    base = p["prior_need"]
    time = p["prior_time"]
    channel = policy["channels"]
    access = (
        p["digital_access"]
        if channel == ["online"]
        else time
        if channel == ["desk"]
        else max(time, p["digital_access"])
    )
    if "月票" in text or "公交" in text:
        price = re.search(r"(\d+(?:\.\d+)?)\s*元", text)
        fare = float(price[1]) if price else 100
        if not p["bus_user"]:
            need = base // 5
        else:
            saving = p["rides"] * 2 - fare
            need = (
                3700
                + base // 4
                + int(saving * (14 + p["cost_sensitivity"] / 380))
                + access // 7
            )
    elif "门诊" in text or "就诊" in text:
        hour = re.search(r"(\d{1,2})\s*(?:点|时|:00)", text)
        late = bool(hour and int(hour[1]) >= 19)
        weekend = bool(re.search("周末|周六|周日|星期六|星期日", text))
        time = min(
            10000,
            time
            + (2600 if weekend and p["weekday_busy"] else 0)
            + (1600 if late and p["evening_free"] else 0),
        )
        need = (p["care_need"] * 6 + time * 2 + access * 2) // 10
    else:
        need = (base * 8 + access * 2) // 10
    p["time_access"] = time
    p["need"] = max(
        0,
        min(
            10000, need - int(policy.get("cost_bp", 0)) * p["cost_sensitivity"] // 20000
        ),
    )
    p["role_summary"] = p["role"] + "，" + build_role_summary(p)


def synthesize(profiles, seed, policy, source):
    if source == "css":
        from .css_table import DISTRIBUTIONS, VERSION
    else:
        VERSION = "transparent-v32"
    rng = random.Random(f"FL32:{seed}")
    fallback = 0
    identity = []
    for p in profiles:
        if source == "css":
            background, k = draw_background(rng, DISTRIBUTIONS)
            fallback += k
            p.update(
                background,
                role=background["occupation"]
                if background["occupation"] != "非在业"
                else "社区居民",
            )
        # Separate synthetic priors from measured background. Never predict opinions from occupation.
        u = random.Random(f"FL32-fit:{seed}:" + p["id"])
        p.update(
            bus_user=u.random() < 0.52,
            rides=u.randrange(10, 85),
            care_need=u.randrange(10001),
            evening_free=u.random() < 0.55,
            weekday_busy=u.random() < 0.61,
            prior_need=p["need"],
            prior_time=p["time_access"],
        )
        identity.append(
            {
                k: v
                for k, v in p.items()
                if k not in ("role_summary", "has_docs", "has_assistance")
            }
        )
        fit_policy(p, policy)
    audit = audit_population(profiles)
    audit.update(
        source=source,
        version=VERSION,
        fallback=fallback,
        population_hash=sha256_digest([VERSION, identity]),
    )
    return audit


def resident_context(profile, state):
    """Allow only synthetic abstract role constraints, never demographic combinations."""
    level = lambda x: "较低" if x < 3500 else "较高" if x >= 6500 else "中等"
    brief = profile.get("role_summary", "合成居民")
    return {
        "id": profile["id"],
        "role_brief": brief[:175],
        "constraint": "数字便利度"
        + level(profile.get("digital_access", 5000))
        + "，核实倾向"
        + level(profile.get("verify_tendency", 5000)),
        "status": state.get("service_state", "none"),
    }


def describe(profiles, audit):
    dims = (
        [
            "age_band",
            "education",
            "occupation",
            "age_band education",
            "age_band employment",
            "urban occupation",
        ]
        if audit.get("source") in ("css", "CSS2023_RECORDS")
        else ["role", "channel_pref"]
    )
    counts = {
        k: dict(Counter(" · ".join(p.get(f, "—") for f in k.split()) for p in profiles))
        for k in dims
    }
    return dict(
        source=audit.get("source", "legacy"),
        version=audit.get("version", "baseline-v31"),
        counts=counts,
        n=len(profiles),
    )
