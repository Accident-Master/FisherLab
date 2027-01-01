"""Durable per-person results. One non-renewable send claim per attempt."""

import os, time, json, threading
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from .schema import connect_fl
from .queries import get_scoped_receipts, lineage
from .commands import FisherLabError, payload_digest
from .budget import (
    reserve_job_budget,
    finalize_job_budget,
    StartRateLimiter,
)
from ..deepseek_provider import (
    input_bound,
    build_fl_decision_messages,
    estimate_cost_micro_cny,
)

from . import recovery as rt, capability as cap

LIMITER = StartRateLimiter()
SLOTS = threading.BoundedSemaphore(4)


def metered(
    db,
    exp,
    branch,
    r,
    kind,
    pid,
    key,
    provider,
    estimate,
    invoke,
    *,
    limiter=LIMITER,
    stop=None,
    stream=None,
    proposal=None,
    retry_policy=None,
):
    if not provider or not provider.configured:
        raise FisherLabError("INVALID_INPUT", "请先配置模型。")
    size, digest = estimate[:2]
    meta = getattr(provider, "metadata", {})
    output = (
        cap.output_limit(provider, kind)
        if hasattr(provider, "exception")
        else (
            3072
            if kind == "interview"
            else min(
                provider.max_output_tokens,
                768 if kind in ("survey", "report") else 512,
            )
        )
    )
    base = dict(
        scope=getattr(provider, "authorized_scope", {}),
        kind=kind,
        pid=pid,
        round=r,
        policy=retry_policy or rt.POLICY,
        requested=provider.model,
        provider=meta,
        payload_hash=digest,
    )
    if hasattr(provider, "exception"):
        if provider.vendor == "qwen" and kind == "decision":
            size += 150
        base.update(cap.preflight(provider, kind, size, output))
    elif size > getattr(provider, "context_limit", 32768):
        raise FisherLabError("INVALID_INPUT", "上下文超限")
    frozen = json.dumps(
        {"parameters": base, "input": estimate[2] if len(estimate) > 2 else digest},
        ensure_ascii=False,
        sort_keys=True,
    )
    digest = payload_digest(frozen)
    price = (
        provider.estimate_cost(size, output)
        if hasattr(provider, "estimate_cost")
        else estimate_cost_micro_cny(
            size, output, provider.in_price, provider.out_price
        )
    )
    from . import decision_wire
    short = (proposal is not None and len(estimate) > 2 and isinstance(estimate[2],list)
             and estimate[2][0]["content"].startswith(decision_wire.FORMAT))
    gate = rt.gate(provider)
    deadline = time.time() + 120
    while True:
        with closing(connect_fl(db)) as c:
            old = c.execute(
                "select * from fl_jobs where experiment_id=? and task_id=?", (exp, key)
            ).fetchone()
            last = rt.pending(c, exp, key)
            if old and old["input_digest"] != digest:
                raise FisherLabError("CONFLICT", "冻结的请求、模型、价格或授权不一致。")
            if old and old["status"] in ("APPLIED", "VALIDATED"):
                return json.loads(old["result_json"])
            previous = json.loads(last["meta"]) if last else {}
            if old and not previous.get("auto") and not rt.permit(c, exp, key, old):
                if old["status"] != "REJECTED":
                    raise FisherLabError(
                        "PROVIDER_UNKNOWN", "已发送或费用待核，不自动重复。"
                    )
                raise FisherLabError("REJECTED", old["detail_zh"] + " 本轮等待处理。")
            if not old and meta and not getattr(gate, "loaded", False):
                target = c.execute(
                    "select max(json_extract(meta,'$.cool')) from fl_attempts where experiment_id=? and event='finish' and json_extract(meta,'$.requested')=?",
                    (exp, provider.model),
                ).fetchone()[0]
                if target:
                    gate.cool = max(gate.cool, target)
                gate.loaded = True
        n = (last["attempt"] if last else 0) + 1
        rt.pause(previous.get("due", 0), deadline, provider, stop, stream, pid)
        rt.check(provider, stop)
        if limiter is not LIMITER:
            limiter.acquire()
        if not hasattr(provider, "exception") and limiter is LIMITER:
            limiter.acquire()
        repair_hint = (
            str(previous.get("repair_hint", ""))[:380]
            if previous.get("repair") and previous.get("repair_hint")
            else ""
        )
        if proposal is not None and previous.get("reason") == "invalid_output":
            from .social import repair_prompt, routing_hint

            if short:
                repair_hint = routing_hint(proposal, repair_hint, compact=True) or (repair_hint[:170] or "JSON格式不正确") + "。只输出原9个键，move完整照抄菜单值。via是数组，只选本话题最相关的0到3个序号，严禁列出4个及以上。"
            else:
                repair_hint = repair_prompt(proposal, repair_hint or "JSON结构无效")
        reserve_size = size + (
            len(repair_hint.encode("utf8")) + 120 if repair_hint else 0
        )
        reserve_price = (
            provider.estimate_cost(reserve_size, output)
            if hasattr(provider, "estimate_cost")
            else estimate_cost_micro_cny(
                reserve_size, output, provider.in_price, provider.out_price
            )
        )
        gate.enter(reserve_size + output, provider, deadline, stop, burst=short)
        ctx = dict(
            base,
            attempt=n,
            attempt_id=payload_digest([exp, key, n]),
            repair=previous.get("repair", 0),
            started=time.time(),
            **({"repair_hint": repair_hint} if repair_hint else {}),
        )
        if proposal is not None:
            ctx["proposal_format"] = 2
            if short:
                ctx["choice_wire"] = decision_wire.VERSION
        out = None
        try:
            rt.check(provider, stop)
            # Pending peak-price reservations can temporarily exceed free cash.
            # Wait locally for settlement; do not start a second billed attempt.
            while True:
                status, existing = reserve_job_budget(
                    db,
                    experiment_id=exp,
                    branch_id=branch,
                    round_num=r,
                    task_id=key,
                    task_kind=kind,
                    person_id=pid,
                    input_digest=digest,
                    model=provider.model,
                    est_input_tokens=reserve_size,
                    est_output_tokens=output,
                    reserve_micro_cny=reserve_price,
                    metadata=meta,
                    attempt=ctx,
                    frozen=frozen,
                )
                if (not short or status != "BUDGET_LIMIT"
                        or not existing.get("in_flight")
                        or existing["remaining"] + existing["in_flight"] < reserve_price
                        or time.time() + 0.2 >= deadline):
                    break
                rt.check(provider, stop)
                time.sleep(0.15)
                ctx["started"] = time.time()
            if status == "REPLAY":
                return json.loads(existing["result_json"])
            if status == "BUDGET_LIMIT":
                raise FisherLabError(
                    status,
                    f"余额 ¥{existing['remaining'] / 1e6:.6f}，下一笔需预留 ¥{reserve_price / 1e6:.6f}，差 ¥{(reserve_price - existing['remaining']) / 1e6:.6f}。",
                )
            if status != "PROCEED":
                raise FisherLabError("PROVIDER_UNKNOWN", "已被领取或冻结，不重发。")
            tok = cap.CURRENT.set(ctx if hasattr(provider, "exception") else None)
            try:
                from ..deepseek_provider import ProviderCallOutcome

                try:
                    rt.check(provider, stop)
                except FisherLabError:
                    out = ProviderCallOutcome(
                        "fallback",
                        "rule",
                        None,
                        "revoked",
                        False,
                        0,
                        0,
                        0,
                        detail="授权已撤回。",
                    )
                if not out:
                    out = invoke()
            except Exception:
                out = ProviderCallOutcome(
                    "fallback",
                    "rule",
                    None,
                    "interrupted",
                    True,
                    size,
                    output,
                    price / 1e6,
                    cost_micro_cny=reserve_price,
                    usage_estimated=True,
                    detail="发送中断，费用待核。",
                )
            finally:
                cap.CURRENT.reset(tok)
        finally:
            if out:
                if out.reason == "rate_limit" and getattr(provider, "fixed_glm", False):
                    ctx["retry_after"] = max(ctx.get("retry_after", 0), 12 if n == 1 else 30)
                gate.leave(
                    out.reason,
                    ctx.get("retry_after", 0),
                    out.detail,
                    out.status == "ok",
                    burst=short,
                )
            else:
                gate.leave()
        success = out.status == "ok" and out.intent is not None
        state = (
            "VALIDATED" if success else "UNKNOWN" if out.billing_unknown else "REJECTED"
        )
        reason = out.reason
        repair = reason in rt.REPAIR and ctx["repair"] < base["policy"]["repair"]
        auto = (
            reason == "revoked"
            or state == "REJECTED"
            and (reason in rt.SAFE or repair)
            and n < base["policy"]["attempts"]
            and kind != "probe"
            and hasattr(provider, "exception")
        )
        if repair:
            ctx["repair"] += 1
        delay = rt.jitter() * 2 ** min(n - 1, 1) if auto else 0
        ctx.update(
            auto=auto,
            cool=gate.cool,
            due=max(gate.cool, time.time() + max(delay, ctx.get("retry_after", 0))),
            ms=round((time.time() - ctx["started"]) * 1000),
        )
        settled = finalize_job_budget(
            db,
            experiment_id=exp,
            task_id=key,
            status=state,
            origin=(
                "mock"
                if os.getenv("FISHERLAB_PROFILE") == "qa"
                else getattr(provider, "vendor", "deepseek")
            )
            if success
            else "technical_error",
            actual_model=out.actual_model,
            reason_code=reason,
            detail_zh=out.detail,
            input_tokens=out.input_tokens,
            output_tokens=out.output_tokens,
            actual_micro_cny=reserve_price
            if out.billing_unknown
            else out.cost_micro_cny,
            usage_estimated=out.usage_estimated,
            cache_hit_tokens=getattr(out, "cache_hit_tokens", None),
            tariff=getattr(out, "tariff", None),
            result_json=json.dumps(out.intent, ensure_ascii=False) if success else None,
            attempt=ctx,
        )
        if settled is False:
            raise FisherLabError("PROVIDER_UNKNOWN", "迟到结果仅登记回执。")
        with closing(connect_fl(db)) as c:
            c.execute(
                "insert or replace into fl_task_times values(?,?,?)",
                (exp, key, ctx["ms"]),
            )
        if success:
            return out.intent
        if not auto or reason == "revoked":
            raise FisherLabError(
                "PROVIDER_UNKNOWN" if out.billing_unknown else "REJECTED",
                out.detail or "未能生成一致回答。",
            )
        if stream and ctx["due"] <= deadline:
            stream.emit("retry", pid, seconds=int(ctx["due"] - time.time()) + 1)


def _can_fill(db, exp, key):
    with closing(connect_fl(db)) as c:
        row = c.execute(
            "select reason_code from fl_jobs where experiment_id=? and task_id=? and status='REJECTED'",
            (exp, key),
        ).fetchone()
        return row and row[0] in rt.SAFE | rt.REPAIR


def dispatch_tasks(
    db,
    exp,
    b,
    r,
    plan,
    provider,
    *,
    memories,
    sources,
    limiter,
    progress,
    concurrency,
    mock,
    allow_fallback,
    frame,
    skip_invalid=False,
):
    tasks = plan["model_tasks"]
    result = {}
    stream = progress.get("channel")
    job_ids = {
        t["person_id"]: payload_digest(
            [exp, b, r, "decision", t["person_id"], plan["plan_digest"]]
        )
        for t in tasks
    }
    if stream:
        stream.emit(
            "round_started",
            total=len(tasks),
            edges=[
                [d["source_id"], d["recipient_id"]]
                for d in plan["deliveries"]
                if d.get("channel") != "service"
            ],
        )
    if not tasks:
        return result
    if mock and os.getenv("FISHERLAB_PROFILE") != "qa":
        raise FisherLabError("ACCESS_DENIED", "仅限测试")
    progress.update(total=len(tasks), done=0, active=0, failed=0)
    stop = progress.setdefault("stop", threading.Event())
    errors = []

    structured = "views" in plan and (
        getattr(provider, "vendor", "") in ("deepseek", "qwen")
        or getattr(provider, "metadata", {}).get("preset") == "glm_flash"
    )
    retry_policy = rt.POLICY
    frozen = {}
    if structured:
        if frame["social"]["plan"].get("decision_retry") == rt.SOCIAL_POLICY:
            retry_policy = rt.SOCIAL_POLICY
        # An existing task must reproduce its exact frozen input, including the
        # original prompt. Only the separate retry hint may be updated.
        with closing(connect_fl(db)) as c:
            frozen = dict(c.execute(
                "select j.task_id,json_extract(i.body,'$.parameters.payload_hash') "
                "from fl_jobs j join fl_inputs i using(experiment_id,task_id) "
                "where j.experiment_id=? and j.branch_id=? and j.round=? and j.task_kind='decision'",
                (exp, b, r),
            ))

    def one(original):
        task = dict(original)
        pid = task["person_id"]
        if stream:
            stream.emit(
                "task_started",
                pid,
                getattr(provider, "vendor", "mock"),
                task_id=job_ids[pid],
            )
        from . import social

        modern = "views" in plan
        if modern:
            task = dict(plan["views"]["bank"][pid])
            if not memories:
                task.update(memory=[], interventions=[])
            if task["aware"] and memories and sources and frame.get("frozen_sources"):
                from wfl_engine.fisherlab.memory import retrieve_policy_documents

                with closing(connect_fl(db)) as c:
                    history = get_scoped_receipts(
                        c, exp, b, person_id=pid, cutoff_round=r - 1
                    )
                delivered = [
                    m["text"].removeprefix("资料索引 ")
                    for m in [*history, *task["incoming"]]
                    if m.get("source_id", m.get("sender")) == "institution"
                    and m["text"].startswith("资料索引 ")
                ]
                if delivered:
                    task["sources"] = retrieve_policy_documents(
                        frame["frozen_sources"],
                        task["action"],
                        as_of=frame["policy"]["as_of"],
                        for_resident=True,
                        delivered_doc_ids=delivered,
                    )["items"]
        if mock:
            return {"source": "mock", "decision": mock(task)}
        if memories and not modern:
            from wfl_engine.fisherlab.memory import (
                retrieve_person_memory,
                retrieve_policy_documents,
            )

            with closing(connect_fl(db)) as c:
                rc = get_scoped_receipts(c, exp, b, person_id=pid, cutoff_round=r - 1)
                task["recent_choices"] = []
                for br, cap in lineage(c, exp, b, r - 1):
                    note = c.execute(
                        "select summary_text from fl_memory_notes where experiment_id=? and branch_id=? and person_id=? and cutoff_round<=? order by cutoff_round desc limit 1",
                        (exp, br, pid, cap),
                    ).fetchone()
                    if note:
                        task.setdefault("summary", note[0])
                    task["recent_choices"] += [
                        json.loads(x[0])["chosen"]
                        for x in c.execute(
                            "select choice_json from fl_choices where experiment_id=? and branch_id=? and person_id=? and round<=? order by round desc limit 3",
                            (exp, br, pid, cap),
                        )
                    ]
                task["recent_choices"] = task["recent_choices"][:3]
            task["memory"] = retrieve_person_memory(
                {"id": pid}, rc, task["target_action"], r - 1, 4
            )["items"]
            if sources:
                ids = [
                    x["text"].removeprefix("资料索引 ")
                    for x in rc
                    if x["source_id"] == "institution"
                    and x["text"].startswith("资料索引 ")
                ]
                ids.extend(
                    x["text"].removeprefix("资料索引 ")
                    for x in task["visible_receipts"]
                    if x["sender"] == "institution"
                    and x["text"].startswith("资料索引 ")
                )
                task["sources"] = retrieve_policy_documents(
                    frame["frozen_sources"],
                    task["target_action"],
                    as_of=frame["policy"]["as_of"],
                    for_resident=True,
                    delivered_doc_ids=ids,
                )["items"]
        from . import decision_wire
        msgs = (
            decision_wire.messages(task) if short else
            social.messages(task, structured=structured)
            if modern
            else build_fl_decision_messages(
                task, allow_memories=memories, allow_sources=sources
            )
        )
        key = payload_digest([exp, b, r, "decision", pid, plan["plan_digest"]])
        if structured and key in frozen and frozen[key] != payload_digest(msgs):
            # Rehydrate the exact frozen prompt verbatim only if its digest matches
            # fl_inputs.parameters.payload_hash; scope/model/price checks stay strict.
            with closing(connect_fl(db)) as c:
                saved_row = c.execute(
                    "select body from fl_inputs where experiment_id=? and task_id=?",
                    (exp, key),
                ).fetchone()
            saved_inp = json.loads(saved_row[0]).get("input") if saved_row else None
            if isinstance(saved_inp, list) and payload_digest(saved_inp) == frozen[key]:
                msgs = saved_inp
            else:
                msgs = social.messages(task)
        if skip_invalid:
            with closing(connect_fl(db)) as c:
                invalid = c.execute(
                    "SELECT 1 FROM fl_jobs WHERE experiment_id=? AND task_id=? AND status='REJECTED' AND reason_code='invalid_output'",
                    (exp, key),
                ).fetchone()
            if invalid:
                return {"source": "rule_fallback", "decision": {}}
        intent = metered(
            db,
            exp,
            b,
            r,
            "decision",
            pid,
            key,
            provider,
            (input_bound(msgs), payload_digest(msgs), msgs),
            lambda: (
                social.invoke(provider, msgs, task, frame["policy"])
                if modern
                else getattr(provider, "decide", provider.generate_fl_decision)(
                    task, allow_memories=memories, allow_sources=sources
                )
            ),
            limiter=limiter or LIMITER,
            proposal=task if structured else None,
            retry_policy=retry_policy,
            stop=stop,
            stream=stream,
        )
        with closing(connect_fl(db)) as c:
            origin = c.execute(
                "select origin from fl_jobs where experiment_id=? and task_id=?",
                (exp, key),
            ).fetchone()[0]
        return {
            "source": origin,
            "decision": intent,
        }

    with closing(connect_fl(db)) as c:
        prior = {
            a[0]
            for a in c.execute(
                "select person_id from fl_jobs where experiment_id=? and branch_id=? and round=? and task_kind='decision' and status='VALIDATED'",
                (exp, b, r),
            )
        }
    from . import decision_wire
    short = (structured and getattr(provider,"vendor","")=="deepseek"
             and frame["social"]["plan"].get("decision_format")==decision_wire.VERSION)
    it = iter(sorted(tasks, key=lambda d: d["person_id"] not in prior))
    size = min(
        min(8,max(1,concurrency)) if short else 4,
        max(
            1,
            concurrency * 2
            if hasattr(provider, "exception") and concurrency > 1
            else concurrency,
        ),
    )
    with ThreadPoolExecutor(size) as executor:
        pending = {}
        while True:
            while (
                not stop.is_set()
                and len(pending) < size
                and (not errors or allow_fallback)
            ):
                task = next(it, None)
                if not task:
                    break
                pending[executor.submit(one, task)] = task["person_id"]
            progress["active"] = len(pending)
            if not pending:
                break
            for future in wait(pending, return_when=FIRST_COMPLETED).done:
                pid = pending.pop(future)
                try:
                    result[pid] = future.result()
                    src = result[pid]["source"]
                    if src != "rule_fallback":
                        progress["done"] += 1
                        if stream and not mock:
                            intent = result[pid]["decision"]
                            origin = src
                            stream.emit(
                                "decision_validated",
                                pid,
                                origin,
                                task_id=job_ids[pid],
                                status="validated",
                            )
                            stream.emit(
                                "feed_item",
                                pid,
                                origin,
                                task_id=job_ids[pid],
                                text=intent["text"][:160],
                                comm=intent["communication"],
                                thought=intent.get("private_reflection", "")[:160],
                                service=intent["service_action"],
                            )
                except FisherLabError as err:
                    errors.append(err)
                    progress["failed"] += 1
                    if (
                        allow_fallback
                        and err.code == "REJECTED"
                        and not rt.gate(provider).blocked
                        and not stop.is_set()
                        and _can_fill(db, exp, job_ids[pid])
                    ):
                        result[pid] = {"source": "rule_fallback", "decision": {}}
                    if err.code == "PROVIDER_UNKNOWN" or rt.gate(provider).blocked:
                        stop.set()
    if errors and (not allow_fallback or stop.is_set()):
        raise errors[0]
    if len(result) != len(tasks):
        raise FisherLabError(
            "INVALID_INPUT", "已暂停，本轮结果保留，继续时不重复发送。"
        )
    return result


def probe(db, exp, provider, cmd, limits, standalone=False):
    if standalone:
        from .budget import update_budget_limits

        update_budget_limits(db, exp, **limits)
    key = payload_digest([exp, "probe", cmd])
    metered(
        db,
        exp,
        "main",
        0,
        "probe",
        None,
        key,
        provider,
        (3500, payload_digest(["probe", provider.model])),
        getattr(provider, "probe", provider.probe_connection),
    )
    with closing(connect_fl(db)) as c:
        return dict(
            c.execute(
                "select actual_model,input_tokens,output_tokens,actual_micro_cny,status,cache_hit_tokens,tariff from fl_jobs left join fl_job_usage using(experiment_id,task_id) where experiment_id=? and task_id=?",
                (exp, key),
            ).fetchone()
        )
