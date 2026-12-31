"""Receipt-isolated personal memory, Chinese bigram retrieval, and rule compression.

Guarantees:
- Strictly scoped by `(person_id, cutoff_round, visible_receipts)`. Never leaks future rounds.
- Policy RAG sources are strictly separated from personal resident memory: a researcher
  being able to retrieve a policy document does NOT mean a resident has seen it.
- Retrieval score = 0.50 * topic_sim + 0.30 * (1 / (1 + gap_rounds)) + 0.20 * importance,
  all normalized to [0, 1], stable tie-break by receipt/event id.
- Rule-based summary compression runs every 3 rounds or 8 new experiences (zero paid LLM cost).
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .contracts import require_int

_STOP_CHARS_RE = re.compile(r"[\s，。！？；：、“”‘’（）()\[\]{},.!?;:\"'`~@#￥%……&*+=\\/|<>-]+")


def chinese_bigrams(text: str) -> Set[str]:
    cleaned = _STOP_CHARS_RE.sub("", (text or "").lower())
    if not cleaned:
        return set()
    if len(cleaned) == 1:
        return {cleaned}
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def bigram_similarity(query: str, text: str) -> float:
    qg = chinese_bigrams(query)
    if not qg:
        return 0.0
    tg = chinese_bigrams(text)
    if not tg:
        return 0.0
    inter = len(qg & tg)
    if inter == 0:
        return 0.0
    # Dice-like overlap bounded in [0, 1] favoring query coverage on short questions
    return min(1.0, (2.0 * inter) / (len(qg) + len(tg)))


def _event_importance(item: Dict[str, Any], is_first_reach: bool, is_latest_service: bool) -> float:
    kind = str(item.get("kind", ""))
    if is_first_reach:
        return 1.0
    if is_latest_service or kind in ("service_completed", "service_blocked", "service_applied", "policy_change"):
        return 0.95
    if kind in ("inst_broadcast", "inst_targeted"):
        return 0.85
    if kind in ("ask", "challenge", "explain", "relay"):
        return 0.60
    return 0.40


def retrieve_person_memory(
    person_state: Dict[str, Any],
    scoped_receipts: Sequence[Dict[str, Any]],
    query: str,
    cutoff_round: int,
    limit: int = 6,
) -> Dict[str, Any]:
    """Retrieve at most `limit` strictly cutoff-scoped memories for one resident.

    All filtering happens strictly BEFORE scoring so future rounds or foreign
    receipts can never influence ranking or leak through omitted counts.
    """
    cutoff = require_int(cutoff_round, "cutoff_round", 0, 30)
    lim = require_int(limit, "limit", 1, 20)
    pid = str(person_state.get("id", ""))
    q_text = str(query or "").strip()

    # Step 1: Hard visibility + owner + cutoff_round filter BEFORE scoring
    eligible: List[Dict[str, Any]] = []
    for rec in scoped_receipts:
        if not isinstance(rec, dict):
            continue
        if rec.get("recipient_id") and str(rec["recipient_id"]) != pid:
            continue
        rnd = rec.get("round")
        if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd < 0 or rnd > cutoff:
            continue
        rid = str(rec.get("receipt_id") or rec.get("id") or "")
        if not rid:
            continue
        eligible.append(rec)

    if not eligible:
        return {
            "items": [],
            "evidence_ids": [],
            "omitted_n": 0,
            "cutoff_round": cutoff,
            "summary": None,
            "first_receipt_id": None,
            "latest_service_receipt_id": None,
        }

    # Identify first reach & latest service outcome within eligible cutoff window
    reach_recs = [r for r in eligible if r.get("kind") in ("inst_broadcast", "inst_targeted", "relay", "ask", "explain", "challenge")]
    reach_recs.sort(key=lambda r: (int(r["round"]), str(r.get("receipt_id") or r.get("id"))))
    first_reach_id = str(reach_recs[0].get("receipt_id") or reach_recs[0].get("id")) if reach_recs else None

    svc_recs = [r for r in eligible if str(r.get("kind", "")).startswith("service_") or r.get("kind") in ("apply", "retry", "completed", "blocked")]
    svc_recs.sort(key=lambda r: (int(r["round"]), str(r.get("receipt_id") or r.get("id"))))
    latest_svc_id = str(svc_recs[-1].get("receipt_id") or svc_recs[-1].get("id")) if svc_recs else None

    # Step 2: Score = 0.50*topic_sim + 0.30*(1/(1+gap)) + 0.20*importance
    scored: List[Tuple[float, str, Dict[str, Any]]] = []
    for rec in eligible:
        rid = str(rec.get("receipt_id") or rec.get("id"))
        rnd = int(rec["round"])
        gap = max(0, cutoff - rnd)
        recency = 1.0 / (1.0 + float(gap))
        text_body = f"{rec.get('text', '')} {rec.get('summary', '')} {rec.get('channel', '')} {rec.get('source_label', '')}"
        topic_sim = bigram_similarity(q_text, text_body) if q_text else 0.0
        imp = _event_importance(rec, rid == first_reach_id, rid == latest_svc_id)
        score = round(0.50 * topic_sim + 0.30 * recency + 0.20 * imp, 6)
        scored.append((score, rid, {
            "receipt_id": rid,
            "event_id": str(rec.get("event_id", rid)),
            "round": rnd,
            "kind": str(rec.get("kind", "receipt")),
            "source_id": str(rec.get("source_id", "")),
            "source_label": str(rec.get("source_label", "")),
            "channel": str(rec.get("channel", "")),
            "text": str(rec.get("text", ""))[:240],
            "score": score,
            "pinned_reason": (
                "first_reach" if rid == first_reach_id
                else ("latest_service" if rid == latest_svc_id else None)
            ),
        }))

    scored.sort(key=lambda x: (-x[0], x[1]))

    # Guarantee first reach and latest service outcome stay prioritized on follow-ups
    selected_ids: Set[str] = set()
    chosen: List[Dict[str, Any]] = []
    for pin_id in (first_reach_id, latest_svc_id):
        if pin_id and len(chosen) < lim:
            for _, rid, obj in scored:
                if rid == pin_id and rid not in selected_ids:
                    selected_ids.add(rid)
                    chosen.append(obj)
                    break

    for _, rid, obj in scored:
        if len(chosen) >= lim:
            break
        if rid not in selected_ids:
            selected_ids.add(rid)
            chosen.append(obj)

    chosen.sort(key=lambda x: (x["round"], x["receipt_id"]))
    omitted_n = max(0, len(eligible) - len(chosen))
    summary = compress_memory_summary(eligible, cutoff_round=cutoff) if (cutoff >= 3 or len(eligible) >= 8) else None

    return {
        "items": chosen,
        "evidence_ids": [c["receipt_id"] for c in chosen],
        "omitted_n": omitted_n,
        "cutoff_round": cutoff,
        "summary": summary,
        "first_receipt_id": first_reach_id,
        "latest_service_receipt_id": latest_svc_id,
    }


def compress_memory_summary(eligible_receipts: Sequence[Dict[str, Any]], *, cutoff_round: int) -> Dict[str, Any]:
    """Rule-based zero-cost evidence-indexed summary (valid strictly up to cutoff_round)."""
    valid = [r for r in eligible_receipts if isinstance(r.get("round"), int) and r["round"] <= cutoff_round]
    valid.sort(key=lambda r: (int(r["round"]), str(r.get("receipt_id") or r.get("id", ""))))
    if not valid:
        return {
            "generated_round": cutoff_round,
            "max_visible_round": cutoff_round,
            "text": "截至该轮无可用收件或办理记录。",
            "evidence_ids": [],
            "count": 0,
        }
    first = valid[0]
    latest = valid[-1]
    ev_ids = list(dict.fromkeys([
        str(first.get("receipt_id") or first.get("id")),
        str(latest.get("receipt_id") or latest.get("id")),
    ]))
    kinds = set(str(r.get("kind", "")) for r in valid)
    parts = [f"第 {first['round']} 轮首次记录（{first.get('source_label') or first.get('source_id') or '系统'}）"]
    if "service_completed" in kinds:
        parts.append("后续已完成办理")
    elif "service_blocked" in kinds:
        parts.append("办理过程中遇到阻塞")
    elif "service_applied" in kinds:
        parts.append("已提交申请并进入排队")
    else:
        parts.append("暂未完成办理")
    parts.append(f"截至第 {cutoff_round} 轮共 {len(valid)} 条本人记录")
    return {
        "generated_round": cutoff_round,
        "max_visible_round": cutoff_round,
        "text": "；".join(parts) + "。",
        "evidence_ids": ev_ids,
        "count": len(valid),
    }


def retrieve_policy_documents(
    frozen_sources: Sequence[Dict[str, Any]],
    query: str,
    *,
    as_of: str,
    delivered_doc_ids: Optional[Iterable[str]] = None,
    for_resident: bool = False,
    limit: int = 5,
) -> Dict[str, Any]:
    """Retrieve authorized policy RAG docs strictly separated from resident memory.

    If ``for_resident=True``, ONLY documents explicitly delivered to that resident
    (in ``delivered_doc_ids``) may be returned. Researcher view (``for_resident=False``)
    still enforces ``doc.as_of <= as_of`` cutoff!
    """
    if not frozen_sources:
        return {"items": [], "mode": "no_external_docs", "note_zh": "未使用外部资料"}
    delivered = set(delivered_doc_ids) if delivered_doc_ids is not None else set()
    scored: List[Tuple[float, str, Dict[str, Any]]] = []
    seen_hashes: Set[str] = set()
    for doc in frozen_sources:
        if not isinstance(doc, dict):
            continue
        doc_id = str(doc.get("doc_id") or doc.get("id") or "").strip()
        if not doc_id:
            continue
        doc_date = str(doc.get("as_of") or "").strip()
        if doc_date and as_of and doc_date > as_of:
            continue
        if for_resident and doc_id not in delivered:
            continue
        d_hash = str(doc.get("digest") or doc.get("text", "")[:80])
        if d_hash in seen_hashes:
            continue
        seen_hashes.add(d_hash)
        sim = bigram_similarity(query, f"{doc.get('title', '')} {doc.get('text', '')}")
        scored.append((sim, doc_id, {
            "doc_id": doc_id,
            "title": str(doc.get("title", doc_id))[:120],
            "as_of": doc_date,
            "snippet": str(doc.get("text", ""))[:360],
            "digest": str(doc.get("digest", "")),
            "version": str(doc.get("version", "1")),
            "score": round(sim, 6),
        }))
    scored.sort(key=lambda x: (-x[0], x[1]))
    items = [obj for _, _, obj in scored[: max(1, int(limit))]]
    return {
        "items": items,
        "mode": "lexical_bigram",
        "note_zh": "本地词法二元检索（不自动下载嵌入模型）",
    }
