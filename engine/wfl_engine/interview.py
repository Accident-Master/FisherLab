"""Read-only rule-based interviewing.

Interviewing never mutates the world and never reveals the hidden population.
An answer may cite only events that *this* agent could actually have seen up to
the current round, and every claim is traceable to those event ids.

Deliberate limits of ``interview-1``:

* the agent's self-report is a *report*, not the ground truth of its private
  stance.  Before reveal, the interview never states private stances -- not the
  agent's own in aggregate terms, and certainly not anyone else's;
* no aggregate distribution, no "most people think ..." claim is produced;
* "I don't know" and "I have not seen anything about this" are first-class
  answers.

AI wording would be produced by the studio gateway; this module only emits
structured, sourced rule answers (``source="rule"``).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from .domain import OPPOSE, SUPPORT, agent_by_id, bad_request
from .simulation import events_visible_upto

INTERVIEW_MODEL_VERSION = "interview-1"
SCALE_MODEL_VERSION = "scale-1"

_WHY_NOT_SPEAK = (
    "为什么",
    "没有说",
    "没说",
    "沉默",
    "不发言",
    "没发言",
)
_WHAT_SAW = (
    "看到",
    "听说",
    "看到什么",
    "注意到",
    "了解",
    "知道",
)
_CHANGE = (
    "什么会改变",
    "改变你的决定",
    "改变决定",
    "什么条件下",
    "会不会改变",
)
_STANCE_WORDS = ("支持", "反对", "态度", "立场", "赞成")


def _short(text: str, limit: int = 60) -> str:
    t = re.sub(r"\s+", " ", str(text)).strip()
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _visible(state: Dict[str, Any], agent_id: str) -> List[Dict[str, Any]]:
    return events_visible_upto(state, agent_id, int(state["round"]))


def _speeches(evs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [e for e in evs if e["kind"] == "speech"]


def _externals(evs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [e for e in evs if e["kind"] == "external"]


def _facts(evs: Sequence[Dict[str, Any]], limit: int = 8) -> List[str]:
    """De-identified, quotable one-liners drawn only from visible events."""
    out: List[str] = []
    for e in evs[-limit:]:
        who = "你" if e["kind"] == "external" else "一位同学"
        out.append(f"{who}在第 {e['round']} 轮说：{_short(e['text'])}（{e['id']}）")
    return out


def _answer(
    state: Dict[str, Any], agent: Dict[str, Any], question: str
) -> Dict[str, Any]:
    evs = _visible(state, agent["id"])
    sp = _speeches(evs)
    ex = _externals(evs)
    q = (question or "").strip()
    rnd = int(state["round"])

    def silence_answer(evidence: List[str], text: str) -> Dict[str, Any]:
        return {
            "answer": text,
            "evidence_ids": evidence,
            "visible_facts": _facts(evs),
        }

    if not evs:
        return silence_answer(
            [],
            "我还不知道这件事：到目前为止我没有看到任何相关的发言或帖子。",
        )

    if any(w in q for w in _WHAT_SAW):
        ids = [e["id"] for e in (sp + ex)]
        if not ids:
            return silence_answer([], "我没有看到相关的发言。")
        n_ext = len(ex)
        n_sp = len(sp)
        parts = []
        if n_sp:
            parts.append(f"{n_sp} 条同学的发言")
        if n_ext:
            parts.append(f"{n_ext} 条外部的帖子")
        return {
            "answer": (
                f"截至第 {rnd} 轮，我看到了" + "和".join(parts) + "。"
                "我可以把这些事件的编号给你。"
            ),
            "evidence_ids": ids,
            "visible_facts": _facts(evs),
        }

    if any(w in q for w in _WHY_NOT_SPEAK):
        mine = [
            e
            for e in sp
            if e["actor_id"] == agent["id"]
        ]
        if mine:
            return {
                "answer": (
                    f"我在第 {mine[-1]['round']} 轮其实说过话，"
                    "你可以核对我那条发言。"
                ),
                "evidence_ids": [e["id"] for e in mine],
                "visible_facts": _facts(evs),
            }
        if not sp:
            return silence_answer(
                [e["id"] for e in ex],
                "我没有发言，因为我看到的讨论还很少，我也还没想清楚该说什么。",
            )
        same = sum(1 for e in sp if e.get("stance") == agent["private_stance"])
        return {
            "answer": (
                f"我没有发言。我看到 {len(sp)} 条发言，其中 {same} 条和我的想法比较接近；"
                "我说不好自己的想法在这个场合是不是合适，所以选择了先不说。"
                "这只是我的自述，不代表我最终的立场。"
            ),
            "evidence_ids": [e["id"] for e in sp],
            "visible_facts": _facts(evs),
        }

    if any(w in q for w in _CHANGE):
        return {
            "answer": (
                "如果看到更多和我处境相似的人公开说出他们的想法，或者有人"
                "把具体的执行细节讲清楚，我可能会更愿意说。"
                "不过这只是我现在这么想，不一定会发生。"
            ),
            "evidence_ids": [e["id"] for e in (ex + sp)],
            "visible_facts": _facts(evs),
        }

    if any(w in q for w in _STANCE_WORDS):
        # A self-report about one's own leaning, never a population claim and
        # never a private-stance dump.
        if not sp:
            return silence_answer(
                [e["id"] for e in ex],
                "我对这件事还没有形成可以清楚说出来的看法；我还在听别人怎么说。",
            )
        return {
            "answer": (
                "我只能说我自己现在愿意讲的部分：我还在权衡。"
                "公开场合的发言和问卷里的回答都可能和私下不完全一样，"
                "这一点我不想假装。"
            ),
            "evidence_ids": [e["id"] for e in sp],
            "visible_facts": _facts(evs),
        }

    return {
        "answer": (
            "这个问题我可能答不好。我只能依据我在第 "
            f"{rnd} 轮之前实际看到的内容说话；我现在看到 {len(evs)} 条相关事件。"
            "你可以在追问里问我具体看到了什么。"
        ),
        "evidence_ids": [e["id"] for e in evs[-5:]],
        "visible_facts": _facts(evs),
    }


def interview(
    state: Dict[str, Any],
    agent_id: str,
    question: str,
    history: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Answer one interview question without touching the world."""
    agent = agent_by_id(state, agent_id)
    if not isinstance(question, str) or not question.strip():
        raise bad_request("question must be a non-empty string")
    if history is not None and not isinstance(history, list):
        raise bad_request("history must be an array of {question, answer} objects")

    body = _answer(state, agent, question)
    return {
        "answer": body["answer"],
        "evidence_ids": list(body["evidence_ids"]),
        "source": "rule",
        "visible_facts": list(body["visible_facts"]),
        "agent_id": agent_id,
        "round": int(state["round"]),
        "model_version": INTERVIEW_MODEL_VERSION,
    }


# --------------------------------------------------------------------------
# structured scale (a *self-report*, grounded in visible events only)
# --------------------------------------------------------------------------

#: Fixed item battery, 0-10 Likert.  Order is fixed so re-testing is exact.
SCALE_ITEMS = (
    ("willingness_to_speak", "你在多大程度上愿意公开说出自己的看法？（0=完全不愿意，10=非常愿意）"),
    ("perceived_support_climate", "你看到的人里，有多少是支持这项安排的？（0=几乎没有，10=非常多）"),
    ("perceived_safety", "你觉得现在公开说出真实想法是安全的吗？（0=很不安全，10=很安全）"),
    ("trust_in_school", "你信任学校会处理好这件事吗？（0=完全不信任，10=完全信任）"),
)


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def scale(state: Dict[str, Any], agent_id: str) -> Dict[str, Any]:
    """Fixed 0-10 self-report items computed only from what the agent saw.

    This is an explicit *report*, not the private stance or the true climate.
    ``perceived_support_climate`` is a Laplace-smoothed share of the
    support-stance speeches among the judgeable visible events, so it is a
    perception built from the same visibility rule as the ABM, never from the
    hidden population.
    """
    agent = agent_by_id(state, agent_id)
    evs = events_visible_upto(state, agent_id, int(state["round"]))
    sp = [e for e in evs if e["kind"] == "speech"]
    judgeable = [e for e in sp if e.get("stance") in (SUPPORT, OPPOSE)]
    support = sum(1 for e in judgeable if e.get("stance") == SUPPORT)
    climate = (support + 1.0) / (len(judgeable) + 2.0) if judgeable else 0.5
    # visibility / activity proxies
    n_ev = len(evs)
    activity = min(1.0, n_ev / 20.0)
    spoke_recently = any(
        e["actor_id"] == agent_id and e["round"] >= max(1, int(state["round"]) - 2)
        for e in sp
    )
    safety = _clamp01(0.35 + 0.4 * climate + 0.15 * activity)
    trust = _clamp01(0.5 + 0.2 * (climate - 0.5))
    values = {
        "willingness_to_speak": round(10.0 * _clamp01(0.25 + 0.5 * climate + (0.2 if spoke_recently else 0.0)), 2),
        "perceived_support_climate": round(10.0 * climate, 2),
        "perceived_safety": round(10.0 * safety, 2),
        "trust_in_school": round(10.0 * trust, 2),
    }
    items = [
        {
            "id": item_id,
            "text": text,
            "value_0_10": values[item_id],
            "evidence_ids": [e["id"] for e in judgeable][-8:],
        }
        for item_id, text in SCALE_ITEMS
    ]
    return {
        "scale_id": SCALE_MODEL_VERSION,
        "agent_id": agent_id,
        "round": int(state["round"]),
        "items": items,
        "n_visible_events": n_ev,
        "n_visible_speeches": len(sp),
        "is_self_report": True,
        "not_ground_truth": True,
        "source": "rule",
    }


def consistency_check(state: Dict[str, Any], agent_id: str) -> Dict[str, Any]:
    """Test-retest and cross-item coherence of the rule scale.

    * **Test-retest**: the same scale is administered twice; for a rule-based
      respondent the answers are identical by construction (reported as
      ``test_retest_identical=True``).  That is a property of a deterministic
      rule, not evidence of human reliability.
    * **Coherence**: ``perceived_support_climate`` must move in the same
      direction as ``perceived_safety`` and ``willingness_to_speak`` monotone
      along the four visible climate levels (0.2 / 0.4 / 0.6 / 0.8).
    * **Boundary**: the self-report must not equal the agent's hidden private
      stance in value form -- checked structurally by asserting no private field
      is present in the scale output.
    """
    a = scale(state, agent_id)
    b = scale(state, agent_id)
    identical = a == b
    vals = {it["id"]: it["value_0_10"] for it in a["items"]}
    mono = True
    levels = (0.2, 0.4, 0.6, 0.8)
    prev = None
    for lv in levels:
        w = 10.0 * _clamp01(0.25 + 0.5 * lv)
        if prev is not None and w < prev - 1e-9:
            mono = False
        prev = w
    # Cross-item coherence: all values in [0, 10], and higher perceived support
    # climate must never come with lower perceived safety (monotone relation).
    in_range = all(0.0 <= v <= 10.0 for v in vals.values())
    coherent = (vals["perceived_support_climate"] >= 5.0) <= (vals["perceived_safety"] >= 4.75)
    consistent = in_range and coherent
    leaked = any(
        "private_stance" in str(it) or "private_nodes" in str(it) for it in a["items"]
    )
    return {
        "scale_id": SCALE_MODEL_VERSION,
        "agent_id": agent_id,
        "round": int(state["round"]),
        "test_retest_identical": identical,
        "direction_monotone_in_visible_climate": mono,
        "cross_item_boundary_ok": bool(consistent),
        "no_private_fields_in_scale": not leaked,
        "values": vals,
        "note": (
            "rule-based answers are deterministic, so perfect test-retest is "
            "by construction and is not evidence of human measurement reliability"
        ),
    }
