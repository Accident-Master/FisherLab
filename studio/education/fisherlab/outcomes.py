"""Versioned observation functions, shared by export and review."""

import random, math
from .commands import FisherLabError, payload_digest

SPEC = {
    "custom": ("自定义综合分", "按预注册权重计算的私人立场与信任加权分"),
    "satisfaction": ("事件/政策满意度", "知晓后内禀满意度代理（未获知严格为NA，非调查实测）"),
    "happiness": ("模拟幸福感", "节点内禀一般幸福感代理 0–10000（R0 起演化，旧实验回退基线差）"),
    "public": ("公开支持", "当轮公开发言者中最后一次明确支持的比例"),
    "private": ("私人立场", "知晓者私态分值"),
    "participation": ("行动参与", "截至本轮已行动人数比例"),
    "trust": ("信任", "模拟信任分值"),
    "reach": ("信息触达", "截至本轮已知晓比例"),
    "voice": ("表达选择", "当轮发言人数比例"),
}


def contract(d):
    key = d.get("outcome", "reach")
    scene = d.get("scene", "mixed")
    at = int(d.get("at", 1))
    groups = d.get("design", "observe")
    if (
        (key not in SPEC and not (d.get("society34") and key == "impact"))
        or scene not in ("mixed", "service", "opinion")
        or groups not in ("observe", "random")
        or not 1 <= at <= int(d["rounds"])
        or (key == "participation" and scene == "opinion")
    ):
        raise FisherLabError(
            "INVALID_INPUT", "请核对研究指标、处理轮次与场景，纯舆论无法测量办理。"
        )
    custom = str(d.get("customY", "")).strip()[:40]
    seed = int(d["seed"])
    n = int(d["n"])
    ids = [f"R{i:04}" if n == 1000 else f"R{i:03}" for i in range(1, n + 1)]
    random.Random(f"assignment:1:{seed}").shuffle(ids)
    treated = sorted(ids[: n // 2]) if groups == "random" else []
    take = math.ceil(
        len(treated) * d.get("policy", {}).get("initial_reach_bp", 10000) / 10000
    )
    targets = sorted(ids[: min(take, len(treated))])
    indicators = {}
    for k, (name, formula) in SPEC.items():
        binary = k in ("reach", "public", "participation", "voice")
        indicators[k] = dict(
            name=custom if k == key and custom else name,
            unit="比例" if binary else "分点",
            range=[-10000 if (k == "happiness" and not d.get("society34")) else 0, 1 if binary else 10000],
            population="本实验虚拟居民",
            baseline="第0轮，未发生事件为缺失",
            measurement="每轮提交后",
            direction=d.get("direction", "higher") if key == k else "higher",
            denominator="当轮发言者"
            if k == "public"
            else "已知晓者"
            if k in ("private", "satisfaction")
            else "全体",
            missing="NA",
            formula=formula,
            source="simulation_rule",
            version="Y1",
        )
    weight = int(d.get("customWeight", 50))
    if not 0 <= weight <= 100:
        raise FisherLabError("INVALID_INPUT", "权重须为 0–100。")
    indicators["custom"].update(
        denominator="已知晓者", formula=f"私态 × {weight}% + 信任 × {100 - weight}%"
    )
    result = dict(
        custom_weight=weight,
        question=(
            d.get("question") or d.get("policy", {}).get("title") or "政策触达与响应"
        )[:140],
        primary=key,
        scene=scene,
        design=groups,
        at=at,
        treated=treated,
        targets=targets,
        seed=seed,
        indicators=indicators,
        version="research-1",
        analysis_mode="all_intrinsic" if d.get("society34") else "single_primary",
        spillover="对照组首次获知后标为污染；不可据此直接识别现实因果",
    )
    result["digest"] = payload_digest(result)
    return result


def observation(plan, pid, r, state, choice, baseline):
    aware = state.get("aware_at") is not None
    action = choice.get("chosen", {})
    spoken = action["communication"] != "silent" if action else None
    att = state["attitude_bp"]
    trust = state["trust_bp"]
    weight = plan.get("custom_weight", 50)
    hap_intrinsic = state.get("happiness_bp")
    sat_intrinsic = state.get("satisfaction_bp")
    metrics = dict(
        custom=(att * weight + trust * (100 - weight)) / 100 if aware else None,
        satisfaction=(
            sat_intrinsic
            if sat_intrinsic is not None
            else ((att + trust) / 2 if aware else None)
        ),
        happiness=(
            hap_intrinsic
            if hap_intrinsic is not None
            else (att + trust - baseline["attitude_bp"] - baseline["trust_bp"]) / 2
        ),
        public=int(state["last_stance_dir"] == 1) if spoken else None,
        private=att if aware else None,
        participation=None
        if plan["scene"] == "opinion"
        else int(state["service_state"] == "completed"),
        trust=trust,
        reach=int(aware),
        voice=int(spoken) if spoken is not None else None,
    )
    if "network_impact" in choice or "impact" in plan.get("indicators", {}):
        metrics["impact"] = choice.get("network_impact", 0 if not r else None)
    invalid = None
    if choice.get("social_input") and (
        choice.get("proposal", {}).get("private", 1) is None
        or choice.get("source") == "rule_fallback"
    ):
        invalid = "技术缺失" if choice.get("source") == "rule_fallback" else "拒答"
        for k in ("private", "satisfaction", "happiness", "custom"):
            metrics[k] = None
        if invalid == "技术缺失":
            metrics.update(voice=None, public=None)
    assigned = plan["design"] == "random"
    treated = int(pid in plan["treated"]) if assigned else None
    key = plan["primary"]
    y = metrics[key]
    return dict(
        assignment=("treatment" if treated else "control")
        if assigned
        else "observational",
        treated=treated,
        post=int(r >= plan["at"]),
        exposure=int(aware),
        contaminated=int(aware and treated == 0) if assigned else None,
        y=y,
        missing_reason=None
        if y is not None
        else invalid
        or (
            "not_speaking"
            if key == "public"
            else "baseline"
            if not r
            else "unaware"
            if not aware
            else "not_applicable"
        ),
        **{"y_" + k: v for k, v in metrics.items()},
    )
