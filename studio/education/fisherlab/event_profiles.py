"""Event archetypes, editable salience profiles, and transparent teaching presets (V3.4.1)."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

from .commands import FisherLabError

EVENT_ARCHETYPES: Dict[str, Dict[str, Any]] = {
    "crisis": {
        "id": "crisis",
        "name_zh": "突发安全 / 危机事件",
        "desc_zh": "高显著性、高紧迫度、快速扩散与避险/核实驱动，默认无文书门槛与无排队硬卡。",
        "salience_bp": 9000,
        "reach_boost_bp": 3200,
        "speak_boost_bp": 2800,
        "relay_boost_bp": 3500,
        "action_boost_bp": 3000,
        "touch_boost_bp": 3200,
        "happiness_shock_bp": -850,
        "default_initial_reach_bp": 5000,
        "default_doc_barrier_bp": 0,
        "capacity_mode": "uncapped",
        "suggested_scene": "mixed",
        "action_verb_zh": "避险、核实、提醒亲友或上报",
        "action_hint_zh": "本次为突发安全/公共危机事件。你的行动可以是避险、核实官方消息、提醒亲友、准备应急物资或向社区上报；如确无需求也可暂缓或沉默。",
        "keywords": (
            "爆炸", "火灾", "失火", "起火", "地震", "洪水", "暴雨", "台风",
            "泄漏", "污染", "中毒", "停电", "停水", "塌方", "事故", "伤亡",
            "疫情", "传染", "危机", "紧急", "预警", "抢险", "疏散", "封控",
            "坍塌", "燃气", "毒气", "海啸", "山火",
        ),
    },
    "controversy": {
        "id": "controversy",
        "name_zh": "公共争议 / 热点舆论",
        "desc_zh": "中高显著性、强表达与转发动力，适合观察观点分化、公开 vs 私态差异与两级传播。",
        "salience_bp": 7200,
        "reach_boost_bp": 1800,
        "speak_boost_bp": 2600,
        "relay_boost_bp": 2200,
        "action_boost_bp": 800,
        "touch_boost_bp": 1800,
        "happiness_shock_bp": -220,
        "default_initial_reach_bp": 3500,
        "default_doc_barrier_bp": 0,
        "capacity_mode": "uncapped",
        "suggested_scene": "opinion",
        "action_verb_zh": "表态、反驳、求证或转发讨论",
        "action_hint_zh": "本次为公共争议/热点讨论事件。你可以结合自身处境直接表态、附议、质疑反驳、转发讨论或保持沉默。",
        "keywords": (
            "涨价", "收费", "罚款", "裁员", "降薪", "争议", "抗议", "投诉",
            "改革", "取消", "禁令", "限行", "宵禁", "拆迁", "停车费", "学费",
            "舆论", "热搜", "冲突", "举报", "风波", "谣言", "反转", "质疑",
        ),
    },
    "service": {
        "id": "service",
        "name_zh": "公共服务 / 便民政策",
        "desc_zh": "中等显著性，按个人需求、时间便利、成本与门槛分化，展现行动漏斗与受阻体验。",
        "salience_bp": 4500,
        "reach_boost_bp": 0,
        "speak_boost_bp": 0,
        "relay_boost_bp": 0,
        "action_boost_bp": 0,
        "touch_boost_bp": 400,
        "happiness_shock_bp": 120,
        "default_initial_reach_bp": 2500,
        "default_doc_barrier_bp": 1200,
        "capacity_mode": "ratio_20",
        "suggested_scene": "mixed",
        "action_verb_zh": "参与行动、咨询核实或暂缓观望",
        "action_hint_zh": "本次为日常公共服务/便民安排。请结合个人实际需求、时间与费用考量，决定立即行动、咨询核实、暂缓观望或沉默。",
        "keywords": (
            "月票", "公交", "门诊", "图书馆", "补贴", "补助", "预约", "换领",
            "食堂", "优惠", "开放时间", "医保", "养老", "托育", "免费", "福利",
            "申领", "窗口", "便民", "试点", "延时",
        ),
    },
    "low_salience": {
        "id": "low_salience",
        "name_zh": "低关注 / 常规通知",
        "desc_zh": "低显著性、弱传播动力，用于保留自然沉默、低变异或无显著变化作为合法对照结论。",
        "salience_bp": 1800,
        "reach_boost_bp": -1500,
        "speak_boost_bp": -1500,
        "relay_boost_bp": -1800,
        "action_boost_bp": -1200,
        "touch_boost_bp": -1200,
        "happiness_shock_bp": 0,
        "default_initial_reach_bp": 1500,
        "default_doc_barrier_bp": 1500,
        "capacity_mode": "ratio_10",
        "suggested_scene": "mixed",
        "action_verb_zh": "按需留意、忽视或简短回应",
        "action_hint_zh": "本次为一般性日常通知，多数居民平时并不特别关注。你可以自然忽视保持沉默，也可以简短回应或按需行动。",
        "keywords": (
            "维护通知", "常规提醒", "设备检修", "征集意见", "年检", "系统升级",
            "例行检查", "停机维护", "提示",
        ),
    },
}

TEACHING_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "explosion_crisis",
        "label_zh": "突发安全事件",
        "subtitle_zh": "高显著性 · 快速级联与避险行动",
        "title": "园区储罐爆炸预警",
        "text": "某虚拟工业园区夜间发生储罐爆炸事故，官方通报正在排查原因与波及范围，提醒周边居民保持警惕、核实权威信息并酌情避险与储备日常物资。",
        "target_action": "避险与核实",
        "rounds": 8,
        "at": 3,
        "event_archetype": "crisis",
        "network_regime": "community",
        "community_profile": "heterogeneous",
        "scene": "mixed",
        "reach": 50,
        "cap": "",
        "mix_preset": "abm",
        "note_zh": "透明教学预设：高显著性与低行动门槛，便于观察突发消息如何跨圈扩散并引起幸福感与行动率变化。",
    },
    {
        "id": "bus_pass_service",
        "label_zh": "公交月票政策",
        "subtitle_zh": "圈层异质性 · 收益分化与行动漏斗",
        "title": "公交月票制度改革",
        "text": "某市拟推行新版公交月票制度，每月支付100元即可不限次数乘坐市内公交，支持线上申领与社区服务台办理，符合条件居民可按需办理。",
        "target_action": "办理月票",
        "rounds": 10,
        "at": 3,
        "event_archetype": "service",
        "network_regime": "community",
        "community_profile": "heterogeneous",
        "scene": "mixed",
        "reach": 25,
        "cap": "",
        "mix_preset": "abm",
        "note_zh": "透明教学预设：不同圈层具有不同的通勤需求与数字便利先验，便于观察「已知晓 → 行动中 → 已行动 / 行动受阻」分化。",
    },
    {
        "id": "heated_debate",
        "label_zh": "热点争议讨论",
        "subtitle_zh": "社媒 BA · 立场与表达分化",
        "title": "社区停车费上调争议",
        "text": "某街道拟将老旧小区晚间固定车位月租由150元上调至300元，并计划把收入用于增设充电桩与夜间照明，居民对此展开激烈讨论。",
        "target_action": "参与讨论",
        "rounds": 8,
        "at": 3,
        "event_archetype": "controversy",
        "network_regime": "social_media",
        "community_profile": "heterogeneous",
        "scene": "opinion",
        "reach": 35,
        "cap": "",
        "mix_preset": "abm",
        "note_zh": "透明教学预设：纯舆论争议场景（不强制开启沉默的螺旋机制；如需做机制对照可前往导演系统自行开启）。",
    },
    {
        "id": "quiet_notice_null",
        "label_zh": "低关注零对照",
        "subtitle_zh": "教学反例 · 弱扩散与无显著结果",
        "title": "常规设备维护提醒",
        "text": "物业发布例行提示：下周三凌晨两点至四点对楼宇弱电箱进行常规设备检修，期间部分非关键指示灯可能短暂闪烁，居民一般无需特别操作。",
        "target_action": "留意检修",
        "rounds": 8,
        "at": 3,
        "event_archetype": "low_salience",
        "network_regime": "community",
        "community_profile": "homogeneous",
        "scene": "mixed",
        "reach": 15,
        "cap": "",
        "mix_preset": "abm",
        "note_zh": "透明教学反例：低显著性通知可能出现大面积沉默、低变异或无法识别 DID——不显著与无效应本身就是合法的科研结果。",
    },
]

BOOST_FIELDS = (
    "salience_bp",
    "reach_boost_bp",
    "speak_boost_bp",
    "relay_boost_bp",
    "action_boost_bp",
    "touch_boost_bp",
    "happiness_shock_bp",
)


def _int_in(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
        raise FisherLabError("INVALID_INPUT", f"{name} 必须是 [{lo}, {hi}] 的整数。")
    return val


def infer_event_archetype(title: str = "", text: str = "", target_action: str = "") -> str:
    blob = f"{title} {text} {target_action}"
    for key in ("crisis", "controversy", "low_salience", "service"):
        if any(kw in blob for kw in EVENT_ARCHETYPES[key]["keywords"]):
            return key
    return "service"


def infer_event_profile(title: str = "", text: str = "", target_action: str = "") -> Dict[str, Any]:
    arch_id = infer_event_archetype(title, text, target_action)
    return public_archetype(EVENT_ARCHETYPES[arch_id])


def public_archetype(arch: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in arch.items() if k != "keywords"}


def normalize_event_profile(
    raw: Any,
    *,
    title: str = "",
    text: str = "",
    target_action: str = "",
) -> Dict[str, Any]:
    if raw is None or raw == "":
        arch_id = infer_event_archetype(title, text, target_action)
        base = public_archetype(EVENT_ARCHETYPES[arch_id])
        base["inferred"] = True
        return base
    if isinstance(raw, str):
        if raw not in EVENT_ARCHETYPES:
            raise FisherLabError("INVALID_INPUT", f"未知事件画像：{raw}")
        base = public_archetype(EVENT_ARCHETYPES[raw])
        base["inferred"] = False
        return base
    if not isinstance(raw, dict):
        raise FisherLabError("INVALID_INPUT", "event_profile 必须是字符串或对象。")
    arch_id = raw.get("id") or infer_event_archetype(title, text, target_action)
    if arch_id not in EVENT_ARCHETYPES:
        raise FisherLabError("INVALID_INPUT", f"未知事件画像：{arch_id}")
    base = public_archetype(EVENT_ARCHETYPES[arch_id])
    base["inferred"] = bool(raw.get("inferred", False))
    for field in BOOST_FIELDS:
        if field in raw and raw[field] is not None:
            lo, hi = (0, 10000) if field == "salience_bp" else (-6000, 6000)
            base[field] = _int_in(raw[field], f"event_profile.{field}", lo, hi)
    if raw.get("default_initial_reach_bp") is not None:
        base["default_initial_reach_bp"] = _int_in(
            raw["default_initial_reach_bp"], "event_profile.default_initial_reach_bp", 0, 10000
        )
    if raw.get("default_doc_barrier_bp") is not None:
        base["default_doc_barrier_bp"] = _int_in(
            raw["default_doc_barrier_bp"], "event_profile.default_doc_barrier_bp", 0, 10000
        )
    if raw.get("capacity_mode") in ("uncapped", "ratio_20", "ratio_10"):
        base["capacity_mode"] = raw["capacity_mode"]
    if raw.get("suggested_scene") in ("mixed", "opinion", "service"):
        base["suggested_scene"] = raw["suggested_scene"]
    if isinstance(raw.get("action_hint_zh"), str) and raw["action_hint_zh"].strip():
        base["action_hint_zh"] = raw["action_hint_zh"].strip()[:240]
    if isinstance(raw.get("action_verb_zh"), str) and raw["action_verb_zh"].strip():
        base["action_verb_zh"] = raw["action_verb_zh"].strip()[:60]
    return base


def default_capacity_for_profile(profile: Dict[str, Any], n: int) -> int:
    mode = profile.get("capacity_mode", "ratio_10")
    if mode == "uncapped":
        return int(n)
    if mode == "ratio_20":
        return max(2, math.ceil(0.20 * n)) if n >= 2 else int(n)
    return max(1, math.ceil(0.10 * n))


def catalog_for_ui() -> Dict[str, Any]:
    return {
        "event_profiles": {k: public_archetype(v) for k, v in EVENT_ARCHETYPES.items()},
        "teaching_presets": list(TEACHING_PRESETS),
    }
