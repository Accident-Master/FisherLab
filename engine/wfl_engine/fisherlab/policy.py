"""Policy definitions, initial states, 6 operationalized mechanisms & AST preview evaluator.

IMPORTANT:
The Python mechanism evaluator here is strictly for:
1) Transparent offline preview (clearly labeled "未形式核验" / rule baseline), and
2) 10,000-vector differential testing against the compiled Lean 4 `fisherlab_eval`.
Formal runs MUST pass verified `formal_outputs` produced by Lean 4.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..domain import bad_request
from .contracts import (
    BPS_MAX,
    CHANNELS,
    MAX_POLICY_LEN,
    MAX_PROPOSITION_LEN,
    MAX_TARGET_ACTION_LEN,
    clip_bp,
    mul_bp,
    require_bps,
    require_int,
    require_str,
    rng_draw,
)

DEFAULT_DEMO_POLICY: Dict[str, Any] = {
    "title": "周末门诊延时试行",
    "text": "周六门诊延时至 20 点，居民可线上预约，也可在服务台登记。试行四周。",
    "target_action": "完成预约",
    "proposition": "我支持周末延时门诊",
    "region": "清河区",
    "as_of": "2026-12-29",
    "initial_reach_bp": 2000,
    "doc_barrier_bp": 1500,
    "has_assistance": False,
}

REGRESSION_POLICIES: Tuple[Dict[str, Any], ...] = (
    {
        "title": "社区食堂补助申请",
        "text": "社区长者食堂推出助餐补助，居民可提交身份证件与居住证明办理补助资格申请。",
        "target_action": "完成补助申请",
        "proposition": "我支持社区食堂补助方案",
        "region": "云溪街道",
        "as_of": "2026-12-29",
    },
    {
        "title": "公交月票换领",
        "text": "下月起旧版公交月票统一换领新版电子或实体卡，可线上申领或前往指定服务窗口办理。",
        "target_action": "完成月票换领",
        "proposition": "我支持公交月票换领安排",
        "region": "明湖区",
        "as_of": "2026-12-29",
    },
)

BUILTIN_MECHANISMS: Dict[str, Dict[str, Any]] = {
    "threshold": {
        "id": "threshold",
        "name_zh": "集体行为阈值",
        "discipline_zh": "社会学",
        "source_zh": "Granovetter (1978), Threshold Models of Collective Behavior, AJS",
        "assumption_zh": "最近两轮可见且自报办理结果的不同联系人中，办成份额 q ≥ 个人阈值 τ 时提升申请门概率。",
        "boundary_zh": "只能观察联系人公开自报，不可读取隐藏办理状态；空邻域贡献为 0。",
        "channel": "apply",
        "default_params": {"w": 2000},
        "lean_def": "FisherLab.Mechanisms.thresholdDelta",
        "properties_zh": [
            "空观察集合时贡献恒为 0",
            "固定其余输入，提高个人阈值 τ 不会增加贡献",
        ],
    },
    "spiral": {
        "id": "spiral",
        "name_zh": "沉默的螺旋",
        "discipline_zh": "传播学",
        "source_zh": "Noelle-Neumann (1974), The Spiral of Silence, Journal of Communication",
        "assumption_zh": "最近两轮有明确立场的发言者各取最后一次，与自身相反的比例越高越抑制表达门概率。",
        "boundary_zh": "无可见意见或自身中立时贡献为 0；不会强迫改变私下态度。",
        "channel": "speak",
        "default_params": {"w": 2000},
        "lean_def": "FisherLab.Mechanisms.spiralDelta",
        "properties_zh": ["无可见意见或中立时贡献为 0", "反对比例升高不增加表达门概率"],
    },
    "two_step": {
        "id": "two_step",
        "name_zh": "两级传播",
        "discipline_zh": "传播学",
        "source_zh": "Katz & Lazarsfeld (1955), Personal Influence",
        "assumption_zh": "仅对由初始入度前 10% 中介转发且带合法上游收件引用的候选边提高送达门概率。",
        "boundary_zh": "直接机构投放与无上游收件引用的消息不受此机制影响。",
        "channel": "reach",
        "default_params": {"w": 2000},
        "lean_def": "FisherLab.Mechanisms.twoStepDelta",
        "properties_zh": ["无上游收件引用贡献为 0", "直接机构投放不受此项影响"],
    },
    "net_benefit": {
        "id": "net_benefit",
        "name_zh": "预期净收益门槛",
        "discipline_zh": "经济学",
        "source_zh": "简化主观预期效用比较模型（非文献实证系数）",
        "assumption_zh": "比较主观成功率 × 预期收益 与个人成本；高于成本加 w，低于成本减 w，相等为 0。",
        "boundary_zh": "与行政负担同时启用时若成本指同一负担，界面触发双重计入警告。",
        "channel": "apply",
        "default_params": {"w": 2000, "pi": 6000, "benefit": 7000, "cost": 4000},
        "lean_def": "FisherLab.Mechanisms.netBenefitDelta",
        "properties_zh": ["固定 π 与 b 时提高成本 c 不增加申请门概率"],
    },
    "loss_aversion": {
        "id": "loss_aversion",
        "name_zh": "参考点与损失厌恶",
        "discipline_zh": "行为经济学",
        "source_zh": "Kahneman & Tversky (1979), Prospect Theory, Econometrica（局部操作化）",
        "assumption_zh": "预期资源低于参考点时按权重 λ∈[10000,30000] 放大扣减。",
        "boundary_zh": "仅模拟参考依赖与损失不对称一部分；v = r 时贡献为 0。",
        "channel": "apply",
        "default_params": {"w": 2000, "value": 5000, "ref": 5000, "lambda_bp": 20000},
        "lean_def": "FisherLab.Mechanisms.lossAversionDelta",
        "properties_zh": ["v = r 时贡献恒为 0", "损失区提高 λ 不会增加贡献"],
    },
    "admin_burden": {
        "id": "admin_burden",
        "name_zh": "行政负担",
        "discipline_zh": "公共管理",
        "source_zh": "Moynihan, Herd & Harvey (2015), Administrative Burden, JPART",
        "assumption_zh": "学习、遵从、心理三类负担等权向下取整求均值，按成本敏感度扣减申请门概率。",
        "boundary_zh": "三项负担均为 0 时扣减为 0；任一负担增加不提高申请门概率。",
        "channel": "apply",
        "default_params": {
            "w": 2000,
            "learning": 3000,
            "compliance": 3000,
            "psychological": 3000,
        },
        "lean_def": "FisherLab.Mechanisms.adminBurdenDelta",
        "properties_zh": ["三项负担全 0 时贡献为 0", "任一负担增大不提高申请门概率"],
    },
}

SERVICE_DESK_HELP_AST: Dict[str, Any] = {
    "id": "service_desk_help",
    "title": "服务台帮助",
    "discipline": "公共管理（原创假设）",
    "channel": "apply",
    "params": {"boost": 1200, "cutoff": 4000},
    "expr": {
        "op": "if",
        "cond": {
            "op": "and",
            "left": {"op": "field", "name": "has_assistance"},
            "right": {
                "op": "lt",
                "left": {"op": "field", "name": "digital_access"},
                "right": {"op": "param", "name": "cutoff"},
            },
        },
        "then": {"op": "param", "name": "boost"},
        "else": {"op": "const", "value": 0},
    },
}

INVALID_FORCE_SUPPORT_AST: Dict[str, Any] = {
    "id": "force_support_80",
    "title": "将下一轮支持率直接设为 80%",
    "channel": "support_rate",  # Forbidden direct outcome write!
    "expr": {"op": "const", "value": 8000},
}

ALLOWED_EXPR_OPS = frozenset(
    {
        "const",
        "field",
        "param",
        "has",
        "ge",
        "lt",
        "and",
        "or",
        "not",
        "if",
        "mulBP",
        "min",
        "max",
        "neg",
        "boundedAdd",
    }
)
ALLOWED_OBS_FIELDS = frozenset(
    {
        "need",
        "time_access",
        "cost_sensitivity",
        "trust_bp",
        "digital_access",
        "verify_tendency",
        "expression_threshold",
        "peer_sensitivity",
        "channel_fit",
        "has_assistance",
        "has_docs",
        "is_direct_inst",
        "sender_is_broker",
        "has_upstream_receipt",
        "source_credibility",
        "isolation_sensitivity",
        "threshold_tau",
        "obs_completed_share",
        "obs_oppose_share",
    }
)
FORBIDDEN_FIELDS = frozenset(
    {
        "future_state",
        "other_private_attitude",
        "support_rate",
        "outcome_override",
        "admin_secret",
    }
)


def normalize_policy(raw: Dict[str, Any], n: int) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise bad_request("policy must be a JSON object")
    text = require_str(raw.get("text"), "policy.text", 1, MAX_POLICY_LEN)
    target_action = require_str(
        raw.get("target_action"), "policy.target_action", 1, MAX_TARGET_ACTION_LEN
    )
    prop_raw = raw.get("proposition")
    if prop_raw is None or (isinstance(prop_raw, str) and not prop_raw.strip()):
        proposition = None
    else:
        proposition = require_str(
            prop_raw, "policy.proposition", 1, MAX_PROPOSITION_LEN
        )

    region = str(raw.get("region") or "").strip()[:60]
    title = str(raw.get("title") or target_action).strip()[:80]
    as_of = str(raw.get("as_of") or "2026-12-29").strip()[:10]
    initial_reach_bp = require_bps(
        raw.get("initial_reach_bp", 2000), "policy.initial_reach_bp"
    )
    doc_barrier_bp = require_bps(
        raw.get("doc_barrier_bp", 1500), "policy.doc_barrier_bp"
    )
    default_cap = max(1, math.ceil(0.10 * n))
    capacity = require_int(
        raw.get("capacity_per_round", default_cap),
        "policy.capacity_per_round",
        0,
        max(1000, n),
    )
    has_assistance = bool(raw.get("has_assistance", False))
    channels_raw = raw.get("channels") or ["online", "desk"]
    channels = [
        str(c)
        for c in channels_raw
        if isinstance(c, str) and c in ("online", "desk", "community")
    ]
    if not channels:
        channels = ["online", "desk"]

    return {
        "title": title,
        "text": text,
        "target_action": target_action,
        "proposition": proposition,
        "region": region,
        "as_of": as_of,
        "initial_reach_bp": initial_reach_bp,
        "doc_barrier_bp": doc_barrier_bp,
        "capacity_per_round": capacity,
        "cost_bp": require_bps(raw.get("cost_bp", 0), "policy.cost_bp"),
        "has_assistance": has_assistance,
        "channels": channels,
        "materials_note": str(raw.get("materials_note") or "").strip()[:400],
    }


def initial_attitude_bp(profile: Dict[str, Any], seed: int) -> int:
    """Initial private attitude 0..10000 derived strictly from synthetic behavioral attrs."""
    base = (
        int(profile["need"])
        + int(profile["trust_bp"])
        + (BPS_MAX - int(profile["cost_sensitivity"]))
    ) // 3
    noise = (rng_draw(seed, str(profile["id"]), 0, "init_att", 0) % 1201) - 600
    return clip_bp(base + noise)


def channel_fit_bp(profile: Dict[str, Any], channels: Sequence[str]) -> int:
    pref = str(profile.get("channel_pref", "mixed"))
    if pref == "mixed":
        return 7500
    if pref in channels:
        return 8200 if pref != "online" else max(3500, int(profile["digital_access"]))
    return 3200


def base_channel_probs(obs: Dict[str, Any]) -> Dict[str, int]:
    """Exact four-channel baseline probabilities mirroring formal/FisherLab/Eval.lean."""
    reach0 = clip_bp(int(obs["channel_fit"]))
    speak0 = clip_bp(BPS_MAX - int(obs["expression_threshold"]))
    apply0 = clip_bp(
        (int(obs["need"]) + int(obs["time_access"]) + int(obs["trust_bp"])) // 3
    )
    relay0 = clip_bp((int(obs["channel_fit"]) + int(obs["peer_sensitivity"])) // 2)
    return {"reach": reach0, "speak": speak0, "apply": apply0, "relay": relay0}


def eval_mechanism_delta(
    mech_id: str, params: Dict[str, Any], obs: Dict[str, Any]
) -> Tuple[str, int]:
    """Exact integer-bps evaluation of the 6 operationalized mechanisms."""
    w = require_bps(int(params.get("w", 2000)), f"{mech_id}.w")

    if mech_id == "threshold":
        q = obs.get("obs_completed_share")
        if q is None:
            return "apply", 0
        tau = int(params.get("tau", obs.get("threshold_tau", 5000)))
        if int(q) >= tau:
            return "apply", mul_bp(w, int(obs.get("peer_sensitivity", 5000)))
        return "apply", 0

    if mech_id == "spiral":
        d = obs.get("obs_oppose_share")
        stance_dir = int(obs.get("own_stance_dir", 0))
        if d is None or stance_dir == 0:
            return "speak", 0
        iso = int(
            params.get("isolation_sensitivity", obs.get("isolation_sensitivity", 5000))
        )
        return "speak", -mul_bp(w, mul_bp(int(d), iso))

    if mech_id == "two_step":
        if bool(obs.get("is_direct_inst", False)):
            return "reach", 0
        if not bool(obs.get("sender_is_broker", False)):
            return "reach", 0
        if not bool(obs.get("has_upstream_receipt", False)):
            return "reach", 0
        cred = int(
            params.get("source_credibility", obs.get("source_credibility", 6000))
        )
        return "reach", mul_bp(w, cred)

    if mech_id == "net_benefit":
        pi = int(params.get("pi", 6000))
        ben = int(params.get("benefit", 7000))
        cost = int(params.get("cost", 4000))
        ev = mul_bp(pi, ben)
        if ev > cost:
            return "apply", w
        if ev < cost:
            return "apply", -w
        return "apply", 0

    if mech_id == "loss_aversion":
        v = int(params.get("value", 5000))
        r = int(params.get("ref", 5000))
        lam = max(10000, min(30000, int(params.get("lambda_bp", 20000))))
        g = max(v - r, 0)
        l = max(r - v, 0)
        loss_term = min(BPS_MAX, (lam * l) // BPS_MAX)
        return "apply", mul_bp(w, g) - mul_bp(w, loss_term)

    if mech_id == "admin_burden":
        bl = int(params.get("learning", 3000))
        bc = int(params.get("compliance", 3000))
        bp = int(params.get("psychological", 3000))
        b = (bl + bc + bp) // 3
        cs = int(obs.get("cost_sensitivity", 5000))
        return "apply", -mul_bp(w, mul_bp(b, cs))

    raise bad_request(f"unknown mechanism id: {mech_id!r}")


# --------------------------------------------------------------------------
# Bounded finite expression AST validator & evaluator (custom mechanisms)
# --------------------------------------------------------------------------


def validate_custom_mechanism(spec: Dict[str, Any]) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    if not isinstance(spec, dict):
        return False, ["机制定义必须是 JSON 对象。"]
    channel = spec.get("channel")
    if channel not in CHANNELS:
        errors.append(
            f"不允许写入通道 {channel!r}；仅允许 {list(CHANNELS)}（禁止直接写支持率或最终结局）。"
        )
    params = spec.get("params") or {}
    if not isinstance(params, dict) or len(params) > 12:
        errors.append("参数必须是最多 12 项的对象。")
    else:
        for k, v in params.items():
            if (
                isinstance(v, bool)
                or not isinstance(v, int)
                or v < -BPS_MAX
                or v > BPS_MAX
            ):
                errors.append(f"参数 {k!r} 必须为 [-10000, 10000] 整数。")

    expr = spec.get("expr")
    if not isinstance(expr, dict):
        errors.append("缺少 expr 表达式树。")
        return False, errors

    node_count = 0

    def _walk(node: Any, depth: int) -> str:
        nonlocal node_count
        node_count += 1
        if node_count > 64:
            errors.append("表达式节点数超过上限 64。")
            return "int"
        if depth > 8:
            errors.append("表达式深度超过上限 8。")
            return "int"
        if not isinstance(node, dict):
            errors.append("表达式节点必须是对象。")
            return "int"
        op = node.get("op")
        if op not in ALLOWED_EXPR_OPS:
            errors.append(f"不支持的运算 {op!r}。")
            return "int"
        if op == "const":
            val = node.get("value")
            if isinstance(val, bool) and val in (True, False):
                return "bool"
            if isinstance(val, int) and -BPS_MAX <= val <= BPS_MAX:
                return "int"
            errors.append(f"const 值越界或类型非法：{val!r}")
            return "int"
        if op == "field":
            fname = str(node.get("name", ""))
            if fname in FORBIDDEN_FIELDS or fname not in ALLOWED_OBS_FIELDS:
                errors.append(f"禁止读取字段 {fname!r}（可能涉及未来或私有他人状态）。")
            return (
                "bool"
                if fname
                in (
                    "has_assistance",
                    "has_docs",
                    "is_direct_inst",
                    "sender_is_broker",
                    "has_upstream_receipt",
                )
                else "int"
            )
        if op == "param":
            pname = str(node.get("name", ""))
            if pname not in params:
                errors.append(f"未声明参数 {pname!r}。")
            return "int"
        if op == "has":
            fname = str(node.get("name", ""))
            if fname not in ALLOWED_OBS_FIELDS:
                errors.append(f"has 字段非法：{fname!r}")
            return "bool"
        if op in ("ge", "lt"):
            if (
                _walk(node.get("left"), depth + 1) != "int"
                or _walk(node.get("right"), depth + 1) != "int"
            ):
                errors.append("比较和算术只接受分点。")
            return "bool"
        if op in ("and", "or"):
            lt = _walk(node.get("left"), depth + 1)
            rt = _walk(node.get("right"), depth + 1)
            if lt != "bool" or rt != "bool":
                errors.append(f"{op} 需要布尔操作数。")
            return "bool"
        if op == "not":
            t = _walk(node.get("arg"), depth + 1)
            if t != "bool":
                errors.append("not 需要布尔操作数。")
            return "bool"
        if op == "if":
            ct = _walk(node.get("cond"), depth + 1)
            if ct != "bool":
                errors.append("if 条件必须为布尔型。")
            tt = _walk(node.get("then"), depth + 1)
            et = _walk(node.get("else"), depth + 1)
            if tt != et:
                errors.append("if 两分支类型必须一致。")
            return tt
        if op in ("mulBP", "min", "max", "boundedAdd"):
            if (
                _walk(node.get("left"), depth + 1) != "int"
                or _walk(node.get("right"), depth + 1) != "int"
            ):
                errors.append("比较和算术只接受分点。")
            return "int"
        if op == "neg":
            if _walk(node.get("arg"), depth + 1) != "int":
                errors.append("负号需要分点。")
            return "int"
        return "int"

    out_t = _walk(expr, 1)

    def optional(node, checked):
        if (
            node.get("op") == "field"
            and node.get("name")
            in {"obs_completed_share", "obs_oppose_share"} - checked
        ):
            errors.append("缺失观察量需要先判定 has。")
        for name, part in node.items():
            if isinstance(part, dict):
                cond = node.get("cond", {})
                optional(
                    part,
                    checked
                    | (
                        {cond["name"]}
                        if name == "then" and cond.get("op") == "has"
                        else set()
                    ),
                )

    if not errors:
        optional(expr, set())
    if out_t != "int":
        errors.append("机制根节点必须输出整数分点增量（Int），不能是布尔型。")
    return len(errors) == 0, errors


def eval_custom_expr(
    expr: Dict[str, Any], params: Dict[str, Any], obs: Dict[str, Any]
) -> Any:
    op = expr["op"]
    if op == "const":
        return expr["value"]
    if op == "field":
        val = obs.get(expr["name"])
        return 0 if val is None else val
    if op == "param":
        return int(params[expr["name"]])
    if op == "has":
        return obs.get(expr["name"]) is not None
    if op == "ge":
        return int(eval_custom_expr(expr["left"], params, obs)) >= int(
            eval_custom_expr(expr["right"], params, obs)
        )
    if op == "lt":
        return int(eval_custom_expr(expr["left"], params, obs)) < int(
            eval_custom_expr(expr["right"], params, obs)
        )
    if op == "and":
        return bool(eval_custom_expr(expr["left"], params, obs)) and bool(
            eval_custom_expr(expr["right"], params, obs)
        )
    if op == "or":
        return bool(eval_custom_expr(expr["left"], params, obs)) or bool(
            eval_custom_expr(expr["right"], params, obs)
        )
    if op == "not":
        return not bool(eval_custom_expr(expr["arg"], params, obs))
    if op == "if":
        return eval_custom_expr(
            expr["then"]
            if eval_custom_expr(expr["cond"], params, obs)
            else expr["else"],
            params,
            obs,
        )
    if op == "mulBP":
        a = int(eval_custom_expr(expr["left"], params, obs))
        b = int(eval_custom_expr(expr["right"], params, obs))
        neg = (a < 0) ^ (b < 0)
        mag = mul_bp(abs(a), abs(b))
        return -mag if neg else mag
    if op == "min":
        return min(
            int(eval_custom_expr(expr["left"], params, obs)),
            int(eval_custom_expr(expr["right"], params, obs)),
        )
    if op == "max":
        return max(
            int(eval_custom_expr(expr["left"], params, obs)),
            int(eval_custom_expr(expr["right"], params, obs)),
        )
    if op == "neg":
        return -int(eval_custom_expr(expr["arg"], params, obs))
    if op == "boundedAdd":
        s = int(eval_custom_expr(expr["left"], params, obs)) + int(
            eval_custom_expr(expr["right"], params, obs)
        )
        return max(-BPS_MAX, min(BPS_MAX, s))
    raise ValueError(f"unsupported expr op {op}")


def validate_mechanism_plan(
    plan: Sequence[Dict[str, Any]],
) -> Tuple[bool, List[str], List[str]]:
    """Validate up to 6 active mechanism cards: no duplicate IDs, legal channels, double-count warnings."""
    errors: List[str] = []
    warnings: List[str] = []
    if len(plan) > 6:
        errors.append("单次组合最多启用 6 张机制卡。")
    seen_ids: set = set()
    active_ids: set = set()
    for card in plan:
        mid = str(card.get("id", ""))
        if not mid:
            errors.append("机制卡缺少 id。")
            continue
        if mid in seen_ids:
            errors.append(f"重复机制 ID：{mid}。")
        seen_ids.add(mid)
        if not card.get("enabled", True):
            continue
        active_ids.add(mid)
        if mid in BUILTIN_MECHANISMS:
            if mid == "zealot" and (
                card.get("params", {}).get("against", 0) not in (0, 1)
                or set(card.get("params", {})) - {"share", "against"}
            ):
                errors.append("坚定者方向仅限 0 或 1")
            if (
                "expr" in card
                or card.get("channel", BUILTIN_MECHANISMS[mid]["channel"])
                != BUILTIN_MECHANISMS[mid]["channel"]
            ):
                errors.append("预设机制写入通道冲突")
            allowed = (
                {"w"}
                | set(BUILTIN_MECHANISMS[mid]["default_params"])
                | {
                    "threshold": {"tau"},
                    "spiral": {"isolation_sensitivity"},
                    "two_step": {"source_credibility"},
                }.get(mid, set())
            )
            for k, v in card.get("params", {}).items():
                if (
                    k not in allowed
                    or type(v) != int
                    or not (
                        (10000 <= v <= 30000) if k == "lambda_bp" else (0 <= v <= 10000)
                    )
                ):
                    errors.append("机制参数超出定义域 " + k)
            continue
        ok, errs = validate_custom_mechanism(card)
        if not ok:
            errors.extend(f"[{mid}] {e}" for e in errs)
    if "net_benefit" in active_ids and "admin_burden" in active_ids:
        warnings.append(
            "净收益门槛与行政负担同时启用：请确认两者成本未双重计入同一办理障碍。"
        )
    return len(errors) == 0, errors, warnings


BUILTIN_MECHANISMS.update(
    polarization=dict(
        id="polarization",
        name_zh="群体极化",
        discipline_zh="社会心理学",
        source_zh="Moscovici & Zavalloni (1969), The Group as a Polarizer of Attitudes",
        assumption_zh="收到同向论据后，按信任、同向份额与强度增加原有立场幅度，交叉接触稀释增量。",
        boundary_zh="无同向接触、中立或零权重时增量为零。群体可能缓和。",
        channel="private",
        default_params={"w": 3000},
        lean_def="FisherLab.Private.influence",
        properties_zh=["私态不超出 0–10000", "中立不产生强化"],
    ),
    zealot=dict(
        id="zealot",
        name_zh="坚定少数派",
        discipline_zh="社会动力学",
        source_zh="Mobilia (2003), Does a Single Zealot Affect an Infinite Group of Voters?",
        assumption_zh="按冻结种子指定固定立场者，初值支持 8500 或反对 1500，不强制表达。",
        boundary_zh="比例为零即无固定者，不假设临界比例。",
        channel="private",
        default_params={"share": 1000, "against": 0},
        lean_def="FisherLab.Private.fixed_invariant",
        properties_zh=["跨轮私人立场不变", "传播仍需实际收件"],
    ),
)
