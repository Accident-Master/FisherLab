"""Snapshot-isolated resident interviews (zero write-back to world memory or snapshot digest)."""

from __future__ import annotations

import json
import secrets
from contextlib import closing
from pathlib import Path
from typing import Any

from wfl_engine.fisherlab.society import resident_context
from ..deepseek_provider import (
    DeepSeekProvider,
    estimate_cost_micro_cny,
    estimate_tokens,
)
from .budget import finalize_job_budget, reserve_job_budget
from .commands import FisherLabError, now_iso, payload_digest, verify_world_owner
from . import facts
from .queries import get_scoped_receipts, reconstruct_frame
from .schema import connect_fl, ensure_fl_schema


def _rule_interview_answer(
    *,
    question: str,
    profile: dict[str, Any],
    state: dict[str, Any],
    mem_result: dict[str, Any],
    cutoff_round: int,
    target_action: str,
    rag_result: dict[str, Any] | None = None,
    reflection: dict[str, Any] | None = None,
) -> tuple[str, list[str], str]:
    """Natural-voiced rule-based answer using strictly scoped memories (no hidden motives)."""
    from .rag_memory import relative_time_label

    items = list(mem_result.get("items") or [])
    if state.get("aware_at") is None or (not items and not (rag_result or {}).get("items")):
        return (
            "我目前还没听说有什么新安排，平常就顾着自己这点事儿。",
            [],
            "no_record",
        )

    ev_ids = list(
        dict.fromkeys(
            list((rag_result or {}).get("evidence_ids") or [])[:3]
            + [it["receipt_id"] for it in items[:3]]
        )
    )[:4]
    first = next(
        (it for it in items if it.get("pinned_reason") == "first_reach"),
        items[0] if items else None,
    )
    svc = str(state.get("service_state", "none"))
    blocked_r = state.get("blocked_reason")
    q = question.strip()

    if "最早" in q or "怎么知道" in q or "什么时候" in q:
        if first is None:
            return "最早从谁那儿听的我现在记不太准了。", ev_ids, "medium"
        when = relative_time_label(int(first["round"]), cutoff_round)
        who = first["source_label"] or first["channel"]
        return f"我记得是{when}听{who}提起的，那时候才开始知道这事儿。", [first["receipt_id"]], "low"

    if "为什么" in q or "还没办" in q or "卡在" in q:
        if svc == "completed":
            return f"这事儿我已经弄好了，就是关于“{target_action}”那趟。", ev_ids, "low"
        if svc == "blocked":
            return f"我其实去试过了，结果卡在{blocked_r or '材料没齐'}上，得等处理完再看看。", ev_ids, "low"
        if svc == "applied":
            return "我已经递上去了，现在还在排队等消息呢。", ev_ids, "low"
        parts = []
        if int(profile.get("time_access", 5000)) < 4000:
            parts.append("最近实在抽不出整块时间")
        if int(profile.get("digital_access", 5000)) < 4000:
            parts.append("我也不太习惯在手机上折腾这些手续")
        if int(profile.get("cost_sensitivity", 5000)) >= 6500:
            parts.append("怕来回跑麻烦、不划算")
        if not parts:
            parts.append("眼下还在看风向，想先把细则打听明白")
        return f"我是听说了，不过暂时还没去办，主要是{'，加上'.join(parts)}。", ev_ids, "medium"

    if "什么变化" in q or "影响你" in q:
        hints = []
        if int(profile.get("digital_access", 5000)) < 4000:
            hints.append("楼下有熟人或窗口能直接帮着弄")
        if int(profile.get("time_access", 5000)) < 4000:
            hints.append("时间能宽松点、少跑几趟")
        if not profile.get("has_docs", True):
            hints.append("材料能简化一些")
        if not hints:
            hints.append("看着身边熟人顺顺利利办妥了")
        return f"要是后面{'，或者'.join(hints)}，我倒可能会考虑动一动。", ev_ids, "medium"

    if any(x in q for x in ("看到", "说了", "消息", "回应", "资料", "转发", "说过")):
        if items:
            found = next(
                (x for x in reversed(items) if x["channel"] == "social"), items[-1]
            )
            if "资料" in q:
                found = next((x for x in items if x["text"].startswith("资料索引 ")), found)
            when = relative_time_label(int(found["round"]), cutoff_round)
            return (
                f"{when}{found['source_label']}跟我说过：「{found['text']}」。",
                [found["receipt_id"]],
                "low",
            )
    # Natural generic summary grounded in retrieved reflection/receipts
    status_zh = {
        "none": "还没去办",
        "applied": "已经递上去了，还在等",
        "blocked": "去办过但卡住了",
        "completed": "已经弄妥了",
    }.get(svc, svc)
    mood = (reflection or {}).get("mood", "还在观望")
    return (
        f"这事儿我心里大概有数，{mood}，眼下算{status_zh}，再看看后面怎么落实吧。",
        ev_ids,
        "medium",
    )


def get_interview_thread(
    db_path: str | Path,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str,
    person_id: str,
    cutoff_round: int,
) -> dict[str, Any]:
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        w_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        cutoff = max(0, min(int(cutoff_round), int(w_row["head_round"])))
        frame = reconstruct_frame(conn, experiment_id, branch_id, cutoff)
        snap_digest = str(frame["digest"])
        th = conn.execute(
            "SELECT thread_id FROM fl_interview_threads WHERE experiment_id = ? AND branch_id = ? AND person_id = ? AND snapshot_digest = ?",
            (experiment_id, branch_id, person_id, snap_digest),
        ).fetchone()
        if th is None:
            return {
                "thread_id": None,
                "snapshot_digest": snap_digest,
                "cutoff_round": cutoff,
                "turns": [],
            }
        t_rows = conn.execute(
            "SELECT turn_no, question, answer, source, uncertainty, evidence_ids_json, facts_json, created_at "
            "FROM fl_interview_turns WHERE thread_id = ? ORDER BY turn_no ASC",
            (th["thread_id"],),
        ).fetchall()
        turns = [
            {
                "turn_no": int(r["turn_no"]),
                "question": r["question"],
                "answer": r["answer"],
                "source": r["source"],
                "uncertainty": r["uncertainty"],
                "evidence_ids": json.loads(r["evidence_ids_json"]),
                "facts": json.loads(r["facts_json"]),
                "created_at": r["created_at"],
            }
            for r in t_rows
        ]
        return {
            "thread_id": str(th["thread_id"]),
            "snapshot_digest": snap_digest,
            "cutoff_round": cutoff,
            "turns": turns,
        }
    finally:
        conn.close()


from .worker import _one_branch_at_a_time


@_one_branch_at_a_time
def ask_resident_interview(
    db_path: str | Path,
    engine_dispatch,
    experiment_id: str,
    owner_token: str,
    *,
    branch_id: str,
    person_id: str,
    cutoff_round: int,
    question: str,
    use_model: bool = False,
    provider: DeepSeekProvider | None = None,
    allow_sources=False,
    live=False,
    command=None,
) -> dict[str, Any]:
    """Execute one isolated interview turn (NEVER mutates world frames, memory, or survey frame)."""
    q_clean = str(question or "").strip()[:240]
    if not q_clean:
        raise FisherLabError("INVALID_INPUT", "追问内容不能为空。")
    ensure_fl_schema(db_path)
    conn = connect_fl(db_path)
    try:
        w_row = verify_world_owner(conn, experiment_id, branch_id, owner_token)
        cutoff = max(0, min(int(cutoff_round), int(w_row["head_round"])))
        frame = reconstruct_frame(conn, experiment_id, branch_id, cutoff)
        snap_digest = str(frame["digest"])
        modern = "social" in frame

        def writable(db):
            row = verify_world_owner(db, experiment_id, branch_id, owner_token)
            if (
                not modern
                or not cutoff == row["head_round"] == cutoff_round
                or cutoff >= row["max_rounds"]
                or db.execute(
                    "select 1 from fl_plans where experiment_id=? and branch_id=? and round>?",
                    (experiment_id, branch_id, cutoff),
                ).fetchone()
            ):
                raise FisherLabError(
                    "INVALID_INPUT",
                    "实时访谈需要尚未冻结的下一轮。暂停后回到最新快照，或选择历史只读。",
                )

        if modern:
            cue = (
                "iv34-"
                + payload_digest(
                    [
                        experiment_id,
                        branch_id,
                        person_id,
                        cutoff,
                        live,
                        q_clean,
                        command,
                    ]
                )[:24]
            )
            old = conn.execute(
                "select data from lab_results where exp=? and branch=? and kind='interview34' and json_extract(data,'$.id')=?",
                (experiment_id, branch_id, cue),
            ).fetchone()
            if old:
                return json.loads(old[0])
        if live:
            writable(conn)
            if (
                conn.execute(
                    "select count(*) from lab_results where exp=? and branch=? and r=? and kind='live34' and json_extract(data,'$.person')=?",
                    (experiment_id, branch_id, cutoff + 1, person_id),
                ).fetchone()[0]
                >= 6
            ):
                raise FisherLabError(
                    "INVALID_INPUT", "下一轮的本人访谈记忆已满，请先推进一轮。"
                )
        p_row = conn.execute(
            "SELECT profile_json FROM fl_profiles WHERE experiment_id = ? AND person_id = ?",
            (experiment_id, person_id),
        ).fetchone()
        if p_row is None:
            raise FisherLabError("INVALID_INPUT", f"未找到居民 {person_id}。")
        profile = next(p for p in frame["profiles"] if p["id"] == person_id)
        state = dict(frame["states"].get(person_id) or {})
        target_action = str(frame["policy"].get("target_action", "完成办理"))

        if modern and state["aware_at"] is None:
            target_action = "日常活动"
            if q_clean not in (
                "今天在忙什么？",
                "最近和谁交流过？",
                "什么变化会影响你？",
                "你公开说过什么？",
                "你现在怎么看？",
                "最早怎么知道的？",
                "为什么还没办？",
            ):
                raise FisherLabError(
                    "INVALID_INPUT", "尚未获知，只能选择中性快问，防止提前披露。"
                )
        # Strict cutoff filtering BEFORE retrieval
        scoped_rc = get_scoped_receipts(
            conn, experiment_id, branch_id, person_id=person_id, cutoff_round=cutoff
        )
        from .queries import with_delivered_sources

        scoped_rc = with_delivered_sources(
            frame, scoped_rc, allow_sources or not use_model
        )
        snap = facts.freeze(
            conn, experiment_id, branch_id, person_id, cutoff, frame, scoped_rc
        )
        if modern:
            snap["role"]["own_history"] = frame["social"]["mem"].get(person_id, [])[-5:]
            snap["role"]["daily"] = [
                m
                for m in frame["social"]["log"].get("delivered", [])
                if m["target"] == person_id
            ]
        if (
            use_model
            and conn.execute(
                "select 1 from person_static where experiment_id=? limit 1",
                (experiment_id,),
            ).fetchone()
        ):
            raise FisherLabError("ACCESS_DENIED", "实录人口禁止外发。")
        mem_rep = engine_dispatch(
            {
                "protocol": "WFL/1.0",
                "request_id": f"iv-mem-{secrets.token_hex(4)}",
                "op": "fl_memory",
                "payload": {
                    "person_state": {"id": person_id, **state},
                    "scoped_receipts": scoped_rc,
                    "query": q_clean,
                    "cutoff_round": cutoff,
                    "limit": 6,
                },
            }
        )
        if not mem_rep.get("ok"):
            raise FisherLabError(
                "INVALID_INPUT",
                f"记忆检索失败：{mem_rep.get('error', {}).get('message', '')}",
            )
        mem_data = mem_rep["data"]

        # Sync resident's visible history (<= cutoff) into local SQLite + NumPy hybrid RAG
        # and run semantic retrieval BEFORE deciding reflection/speech.
        from . import rag_memory
        from .queries import lineage as _lineage

        own_actions_ext = []
        for _br, _cut in _lineage(conn, experiment_id, branch_id, cutoff):
            for _row in conn.execute(
                "SELECT round, decision_id, choice_json FROM fl_choices "
                "WHERE experiment_id=? AND branch_id=? AND person_id=? AND round<=?",
                (experiment_id, _br, person_id, _cut),
            ):
                _parsed = json.loads(_row[2])
                _ch = _parsed.get("chosen") or {}
                own_actions_ext.append(
                    dict(
                        round=_row[0],
                        id=_row[1],
                        communication=_ch.get("communication", "silent"),
                        text=_ch.get("text", ""),
                        service=_ch.get("service_action", "none"),
                        private_reflection=str(
                            _parsed.get("private_reflection")
                            or _ch.get("private_reflection")
                            or (_parsed.get("proposal") or {}).get("reason")
                            or ""
                        ),
                    )
                )
        live_rows = []
        if modern:
            for _lr in conn.execute(
                "SELECT data FROM lab_results WHERE exp=? AND branch=? AND kind='live34' AND r<=? AND json_extract(data,'$.person')=?",
                (experiment_id, branch_id, cutoff, person_id),
            ):
                live_rows.append(json.loads(_lr[0]))

        conn.execute("BEGIN IMMEDIATE")
        try:
            rag_memory.sync_person_memory(
                conn,
                experiment_id=experiment_id,
                branch_id=branch_id,
                person_id=person_id,
                cutoff_round=cutoff,
                frame=frame,
                receipts=scoped_rc,
                own_actions=own_actions_ext,
                live_notes=live_rows,
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        allowed_ev_ids = (
            {snap["role"]["state_id"]}
            | {a["id"] for a in snap["role"]["actions"]}
            | {r["receipt_id"] for r in scoped_rc if r.get("receipt_id")}
            | {ln["id"] for ln in live_rows if ln.get("id")}
        )
        rag_result = rag_memory.retrieve_rag_memory(
            conn,
            experiment_id=experiment_id,
            branch_id=branch_id,
            person_id=person_id,
            query=q_clean,
            cutoff_round=cutoff,
            limit=8,
            allowed_evidence_ids=allowed_ev_ids,
        )
        voice_card = rag_memory.make_voice_card(profile, state, q_clean)
        deep_reflection = rag_memory.build_rule_deep_reflection(
            snap["role"], rag_result, q_clean
        )

        # Load/create snapshot-bound thread & last 4 turns
        th = conn.execute(
            "SELECT thread_id FROM fl_interview_threads WHERE experiment_id = ? AND branch_id = ? AND person_id = ? AND snapshot_digest = ?",
            (experiment_id, branch_id, person_id, snap_digest),
        ).fetchone()
        if th is None:
            thread_id = f"th-{secrets.token_hex(6)}"
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO fl_interview_threads (thread_id, experiment_id, branch_id, person_id, cutoff_round, snapshot_digest, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    thread_id,
                    experiment_id,
                    branch_id,
                    person_id,
                    cutoff,
                    snap_digest,
                    now_iso(),
                ),
            )
            conn.execute("COMMIT")
            recent_turns: list[dict[str, str]] = []
            next_turn_no = 1
        else:
            thread_id = str(th["thread_id"])
            prev = conn.execute(
                "SELECT turn_no, question, answer,facts_json FROM fl_interview_turns WHERE thread_id = ? ORDER BY turn_no DESC LIMIT 4",
                (thread_id,),
            ).fetchall()
            recent_turns = [
                {"q": r["question"], "a": r["answer"]}
                for r in reversed(prev)
                if json.loads(r["facts_json"]).get("outbound")
                and (not live or json.loads(r["facts_json"]).get("live"))
                and (allow_sources or not json.loads(r["facts_json"]).get("sources"))
            ]
            max_row = conn.execute(
                "SELECT MAX(turn_no) AS m FROM fl_interview_turns WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            next_turn_no = int(max_row["m"] or 0) + 1
    finally:
        conn.close()

    # Decide rule vs model interview (external network call strictly outside DB lock!)
    source = "rule"
    answer_text = ""
    evidence_ids: list[str] = []
    uncertainty = "medium"
    warning_zh = ""

    ref_task_id = None
    if use_model and provider is not None and provider.configured:
        from .announcement import brief
        from ..deepseek_provider import input_bound, build_fl_interview_messages
        from .scheduler import metered

        kwargs = dict(
            question=q_clean,
            role_brief=brief(resident_context(profile, state)["role_brief"], state),
            cutoff_round=cutoff,
            service_state=state["service_state"],
            memory_items=mem_data["items"],
            recent_turns=recent_turns,
        )
        structured = hasattr(provider, "exception")
        if structured:
            # Step 1 (Deep Interview): dedicated independent reflect() step grounded in RAG memories.
            ref_msgs = facts.reflect_messages(snap, q_clean, rag_result, recent_turns)
            ref_task_id = (
                f"ivr-{thread_id}-t{next_turn_no}-"
                + payload_digest([q_clean, allow_sources, provider.model, "reflect"])[:14]
            )
            try:
                ref_obj = metered(
                    db_path,
                    experiment_id,
                    branch_id,
                    cutoff,
                    "interview",
                    person_id,
                    ref_task_id,
                    provider,
                    (input_bound(ref_msgs), payload_digest(ref_msgs), ref_msgs),
                    lambda: facts.reflect_call(
                        provider, snap, rag_result, q_clean, recent_turns
                    ),
                )
                if isinstance(ref_obj, dict) and ref_obj.get("source") == "model_reflect":
                    deep_reflection = ref_obj
            except FisherLabError as err:
                # Only a settled formatting failure permits a local reflection.
                # Unknown charges, access failures and budget stops must stop the interview.
                if err.code != "REJECTED":
                    raise
                with closing(connect_fl(db_path)) as probe:
                    rejected = probe.execute(
                        "select reason_code from fl_jobs where experiment_id=? and task_id=? and status='REJECTED'",
                        (experiment_id, ref_task_id),
                    ).fetchone()
                if not rejected or rejected[0] != "invalid_output":
                    raise
        extra_ids = set(rag_result.get("evidence_ids") or ())
        extra_texts = {}
        for _it in (rag_result.get("items") or []):
            for _eid in (_it.get("evidence_ids") or []):
                extra_texts[_eid] = extra_texts.get(_eid, "") + " " + str(_it.get("text", ""))
        # Step 2 (Speak): decoupled natural voice prompt using deep_reflection + voice_card + relative-time RAG.
        msgs = (
            facts.messages(
                snap,
                q_clean,
                mem_data["items"],
                recent_turns,
                rag_result=rag_result,
                voice_card=voice_card,
                reflection=deep_reflection,
            )
            if structured
            else build_fl_interview_messages(**kwargs)
        )
        task_id = (
            f"iv-{thread_id}-t{next_turn_no}-"
            + payload_digest([q_clean, allow_sources, provider.model])[:16]
        )
        obj = metered(
            db_path,
            experiment_id,
            branch_id,
            cutoff,
            "interview",
            person_id,
            task_id,
            provider,
            (input_bound(msgs), payload_digest(msgs), msgs),
            lambda: (
                facts.call(
                    provider,
                    msgs,
                    snap,
                    mem_data["items"],
                    extra_allowed_ids=extra_ids,
                    extra_texts=extra_texts,
                )
                if structured
                else getattr(provider, "interview", provider.generate_fl_interview)(
                    **kwargs
                )
            ),
        )
        answer_text = obj["answer"]
        evidence_ids = list(obj["evidence_ids"])
        uncertainty = obj["uncertainty"]
        import os

        source = (
            "mock"
            if os.getenv("FISHERLAB_PROFILE") == "qa"
            else getattr(provider, "vendor", "deepseek")
        )
    elif use_model:
        raise FisherLabError("INVALID_INPUT", "模型凭证未配置。")

    if modern and not use_model and q_clean in ("今天在忙什么？", "最近和谁交流过？"):
        daily = snap["role"]["daily"]
        answer_text = (
            (
                "刚才收到"
                + daily[0]["sender"]
                + "发来的话：「"
                + daily[0]["text"]
                + "」。"
            )
            if daily
            else "这两天没啥特别的私信，就平常过日子。"
        )
        evidence_ids = [daily[0]["id"]] if daily else [snap["role"]["state_id"]]
    if not answer_text:
        res_pair = facts.answer(
            snap["role"],
            q_clean,
            rag_result=rag_result,
            reflection=deep_reflection,
        ) or _rule_interview_answer(
            question=q_clean,
            profile=profile,
            state=state,
            mem_result=mem_data,
            cutoff_round=cutoff,
            target_action=target_action,
            rag_result=rag_result,
            reflection=deep_reflection,
        )
        answer_text, evidence_ids, uncertainty = res_pair
        source = "rule" if not warning_zh else "rule_fallback"

    rag_audit = {
        "mode": rag_result.get("mode"),
        "embed_model": rag_result.get("embed_model"),
        "dim": rag_result.get("dim", 0),
        "intent": rag_result.get("intent"),
        "omitted_n": rag_result.get("omitted_n", 0),
        "hits": [
            {
                "doc_id": it["doc_id"],
                "layer": it["layer"],
                "round": it["round"],
                "vector_sim": it.get("vector_sim"),
                "bigram_sim": it.get("bigram_sim"),
                "score": it.get("score"),
            }
            for it in (rag_result.get("items") or [])
        ],
    }

    facts_summary = {
        "snapshot": snap,
        "stance": snap["role"]["stance"],
        "provider": getattr(provider, "vendor", "offline") if use_model else "offline",
        "model": provider.model if use_model else None,
        "task": task_id if use_model else None,
        "thinking_policy": "on" if use_model else "NOT_APPLICABLE",
        "outbound": use_model,
        "sources": allow_sources or not use_model,
        "rationale": obj.get("fictional_in_character_rationale", "")
        if use_model
        else "",
        "unknown": obj.get("unknown", False)
        if use_model
        else uncertainty == "no_record",
        "aware_at": state.get("aware_at"),
        "service_state": state.get("service_state", "none"),
        "blocked_reason": state.get("blocked_reason"),
        "cutoff_round": cutoff,
        "memory_items_count": len(mem_data.get("items") or []),
        "evidence_ids_verified": evidence_ids,
        "rag": rag_audit,
        "reflection": deep_reflection,
        "voice_card": voice_card,
        "note_zh": (
            "自述与系统事实分栏保存，追访不写回模拟世界。"
            if use_model
            else "离线规则追访（未调用付费模型），按本地 RAG 记忆与约束生成。"
        ),
    }

    if modern:
        facts_summary.update(
            live=live,
            cue=cue,
            effective=cutoff + 1 if live else None,
            note_zh="下一轮私有输入，研究者干预" if live else "历史快照观察",
        )
    conn2 = connect_fl(db_path)
    try:
        conn2.execute("BEGIN IMMEDIATE")
        conn2.execute(
            """
            INSERT INTO fl_interview_turns (
                thread_id, turn_no, question, answer, source, uncertainty,
                evidence_ids_json, facts_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                thread_id,
                next_turn_no,
                q_clean,
                answer_text,
                source,
                uncertainty,
                json.dumps(evidence_ids, ensure_ascii=False),
                json.dumps(facts_summary, ensure_ascii=False),
                now_iso(),
            ),
        )
        if use_model:
            conn2.execute(
                "update fl_jobs set status='APPLIED' where experiment_id=? and task_id=? and status='VALIDATED'",
                (experiment_id, task_id),
            )
            if ref_task_id:
                conn2.execute(
                    "update fl_jobs set status='APPLIED' where experiment_id=? and task_id=? and status='VALIDATED'",
                    (experiment_id, ref_task_id),
                )
        if modern:
            if live:
                writable(conn2)
            fee = (
                conn2.execute(
                    "select status,actual_micro_cny from fl_jobs where experiment_id=? and task_id=?",
                    (experiment_id, task_id),
                ).fetchone()
                if use_model
                else None
            )
            record = dict(
                id=cue,
                run=experiment_id,
                branch=branch_id,
                person=person_id,
                round=cutoff,
                live=live,
                effective=cutoff + 1 if live else None,
                thread_id=thread_id,
                turn_no=next_turn_no,
                question=q_clean,
                answer=answer_text,
                source=source,
                evidence_ids=evidence_ids,
                time=now_iso(),
                snapshot_digest=snap_digest,
                input_digest=payload_digest([snap, q_clean, recent_turns]),
                model=facts_summary["model"],
                billing=list(fee) if fee else ["offline", 0],
            )
            conn2.execute(
                "insert into lab_results values(?,?,?,?,?,?)",
                (
                    experiment_id,
                    branch_id,
                    cutoff,
                    "interview34",
                    record["time"],
                    json.dumps(record),
                ),
            )
            if live:
                note = dict(
                    id=cue,
                    person=person_id,
                    round=cutoff,
                    question=q_clean,
                    answer=answer_text[:240],
                    source="研究者实时访谈",
                )
                conn2.execute(
                    "insert into lab_results values(?,?,?,?,?,?)",
                    (
                        experiment_id,
                        branch_id,
                        cutoff + 1,
                        "live34",
                        record["time"],
                        json.dumps(note),
                    ),
                )
        conn2.execute("COMMIT")
    finally:
        conn2.close()

    return {
        "thread_id": thread_id,
        "turn_no": next_turn_no,
        "snapshot_digest": snap_digest,
        "cutoff_round": cutoff,
        "question": q_clean,
        "answer": answer_text,
        "source": source,
        "uncertainty": uncertainty,
        "evidence_ids": evidence_ids,
        "facts": facts_summary,
        "memory_items": mem_data.get("items") or [],
        "rag": rag_audit,
        "reflection": deep_reflection,
        "warning_zh": warning_zh,
    }
