"""Receipt-isolated SQLite + NumPy Hybrid RAG memory & dual-layer reflection.

Key guarantees:
- Strict isolation by `(experiment_id, branch_id, person_id, round <= cutoff_round)`
  with lineage resolution BEFORE scoring (zero future-round or sibling leakage).
- Physically separated from researcher policy docs (`fl_rag_sources`).
- Dual-layer cognitive flow:
  1. Simulation rounds: lightweight first-person `long_reflection` note stored
     alongside raw `short_receipt` and `own_action` docs and locally embedded.
  2. Deep interviews: hybrid vector + bigram + recency + importance + intent RAG
     retrieval feeds a dedicated `reflect()` step before speaking naturally.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any, Iterable, Sequence

import numpy as np

from wfl_engine.fisherlab.memory import bigram_similarity

from .commands import now_iso, payload_digest
from .embedder import LocalOnnxEmbedder, get_default_embedder
from .queries import lineage

_DOC_IMPORTANCE = {
    "long_reflection": 0.90,
    "live_interview": 0.95,
    "own_action": 0.80,
    "short_receipt": 0.60,
}

_JARGON_CLEAN_RE = re.compile(
    r"第\s*\d+\s*轮[的时里]?|轮次|真实性确定|持(?:反对|支持|中立)态度|并非把通告当成传言|未获知"
)
_NON_PERSON_LABEL_RE = re.compile(
    r"补充说明|申请登记|系统|窗口|官方|通告|政策|资料|机构|通知|公告|社区广播|广播|我的内心想法|我自己"
)


def _format_source_mention(when: str, label: str) -> str:
    lbl = str(label or "").strip()
    if not lbl or lbl == "系统":
        return f"{when}收到一条消息"
    if _NON_PERSON_LABEL_RE.search(lbl):
        return f"{when}看过「{lbl}」的提示"
    return f"{when}听{lbl}提起过"


def relative_time_label(doc_round: int, cutoff_round: int) -> str:
    """Convert round delta to natural spoken Chinese time cue (no raw round number)."""
    gap = max(0, int(cutoff_round) - int(doc_round))
    if gap == 0:
        return "就在刚才"
    if gap == 1:
        return "前不久"
    if gap <= 3:
        return "这两天"
    if gap <= 6:
        return "前阵子"
    return "早先"


def clean_memory_text(text: str) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s[:280]


def _pick_variant(seed_key: str, options: Sequence[str]) -> str:
    h = int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest()[:8], 16)
    return options[h % len(options)]


def detect_query_intent(query: str) -> str:
    q = str(query or "")
    if re.search(r"为什么.{0,8}(传播|转告|转发|扩散|告诉|说给|这么多人)|向周边|到处说", q):
        return "why_spread"
    if re.search(r"最早|怎么知道|怎么听说|从哪|谁告诉|什么时候知道", q):
        return "first_reach"
    if re.search(r"官方|谁发|谣言|传言|真的假|真假|官宣|正式", q):
        return "source_check"
    if re.search(r"怎么看|什么想法|态度|立场|支持|反对|觉得|感受|顾虑|担心", q):
        return "stance_thought"
    if re.search(r"办了没|行动了吗|为什么没办|卡在|受阻|申请|进度|办理", q):
        return "action_status"
    if re.search(r"说过|说了|发言|原话|沉默|聊过|交流", q):
        return "own_speech"
    if re.search(r"什么变化|怎么才|怎样才|条件|影响你", q):
        return "what_changes"
    return "general"


def make_voice_card(profile: dict[str, Any], state: dict[str, Any], question: str) -> dict[str, Any]:
    """Generate a subtle persona speaking style without repeating rigid profile tags."""
    expr = int(profile.get("expression_threshold", 5000))
    verify = int(profile.get("verify_tendency", 5000))
    peer = int(profile.get("peer_sensitivity", 5000))
    cost = int(profile.get("cost_sensitivity", 5000))
    dig = int(profile.get("digital_access", 5000))
    time_acc = int(profile.get("time_access", 5000))
    act_pref = str(profile.get("action_pref", "wait_and_see"))

    if expr < 3500:
        tone = "说话直爽接地气，想到什么说什么，不绕弯子"
    elif expr >= 6800:
        tone = "平时话不算多，措辞偏稳重谨慎，句短实在"
    elif peer >= 6500:
        tone = "热心随和，爱拿身边街坊的反应做参照，有点拉家常的感觉"
    elif verify >= 6500:
        tone = "做事爱琢磨细节，喜欢先问明白、算清楚再下结论"
    else:
        tone = "普通社区邻居口吻，平实自然，不端着、不打官腔"

    # Surface life constraints ONLY as implicit context or when directly asked.
    q = str(question or "")
    ask_channel = bool(re.search(r"办|渠道|手机|线上|手续|麻烦|排队|时间|怎么去|为什么没", q))
    implicit_notes: list[str] = []
    if dig < 4000:
        implicit_notes.append(
            "平时不太习惯用手机办正事，真要操作多半得问人或跑窗口"
            if ask_channel
            else "（仅作隐性背景：不太熟手机办事，若问题没问到办理渠道就别刻意提）"
        )
    if time_acc < 4000 and ask_channel:
        implicit_notes.append("最近手头忙，能抽出来的整块时间不多")
    if cost >= 6500 and (ask_channel or re.search(r"担心|顾虑|想法|反对|怎么看|值不值", q)):
        implicit_notes.append("比较在意跑几趟、折不折腾、划不划算")

    habit = {
        "direct": "觉得合适就愿意往前推一步",
        "wait_and_see": "习惯先看看风向和身边人的动静",
        "consult_first": "拿不准的事喜欢先跟信得过的人打听",
        "cautious": "碰上新变动容易先留个心眼",
    }.get(act_pref, "遇事讲究稳妥")

    return {
        "tone": tone,
        "habit": habit,
        "context_hint": "；".join(implicit_notes),
        "ask_channel": ask_channel,
        "avoid_repeat": "不要把性格或生活限制写成固定标签句反复念叨，尤其不要每段都提‘线上操作不便’。",
    }


def synthesize_light_reflection(
    *,
    person_id: str,
    round_num: int,
    comm: str,
    text: str,
    service: str,
    stance_zh: str,
    aware: bool,
    raw_reflection: str = "",
    target_label: str = "",
    source_labels: Sequence[str] = (),
) -> str:
    """Create a concise first-person subjective memory note (<= 60 chars, no jargon)."""
    cand = re.sub(r"\s+", " ", str(raw_reflection or "")).strip()
    if cand and len(cand) >= 6 and not _JARGON_CLEAN_RE.search(cand) and not re.fullmatch(r"[a-z0-9_.-]+", cand):
        return cand[:60]

    seed = f"{person_id}:{round_num}:{comm}:{service}:{stance_zh}:{aware}:{'|'.join(source_labels[:2])}:{len(text)}"
    who = f"跟{target_label}" if target_label else "跟周边人"
    person_sources = [s for s in source_labels if s and not _NON_PERSON_LABEL_RE.search(s)]
    from_who = person_sources[0] if person_sources else ""
    snippet = ""
    raw_t = re.sub(r"\s+", " ", str(text or "")).strip()
    if raw_t and len(raw_t) >= 4 and not _JARGON_CLEAN_RE.search(raw_t):
        snippet = raw_t[:18].rstrip("，。；、 ")

    if not aware:
        return _pick_variant(seed, (
            "照常过日子，没听说啥新安排。",
            "这会儿主要顾着自己的事，没接到什么特别通知。",
            "街坊间聊的都是平常家常，没听说有新动静。",
            "平时就忙自己的，暂时没留意到有新政策。",
        ))
    if service == "completed":
        return _pick_variant(seed, (
            "事儿总算办利索了，心里踏实不少。",
            "跑完这趟终于弄好了，算了却一桩心事。",
            "办完之后回头想想，还是得盯紧后续落实别变卦。",
        ))
    if service == "blocked":
        return _pick_variant(seed, (
            "去办的时候卡住了，心里多少有点窝火。",
            "本来想试试看，结果碰了钉子，还得琢磨咋补救。",
            "跑一趟没办成，真希望能把缺啥材料一次说清。",
        ))
    if service == "applied":
        if stance_zh == "反对":
            return _pick_variant(seed, (
                "先把申请递了，不过心里对这流程还是不太放心。",
                "虽然递上去排队了，总怕后面细则一变又折腾。",
            ))
        return _pick_variant(seed, (
            "已经交上去等消息了，看什么时候能轮到。",
            "申请先递了，接下来多留意窗口那边的动静。",
        ))
    if comm == "relay":
        return _pick_variant(seed, (
            f"把听来的事{who}提了一嘴，让大家心里有个数、各自多留心。",
            f"觉得这事关乎大家，顺手转给{who}看，免得漏了消息。",
            f"听说以后心里不太踏实，赶紧{who}通个气，也提醒别听一面之词。",
            f"{('刚听'+from_who+'说起，' if from_who else '')}顺便转给{who}留个神。",
        ))
    if comm in ("ask", "challenge"):
        peer_ref = from_who or "熟人"
        return _pick_variant(seed, (
            f"具体怎么落地我还有疑惑，想着向{peer_ref}多问几句核实一下。",
            f"通知听了个大概，可里头细则含糊，得继续跟{peer_ref}打听清楚。",
            f"对{('「'+snippet+'」' if snippet else '这事儿')}还有疑问，不想糊里糊涂跟着走。",
        ))
    if comm == "explain":
        if stance_zh == "反对":
            return _pick_variant(seed, (
                "把自己的顾虑说了出来，总怕看着好、真办起来折腾人。",
                "觉得这安排还是不太稳妥，跟大家直说了我的担心。",
                f"我直言了担忧{('，比如'+snippet if snippet else '')}，希望别光顾着发通知。",
            ))
        if stance_zh == "支持":
            return _pick_variant(seed, (
                "觉得这事看着还算实在，愿意给大家打个气。",
                "跟人聊了聊，感觉能帮上忙的话还是值得试一试。",
                f"把看好这事的原因也说了{('：'+snippet if snippet else '')}。",
            ))
        return _pick_variant(seed, (
            "说清了我现在还在观望，得等更多实打实的说法。",
            "把两边的考虑都摆了摆，现在下结论还有点早。",
            f"聊了句眼下的真实盘算{('：'+snippet if snippet else '')}。",
        ))
    if comm == "reply":
        peer_ref = from_who or "邻居"
        return _pick_variant(seed, (
            f"回了{peer_ref}的话，把我眼下的想法挑明了些。",
            f"接了{peer_ref}的话茬，交换了下各自的看法。",
            f"跟{peer_ref}搭了句话{('，说了'+snippet if snippet else '')}。",
        ))
    # silent
    if from_who:
        if stance_zh == "反对":
            return _pick_variant(seed, (
                f"听到{from_who}提这事没急着出声，心里还是犯嘀咕。",
                f"{from_who}说的我听进去了，但先看看执行再说。",
            ))
        if stance_zh == "支持":
            return _pick_variant(seed, (
                f"听{from_who}说完觉得还挺靠谱，先记在心里。",
                f"{from_who}这番话让人踏实了点，先观望合适时机。",
            ))
        return _pick_variant(seed, (
            f"听了{from_who}的话先没接茬，多留心观察后面动静。",
            f"把{from_who}提到的细节记下了，不急着表态。",
        ))
    if stance_zh == "反对":
        return _pick_variant(seed, (
            "听到了但没急着出声，心里还是犯嘀咕。",
            "暂时不想掺和，先看看具体怎么执行再说。",
            "心里一直留着个疑问，这方案到底稳不稳妥。",
        ))
    if stance_zh == "支持":
        return _pick_variant(seed, (
            "觉得这事靠谱，先记在心里，没专门到处说。",
            "大致认同，等合适的时候再跟进。",
            "方向看着不错，打算抽空再了解下细则。",
            "心里面是支持的，只是暂时还没跟人多聊。",
        ))
    return _pick_variant(seed, (
        "先听着记下，不急着表态，看看大伙怎么动。",
        "暂时没吭声，多留点心观察后面的动静。",
        "还没想透利弊，先静观其变。",
        "先记在心底，等更多实情出来再说。",
    ))


def _importance_for_receipt(rec: dict[str, Any]) -> float:
    kind = str(rec.get("kind", ""))
    if rec.get("pinned_reason") == "first_reach":
        return 1.0
    if kind in ("service_completed", "service_blocked", "service_applied", "policy_change"):
        return 0.95
    if kind in ("inst_broadcast", "inst_targeted"):
        return 0.85
    if kind in ("relay", "challenge", "ask", "explain"):
        return 0.72
    return 0.55


def _upsert_doc_rows(
    conn: sqlite3.Connection,
    docs: Sequence[dict[str, Any]],
    embedder: LocalOnnxEmbedder | None,
) -> int:
    """Persist docs idempotently and vectorize any doc missing an embedding."""
    if not docs:
        return 0
    ts = now_iso()
    conn.executemany(
        """
        INSERT OR IGNORE INTO fl_memory_docs (
            experiment_id, branch_id, person_id, round, doc_id, layer, kind,
            source_id, source_label, text, evidence_ids_json, importance, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                d["experiment_id"],
                d["branch_id"],
                d["person_id"],
                int(d["round"]),
                d["doc_id"],
                d["layer"],
                d["kind"],
                str(d.get("source_id", "")),
                str(d.get("source_label", "")),
                clean_memory_text(d["text"]),
                json.dumps(list(d.get("evidence_ids") or []), ensure_ascii=False),
                float(d.get("importance", 0.5)),
                ts,
            )
            for d in docs
        ],
    )
    emb = embedder if embedder is not None else get_default_embedder()
    if not emb.available:
        return 0
    missing: list[dict[str, Any]] = []
    for d in docs:
        row = conn.execute(
            "SELECT 1 FROM fl_memory_vectors WHERE experiment_id=? AND branch_id=? AND person_id=? AND doc_id=? AND embed_model=?",
            (d["experiment_id"], d["branch_id"], d["person_id"], d["doc_id"], emb.model_id),
        ).fetchone()
        if row is None:
            missing.append(d)
    if not missing:
        return 0
    vecs = emb.embed([clean_memory_text(d["text"]) for d in missing], is_query=False)
    conn.executemany(
        """
        INSERT OR REPLACE INTO fl_memory_vectors (
            experiment_id, branch_id, person_id, round, doc_id, embed_model, dim, vec_blob
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                d["experiment_id"],
                d["branch_id"],
                d["person_id"],
                int(d["round"]),
                d["doc_id"],
                emb.model_id,
                int(vecs.shape[1]),
                emb.encode_blob(vecs[i]),
            )
            for i, d in enumerate(missing)
        ],
    )
    return len(missing)


def sync_round_memories(
    conn: sqlite3.Connection,
    *,
    experiment_id: str,
    branch_id: str,
    round_num: int,
    profiles: Sequence[dict[str, Any]],
    states: dict[str, Any],
    receipts: Sequence[dict[str, Any]],
    decisions: Sequence[dict[str, Any]],
    embedder: LocalOnnxEmbedder | None = None,
) -> int:
    """Index one newly committed round into SQLite RAG memory + local ONNX vectors."""
    aliases = {p["id"]: p.get("alias") or p["id"] for p in profiles}
    by_rec: dict[str, list[dict[str, Any]]] = {}
    docs: list[dict[str, Any]] = []

    for rec in receipts:
        pid = str(rec.get("recipient_id") or "")
        rid = str(rec.get("receipt_id") or rec.get("id") or "")
        txt = clean_memory_text(rec.get("text", ""))
        if not pid or not rid or not txt:
            continue
        src_id = str(rec.get("source_id", ""))
        src_label = str(rec.get("source_label") or aliases.get(src_id, src_id))
        by_rec.setdefault(pid, []).append(rec)
        docs.append(
            {
                "experiment_id": experiment_id,
                "branch_id": branch_id,
                "person_id": pid,
                "round": int(rec.get("round", round_num)),
                "doc_id": f"rc:{rid}",
                "layer": "short_receipt",
                "kind": str(rec.get("kind", "receipt")),
                "source_id": src_id,
                "source_label": src_label,
                "text": f"{src_label}说过：{txt}" if src_label and src_label != "系统" else txt,
                "evidence_ids": [rid],
                "importance": _importance_for_receipt(rec),
            }
        )

    for d in decisions:
        pid = str(d.get("person_id") or "")
        did = str(d.get("decision_id") or "")
        if not pid or not did:
            continue
        ch = d.get("chosen") or {}
        comm = str(ch.get("communication", "silent"))
        svc = str(ch.get("service_action", "none"))
        txt = clean_memory_text(ch.get("text", ""))
        target_id = str(ch.get("target_id", "") or (d.get("daily") or {}).get("target", ""))
        target_label = aliases.get(target_id, "") if target_id else ""
        st = states.get(pid) or {}
        aware = st.get("aware_at") is not None
        bp = int(st.get("attitude_bp", 5000))
        stance_zh = "支持" if bp >= 6000 else ("反对" if bp <= 4000 else "中立")

        if comm != "silent" and txt:
            act_verb = {
                "relay": "转告",
                "explain": "表达",
                "ask": "打听",
                "challenge": "质疑",
                "reply": "回复",
                "chat": "闲聊",
            }.get(comm, "说过")
            prefix = f"我向{target_label}{act_verb}" if target_label else f"我公开{act_verb}"
            docs.append(
                {
                    "experiment_id": experiment_id,
                    "branch_id": branch_id,
                    "person_id": pid,
                    "round": int(round_num),
                    "doc_id": f"act:{did}",
                    "layer": "own_action",
                    "kind": f"own_{comm}",
                    "source_id": pid,
                    "source_label": "我自己",
                    "text": f"{prefix}：{txt}",
                    "evidence_ids": [did],
                    "importance": 0.88 if comm in ("relay", "explain", "challenge") else 0.72,
                }
            )

        raw_ref = str(
            d.get("private_reflection")
            or (d.get("proposal") or {}).get("reason")
            or ""
        )
        src_labels = [
            str(r.get("source_label") or aliases.get(str(r.get("source_id", "")), ""))
            for r in by_rec.get(pid, [])
            if r.get("source_id")
        ]
        note_text = synthesize_light_reflection(
            person_id=pid,
            round_num=int(round_num),
            comm=comm,
            text=txt,
            service=svc,
            stance_zh=stance_zh,
            aware=aware,
            raw_reflection=raw_ref,
            target_label=target_label,
            source_labels=[s for s in src_labels if s],
        )
        ev = [did] + [str(r.get("receipt_id") or r.get("id")) for r in by_rec.get(pid, [])[:2] if r.get("receipt_id") or r.get("id")]
        docs.append(
            {
                "experiment_id": experiment_id,
                "branch_id": branch_id,
                "person_id": pid,
                "round": int(round_num),
                "doc_id": f"ref:{did}",
                "layer": "long_reflection",
                "kind": "light_reflection",
                "source_id": pid,
                "source_label": "我的内心想法",
                "text": note_text,
                "evidence_ids": ev,
                "importance": 0.90 if (comm != "silent" or svc != "none") else 0.65,
            }
        )

    return _upsert_doc_rows(conn, docs, embedder)


def sync_person_memory(
    conn: sqlite3.Connection,
    *,
    experiment_id: str,
    branch_id: str,
    person_id: str,
    cutoff_round: int,
    frame: dict[str, Any],
    receipts: Sequence[dict[str, Any]],
    own_actions: Sequence[dict[str, Any]],
    live_notes: Sequence[dict[str, Any]] = (),
    embedder: LocalOnnxEmbedder | None = None,
) -> int:
    """Idempotently ensure one resident's visible history <= cutoff_round is indexed."""
    aliases = {p["id"]: p.get("alias") or p["id"] for p in frame.get("profiles", [])}
    st = (frame.get("states") or {}).get(person_id) or {}
    aware = st.get("aware_at") is not None
    bp = int(st.get("attitude_bp", 5000))
    stance_zh = "支持" if bp >= 6000 else ("反对" if bp <= 4000 else "中立")
    docs: list[dict[str, Any]] = []

    # Map each receipt/action to its true owning lineage branch when possible.
    lin = list(lineage(conn, experiment_id, branch_id, cutoff_round))

    def _owner_branch(rnd: int) -> str:
        # lineage yields newest branch first; pick earliest ancestor covering rnd
        for br, cut in reversed(lin):
            if rnd <= cut:
                return br
        return branch_id

    for rec in receipts:
        rnd = rec.get("round")
        if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd > cutoff_round:
            continue
        rid = str(rec.get("receipt_id") or rec.get("id") or "")
        txt = clean_memory_text(rec.get("text", ""))
        if not rid or not txt:
            continue
        src_id = str(rec.get("source_id", ""))
        src_label = str(rec.get("source_label") or aliases.get(src_id, src_id))
        docs.append(
            {
                "experiment_id": experiment_id,
                "branch_id": _owner_branch(rnd),
                "person_id": person_id,
                "round": rnd,
                "doc_id": f"rc:{rid}",
                "layer": "short_receipt",
                "kind": str(rec.get("kind", "receipt")),
                "source_id": src_id,
                "source_label": src_label,
                "text": f"{src_label}说过：{txt}" if src_label and src_label != "系统" else txt,
                "evidence_ids": [rid],
                "importance": _importance_for_receipt(rec),
            }
        )

    for act in own_actions:
        rnd = act.get("round")
        if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd > cutoff_round:
            continue
        did = str(act.get("id") or "")
        if not did:
            continue
        comm = str(act.get("communication", "silent"))
        svc = str(act.get("service", "none"))
        txt = clean_memory_text(act.get("text", ""))
        br = _owner_branch(rnd)
        if comm != "silent" and txt:
            act_verb = {
                "relay": "转告",
                "explain": "表达",
                "ask": "打听",
                "challenge": "质疑",
                "reply": "回复",
                "chat": "闲聊",
            }.get(comm, "说过")
            docs.append(
                {
                    "experiment_id": experiment_id,
                    "branch_id": br,
                    "person_id": person_id,
                    "round": rnd,
                    "doc_id": f"act:{did}",
                    "layer": "own_action",
                    "kind": f"own_{comm}",
                    "source_id": person_id,
                    "source_label": "我自己",
                    "text": f"我曾{act_verb}：{txt}",
                    "evidence_ids": [did],
                    "importance": 0.88 if comm in ("relay", "explain", "challenge") else 0.72,
                }
            )
        ref_txt = synthesize_light_reflection(
            person_id=person_id,
            round_num=rnd,
            comm=comm,
            text=txt,
            service=svc,
            stance_zh=stance_zh,
            aware=aware,
            raw_reflection=str(act.get("private_reflection") or ""),
        )
        docs.append(
            {
                "experiment_id": experiment_id,
                "branch_id": br,
                "person_id": person_id,
                "round": rnd,
                "doc_id": f"ref:{did}",
                "layer": "long_reflection",
                "kind": "light_reflection",
                "source_id": person_id,
                "source_label": "我的内心想法",
                "text": ref_txt,
                "evidence_ids": [did],
                "importance": 0.90 if (comm != "silent" or svc != "none") else 0.65,
            }
        )

    for ln in live_notes:
        rnd = int(ln.get("round", cutoff_round))
        if rnd > cutoff_round:
            continue
        lid = str(ln.get("id") or "")
        if not lid:
            continue
        docs.append(
            {
                "experiment_id": experiment_id,
                "branch_id": _owner_branch(rnd),
                "person_id": person_id,
                "round": rnd,
                "doc_id": f"live:{lid}",
                "layer": "live_interview",
                "kind": "live_note",
                "source_id": "researcher",
                "source_label": "先前被问到",
                "text": clean_memory_text(f"之前有人问我「{ln.get('question','')}」，我答：{ln.get('answer','')}"),
                "evidence_ids": [lid],
                "importance": 0.92,
            }
        )

    return _upsert_doc_rows(conn, docs, embedder)


def retrieve_rag_memory(
    conn: sqlite3.Connection,
    *,
    experiment_id: str,
    branch_id: str,
    person_id: str,
    query: str,
    cutoff_round: int,
    limit: int = 8,
    allowed_evidence_ids: Iterable[str] | None = None,
    embedder: LocalOnnxEmbedder | None = None,
) -> dict[str, Any]:
    """Strictly cutoff-scoped hybrid RAG retrieval (local ONNX vector + bigram + recency + intent)."""
    cutoff = max(0, int(cutoff_round))
    lim = max(1, min(20, int(limit)))
    intent = detect_query_intent(query)
    allowed_ev = set(allowed_evidence_ids) if allowed_evidence_ids is not None else None

    # Gather lineage docs strictly <= cutoff_round BEFORE any scoring.
    # Child branch overrides parent if doc_id collides (dedup preserving child).
    rows: list[sqlite3.Row] = []
    seen_doc_ids: set[str] = set()
    lin = list(lineage(conn, experiment_id, branch_id, cutoff))
    for br, cut in lin:
        fetched = conn.execute(
            """
            SELECT branch_id, round, doc_id, layer, kind, source_id, source_label,
                   text, evidence_ids_json, importance
            FROM fl_memory_docs
            WHERE experiment_id=? AND branch_id=? AND person_id=? AND round<=?
            ORDER BY round ASC, doc_id ASC
            """,
            (experiment_id, br, person_id, cut),
        ).fetchall()
        for r in fetched:
            if r["doc_id"] in seen_doc_ids:
                continue
            seen_doc_ids.add(r["doc_id"])
            rows.append(r)

    if not rows:
        return {
            "items": [],
            "reflections": [],
            "own_actions": [],
            "evidence_ids": [],
            "intent": intent,
            "mode": "empty",
            "embed_model": None,
            "dim": 0,
            "omitted_n": 0,
        }

    # Filter out any docs whose backing receipt/action isn't allowed in this view (e.g. allow_sources=False)
    filtered: list[dict[str, Any]] = []
    for r in rows:
        evs = json.loads(r["evidence_ids_json"] or "[]")
        if allowed_ev is not None and r["layer"] == "short_receipt":
            if evs and not any(e in allowed_ev for e in evs):
                continue
        if allowed_ev is not None and r["layer"] in ("own_action", "long_reflection"):
            evs = [e for e in evs if e in allowed_ev]
        filtered.append(
            {
                "branch_id": r["branch_id"],
                "round": int(r["round"]),
                "doc_id": r["doc_id"],
                "layer": r["layer"],
                "kind": r["kind"],
                "source_id": r["source_id"],
                "source_label": r["source_label"],
                "text": r["text"],
                "evidence_ids": evs,
                "importance": float(r["importance"]),
                "when": relative_time_label(int(r["round"]), cutoff),
            }
        )

    if not filtered:
        return {
            "items": [],
            "reflections": [],
            "own_actions": [],
            "evidence_ids": [],
            "intent": intent,
            "mode": "empty",
            "embed_model": None,
            "dim": 0,
            "omitted_n": 0,
        }

    emb = embedder if embedder is not None else get_default_embedder()
    vec_map: dict[str, float] = {}
    mode = "lexical_fallback"
    embed_model: str | None = None
    dim = 0

    if emb.available:
        # Load cached vectors strictly within the same filtered (branch_id, doc_id, round<=cutoff) set.
        # Symmetric query encoding (is_query=False) gave sharper separation on short Chinese memory notes.
        q_vec = emb.embed([query], is_query=False)[0]
        doc_vecs: list[np.ndarray] = []
        doc_keys: list[str] = []
        to_embed: list[dict[str, Any]] = []
        for d in filtered:
            vrow = conn.execute(
                """
                SELECT dim, vec_blob FROM fl_memory_vectors
                WHERE experiment_id=? AND branch_id=? AND person_id=? AND doc_id=? AND embed_model=? AND round<=?
                """,
                (experiment_id, d["branch_id"], person_id, d["doc_id"], emb.model_id, cutoff),
            ).fetchone()
            if vrow is not None:
                vec_arr = emb.decode_blob(vrow["vec_blob"], int(vrow["dim"]))
                if vec_arr.size == q_vec.size:
                    doc_keys.append(d["doc_id"])
                    doc_vecs.append(vec_arr)
                    continue
            to_embed.append(d)
        if to_embed:
            new_vecs = emb.embed([d["text"] for d in to_embed], is_query=False)
            for i, d in enumerate(to_embed):
                doc_keys.append(d["doc_id"])
                doc_vecs.append(new_vecs[i])
        if doc_vecs:
            mat = np.vstack(doc_vecs)
            sims = mat @ q_vec
            for k, s in zip(doc_keys, sims.tolist()):
                vec_map[k] = float(s)
            mode = "local_onnx_hybrid"
            embed_model = emb.model_id
            dim = int(q_vec.size)

    # Identify earliest receipt and latest own spread/action for intent pinning
    receipts_only = [d for d in filtered if d["layer"] == "short_receipt"]
    first_reach_id = receipts_only[0]["doc_id"] if receipts_only else None
    spread_docs = [d for d in filtered if d["kind"] in ("own_relay", "own_explain", "own_reply")]
    latest_spread_id = spread_docs[-1]["doc_id"] if spread_docs else None

    scored: list[tuple[float, str, dict[str, Any]]] = []
    for d in filtered:
        did = d["doc_id"]
        gap = max(0, cutoff - d["round"])
        recency = 1.0 / (1.0 + float(gap))
        bi = bigram_similarity(query, d["text"])
        raw_cos = vec_map.get(did)
        if raw_cos is not None:
            # Empirically calibrated for BGE-small-zh-v1.5 symmetric short-text cosine (~0.25 unrelated .. ~0.70+ strong match).
            sem = max(0.0, min(1.0, (raw_cos - 0.25) / 0.45))
            base = 0.50 * sem + 0.15 * bi + 0.20 * recency + 0.15 * d["importance"]
        else:
            sem = 0.0
            base = 0.50 * bi + 0.30 * recency + 0.20 * d["importance"]

        # Intent-aware boost
        bonus = 0.0
        if intent == "why_spread" and d["kind"] in ("own_relay", "light_reflection"):
            bonus = 0.12
        elif intent in ("first_reach", "source_check") and did == first_reach_id:
            bonus = 0.18
        elif intent == "stance_thought" and d["layer"] == "long_reflection":
            bonus = 0.12
        elif intent == "own_speech" and d["layer"] == "own_action":
            bonus = 0.16

        score = round(min(1.5, base + bonus), 6)
        item = dict(
            d,
            score=score,
            vector_sim=round(raw_cos, 4) if raw_cos is not None else None,
            bigram_sim=round(bi, 4),
            pinned_reason=(
                "first_reach"
                if did == first_reach_id
                else ("latest_spread" if did == latest_spread_id and intent == "why_spread" else None)
            ),
        )
        scored.append((score, did, item))

    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen: list[dict[str, Any]] = []
    chosen_ids: set[str] = set()

    # Always pin first_reach (if known) and latest_spread (if asking why_spread)
    pins = []
    if first_reach_id:
        pins.append(first_reach_id)
    if intent == "why_spread" and latest_spread_id:
        pins.append(latest_spread_id)
    for pid_doc in pins:
        if len(chosen) >= lim:
            break
        for _, did, obj in scored:
            if did == pid_doc and did not in chosen_ids:
                chosen_ids.add(did)
                chosen.append(obj)
                break
    for _, did, obj in scored:
        if len(chosen) >= lim:
            break
        if did not in chosen_ids:
            chosen_ids.add(did)
            chosen.append(obj)

    chosen.sort(key=lambda x: (x["round"], x["doc_id"]))
    reflections = [c for c in chosen if c["layer"] == "long_reflection"]
    own_actions = [c for c in chosen if c["layer"] == "own_action"]
    all_ev: list[str] = []
    for c in chosen:
        for e in c["evidence_ids"]:
            if e not in all_ev:
                all_ev.append(e)

    return {
        "items": chosen,
        "reflections": reflections,
        "own_actions": own_actions,
        "evidence_ids": all_ev,
        "intent": intent,
        "mode": mode,
        "embed_model": embed_model,
        "dim": dim,
        "omitted_n": max(0, len(filtered) - len(chosen)),
    }


def build_rule_deep_reflection(role: dict[str, Any], rag_result: dict[str, Any], question: str) -> dict[str, Any]:
    """Zero-cost structured deep-interview reflection (Casevo-style reflect step)."""
    intent = rag_result.get("intent") or detect_query_intent(question)
    stance_zh = role.get("stance", "未获知")
    aware = bool(role.get("aware"))
    svc = role.get("service", "none")
    # Rank reflections and own actions by semantic score (NOT chronological tail)
    # so different interview questions recall genuinely different relevant memories.
    reflections = [
        x["text"]
        for x in sorted(
            rag_result.get("reflections", []),
            key=lambda it: (-float(it.get("score") or 0), -int(it.get("round") or 0)),
        )[:2]
    ]
    receipts = sorted(
        [x for x in rag_result.get("items", []) if x["layer"] == "short_receipt"],
        key=lambda it: (-float(it.get("score") or 0), -int(it.get("round") or 0)),
    )
    first = next((x for x in receipts if x.get("pinned_reason") == "first_reach"), receipts[0] if receipts else None)
    own = sorted(
        rag_result.get("own_actions", []),
        key=lambda it: (-float(it.get("score") or 0), -int(it.get("round") or 0)),
    )

    if not aware:
        mood = "平常心，没啥波澜"
        concern = "目前还没听说这回事"
    elif svc == "completed":
        mood = "踏实、松了口气"
        concern = "关注后续别出岔子"
    elif svc == "blocked":
        mood = "有点着急、略带烦躁"
        concern = "卡住了不知道怎么补救最省事"
    elif stance_zh == "反对":
        mood = "心里有顾虑、不太放心"
        concern = "担心执行起来不公平或者手续折腾人"
    elif stance_zh == "支持":
        mood = "觉得还行、偏乐观"
        concern = "希望细节快点落地别光喊口号"
    else:
        mood = "观望、拿不准"
        concern = "还在等更明确的说法和身边人反馈"

    impressions: list[str] = []
    if first:
        impressions.append(_format_source_mention(first["when"], first["source_label"] or "熟人"))
    if own:
        impressions.append(f"{own[0]['when']}自己还主动说过这事")
    for rf_txt in reflections:
        if rf_txt not in impressions:
            impressions.append(rf_txt)

    return {
        "mood": mood,
        "key_concern": concern,
        "intent": intent,
        "recalled_impressions": impressions[:4],
        "stance_nuance": (
            "还没听说" if not aware else f"心里偏向{stance_zh}，但话可以说得自然留余地"
        ),
        "evidence_ids": list(dict.fromkeys([role["state_id"]] + list(rag_result.get("evidence_ids") or [])[:6])),
        "source": "rule_reflect",
    }
