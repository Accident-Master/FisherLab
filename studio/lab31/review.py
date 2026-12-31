"""Descriptive virtual study. Keep model-selected interpretation separate from computed evidence."""

from statistics import mean
from collections import defaultdict, Counter
import json
from education.fisherlab import outcomes, capability as cap
from education.fisherlab.queries import reconstruct_frame, lineage
from education.fisherlab.commands import payload_digest, FisherLabError
from education.fisherlab.scheduler import metered
from education.deepseek_provider import input_bound


def avg(xs):
    valid = [x for x in xs if x is not None]
    return dict(n=len(valid), value=round(mean(valid), 6) if valid else None)


def summarize(plan, base, fr, choices, r):
    group = defaultdict(list)
    attitudes = []
    gaps = []
    spoken = []
    support = []
    fixed = leak = ever = 0
    for who, st in fr["states"].items():
        m = outcomes.observation(plan, who, r, st, choices.get(who, {}), base[who])
        group["all"].append(m["y"])
        group[m["assignment"]].append(m["y"])
        if m["contaminated"]:
            leak += 1
        if st.get("fixed_stance"):
            fixed += 1
        ever += st.get("expressed_at") is not None
        if m["y_voice"] is not None:
            spoken.append(m["y_voice"])
        if m["y_public"] is not None:
            support.append(m["y_public"])
        if m["y_private"] is not None:
            gaps.append(int(m["y_private"] > 6000))
        attitudes.append(st["attitude_bp"])
    return dict(
        round=r,
        **{k: avg(group[k]) for k in ("all", "treatment", "control")},
        public=avg(support),
        private=avg(gaps),
        ever=ever,
        spoken=sum(spoken),
        fixed=fixed,
        leak=leak,
        distance=round(mean(abs(a - 5000) for a in attitudes), 2),
        hist=[
            sum(a < 4000 for a in attitudes),
            sum(4000 <= a <= 6000 for a in attitudes),
            sum(a > 6000 for a in attitudes),
        ],
    )


def diffusion_row(prev, fr, r, actual, speakers):
    """Replay the frozen contact gate only. Count deliveries from committed receipts."""
    from education.fisherlab import social

    adj = social.contact_graph(prev, r)
    pending = fr["pending_messages"]
    peer = [m for m in pending if m.get("target_id") != "institution"]
    speakers.update(m["sender_id"] for m in peer)
    first = Counter(a["source"] for a in fr["social"]["log"]["exposure"].values())
    routes = Counter()
    contacts = 0
    for m in prev["pending_messages"]:
        route = social.route(prev, r, m, adj)
        routes[route] += 1
        if route == "public":
            contacts += len(adj[m["sender_id"]])
        elif route in ("direct", "reply"):
            contacts += 1
    capped = sum(a["source_id"] != "institution" for a in fr["social"]["log"]["deferred"])
    public = sum(not m.get("target_id") for m in peer)
    replies = sum(m["kind"] == "reply" for m in peer)
    return dict(round=r, direct=first["direct"], indirect=first["indirect"],
                aware=sum(z.get("aware_at") is not None for z in fr["states"].values()),
                speakers=len(speakers), public=public, replies=replies,
                single=len(peer)-public-replies, desk=len(pending)-len(peer),
                no_path=routes["no_path"], missed=routes["no_contact"],
                contacts=contacts, delivered=actual, capped=capped)


def study(c, x, b, r):
    row = c.execute(
        "select * from fl_worlds where experiment_id=? and branch_id=?", (x, b)
    ).fetchone()
    cfg = json.loads(row["locked_config_json"])
    plan = cfg.get("research") or outcomes.contract(cfg)
    chain = list(reversed(list(lineage(c, x, b, r))))
    series = []
    mix = Counter()
    edges = []
    seen = {}
    paths = []
    paid = []
    iv = []
    surveys = []
    proofs = []
    prev, flow, speakers = None, [], set()
    for i in range(r + 1):
        br = next(k for k, cap in chain if cap >= i)
        fr = reconstruct_frame(c, x, br, i)
        if not i:
            base = fr["states"]
        decisions = {
            a[0]: json.loads(a[1])
            for a in c.execute(
                "select person_id,choice_json from fl_choices where experiment_id=? and branch_id=? and round=?",
                (x, br, i),
            )
        }
        mix.update(d["source"] for d in decisions.values())
        item = summarize(plan, base, fr, decisions, i)
        item["source_branch"] = br
        series.append(item)
        actual = 0
        for rec in c.execute(
            "select receipt_id,source_id,recipient_id,upstream_receipt_id,channel,kind from fl_receipts where experiment_id=? and branch_id=? and round=? order by receipt_id",
            (x, br, i),
        ):
            rid, src, dst, up, ch, kind = rec
            actual += ch == "social"
            parent = seen.get(up)
            seen[rid] = (src, dst, 1 + parent[2] if parent else 1)
            if ch == "social" and parent and parent[1] == src:
                edges.append((src, dst, seen[rid][2]))
                if (
                    parent[0] == "institution"
                    and kind == "relay"
                    and src in fr["network"]["brokers"]
                ):
                    paths.append(
                        dict(leader=src, to=dst, round=i, receipt=rid, upstream=up)
                    )
        if prev and "event_profile" in (prev.get("social") or {}).get("plan", {}):
            flow.append(diffusion_row(prev, fr, i, actual, speakers))
        prev = fr
    for br, cap in chain:
        paid.extend(
            json.loads(a[0])
            for a in c.execute(
                """select a.meta from fl_attempts a join fl_jobs j using(experiment_id,task_id) where j.experiment_id=? and branch_id=? and round<=? and event='finish' and task_kind='decision'""",
                (x, br, cap),
            )
        )
        proofs.extend(
            dict(a)
            for a in c.execute(
                "select round,stage,manifest_hash,plan_digest from fl_proofs where experiment_id=? and branch_id=? and round<=?",
                (x, br, cap),
            )
        )
    groups = defaultdict(list)
    for p in fr["profiles"]:
        pid = p["id"]
        y = outcomes.observation(
            plan, pid, r, fr["states"][pid], decisions.get(pid, {}), base[pid]
        )["y"]
        for k in ("occupation", "income_band", "community_id"):
            if k in p:
                groups[k + " / " + str(p[k])].append(y)
    for sv in c.execute(
        "select * from fl_surveys where experiment_id=? and branch_id=? and round<=? and status!='draft'",
        (x, b, r),
    ):
        sid = sv["survey_id"]
        cnt = json.loads(sv["estimate_json"] or "{}").get("counts", {})
        valid = c.execute(
            "select count(distinct person_id) from fl_survey_answers where survey_id=? and missing_reason is null and skip_reason is null and value_json is not null and value_json!='null'",
            (sid,),
        ).fetchone()[0]
        invited = c.execute(
            "select count(*) from fl_survey_invites where survey_id=?", (sid,)
        ).fetchone()[0]
        surveys.append(
            dict(
                version=sv["version"],
                round=sv["round"],
                invited=invited,
                responded=cnt.get("unit_response_n"),
                valid=valid,
            )
        )
    for t in c.execute(
        "select * from fl_interview_threads join fl_interview_turns using(thread_id) where experiment_id=? and branch_id=? and cutoff_round<=? order by cutoff_round desc,turn_no desc limit 12",
        (x, b, r),
    ):
        iv.append(
            dict(
                person=t["person_id"],
                round=t["cutoff_round"],
                question=t["question"],
                answer=t["answer"],
                source=t["source"],
                ids=json.loads(t["evidence_ids_json"]),
            )
        )
    out = dict(
        x=x,
        b=b,
        seed=row["seed"],
        mode=row["mode"],
        r=r,
        head=row["head_round"],
        plan=plan,
        n=len(base),
        series=series,
        sources=dict(mix),
        plans=fr["locked_plan"],
        proofs=proofs,
        groups={
            k: avg(a) for k, a in groups.items() if len(a) >= 5 and avg(a)["n"] >= 5
        },
        interviews=iv,
        surveys=surveys,
        edges=len(edges),
        max_depth=max([0] + [e[2] for e in edges]),
        paths=paths[:25],
        path_count=len(paths),
        attempts=len(paid),
        errors=sum(a["status"] != "VALIDATED" for a in paid),
        used=sum(a["cost"] for a in paid if not a["unknown"]),
        unknown=sum(a["reservation"] for a in paid if a["unknown"]),
    )
    if flow:
        out["diffusion"] = flow
    out["round_receipts"] = []
    for z in series[1:]:
        i = z["round"]
        src = Counter(
            a[0]
            for a in c.execute(
                "select source from fl_choices where experiment_id=? and branch_id=? and round=?",
                (x, z["source_branch"], i),
            )
        )
        calls = [a for a in paid if a["round"] == i]
        out["round_receipts"].append(
            dict(
                round=i,
                planned=cfg["model_per_round"] if row["mode"] == "hybrid" else 0,
                validated=sum(
                    n for key, n in src.items() if key not in ("rule", "rule_fallback")
                ),
                rules=src["rule"],
                fallback=src["rule_fallback"],
                silent=len(base) - z["spoken"],
                attempts=len(calls),
                reasons=dict(Counter(a["reason"] for a in calls if a.get("reason"))),
                used=sum(a["cost"] for a in calls if not a["unknown"]),
                held=sum(a["reservation"] for a in calls if a["unknown"]),
            )
        )
    out["evidence"] = payload_digest(
        [x, b, r, plan, series, out["plans"], mix, surveys, fr["digest"]]
    )
    out["saved"] = [
        json.loads(a[0])
        for a in c.execute(
            "select data from lab_results where exp=? and branch=? and r=? and kind in ('analysis','repeats') order by rowid desc",
            (x, b, r),
        )
        if json.loads(a[0]).get("evidence") == out["evidence"]
    ]
    out["expert_reports"] = [
        json.loads(a[0])
        for a in c.execute(
            "select data from lab_results where exp=? and branch=? and r=? and kind='expert_report' order by rowid desc",
            (x, b, r),
        )
        if json.loads(a[0]).get("evidence") == out["evidence"]
    ]
    return out


def repeats(report, frame, cfg, dispatch, j):
    if report["mode"] != "abm" or report["b"] != "main":
        raise FisherLabError("INVALID_INPUT", "重跑限离线主分支。")
    from education.fisherlab import records

    cards = frame["locked_plan"]
    levels = [0, 500, 1000, 2000] if any(a["id"] == "zealot" for a in cards) else [None]
    seeds = list(range(101, 106))
    results = []
    j.update(total=len(levels) * len(seeds))

    def call(op, **p):
        result = dispatch(
            dict(protocol="WFL/1.0", op=op, request_id="repeat", payload=p)
        )
        if not result["ok"]:
            raise FisherLabError("INVALID_INPUT", "重复实验条件不匹配。")
        return result["data"]

    for sd in seeds:
        source = frame["population_audit"].get("source", "legacy")
        pop = dict(n=cfg["n"], communities=cfg["communities"], source=source)
        if source == "CSS2023_RECORDS":
            pop["backgrounds"] = [
                records.projection(d) for d in records.sample(cfg["n"], sd)
            ]
        for level in levels:
            active = [
                dict(a, params=dict(a["params"], share=level))
                if a["id"] == "zealot"
                else a
                for a in cards
            ]
            fr = call(
                "fl_create",
                policy=cfg["policy"],
                population=pop,
                network=dict(kind=cfg["network_kind"], avg_degree=cfg["avg_degree"]),
                seed=sd,
                rounds=cfg["rounds"],
                mode="abm",
                locked_plan=active,
            )["initial_frame"]
            old = report["plan"]
            plan = outcomes.contract(
                dict(
                    cfg,
                    seed=sd,
                    at=old["at"],
                    scene=old["scene"],
                    design=old["design"],
                    outcome=old["primary"],
                    customWeight=old.get("custom_weight", 50),
                )
            )
            initial = fr["states"]
            s0 = summarize(plan, initial, fr, {}, 0)
            series = [s0["all"]]
            private_series = [s0["private"]]
            distance_series = [dict(n=len(initial), value=s0["distance"])]
            for i in range(1, report["r"] + 1):
                if j["stop"].is_set():
                    raise FisherLabError("PAUSED", "已停止重复实验。")
                kw = {}
                if plan["scene"] == "opinion":
                    kw["no_service"] = True
                if plan["design"] == "random" or plan["at"] > 1:
                    if i == 1:
                        kw["fixture_initial_targets"] = (
                            plan["targets"] if plan["at"] == 1 else []
                        )
                    if i == plan["at"] > 1:
                        if plan["design"] == "random":
                            if plan["targets"]:
                                kw["effective_interventions"] = [
                                    dict(
                                        kind="inst_targeted", target_ids=plan["targets"]
                                    )
                                ]
                        else:
                            kw["effective_interventions"] = [
                                dict(
                                    kind="inst_broadcast",
                                    reach_bp=cfg["policy"]["initial_reach_bp"],
                                )
                            ]
                prepared = call("fl_prepare", frame=fr, next_round=i, **kw)
                res = call("fl_commit", frame=fr, plan=prepared)
                fr = res["next_frame"]
                sr = summarize(
                    plan,
                    initial,
                    fr,
                    {d["person_id"]: d for d in res["decisions"]},
                    i,
                )
                series.append(sr["all"])
                private_series.append(sr["private"])
                distance_series.append(dict(n=len(fr["states"]), value=sr["distance"]))
            results.append(
                dict(
                    seed=sd,
                    share=level,
                    series=series,
                    private_series=private_series,
                    distance_series=distance_series,
                )
            )
            j["done"] += 1
    return dict(kind="repeats", results=results, evidence=report["evidence"])


NOTES = {
    "spillover": "网络传播可能污染对照组，分组差异不能直接归为政策效果。",
    "selection": "公开表达者有自选择，表达者中的支持比例不能代表全体。",
    "uncertainty": "所得差异仅描述当前虚拟机制。需要更多种子和反例验证。",
    "measurement": "规则代理指标对定义敏感，可用独立问卷检验测量差异。",
    "competition": "接触机会、网络结构和服务约束均可能解释观察结果。",
}


def analyze(db, report, p):
    x, b, r = report["x"], report["b"], report["r"]
    evidence = [
        dict(
            k=i["round"],
            mean=i["all"],
            exposed=i["treatment"],
            control=i["control"],
            leak=i["leak"],
        )
        for i in report["series"]
    ]
    inputs = dict(
        series=evidence,
        mechanisms=[x["id"] for x in report["plans"]],
        sources=report["sources"],
        missing=report["n"] - evidence[-1]["mean"]["n"],
        survey=report["surveys"],
        indicator=report["plan"]["primary"],
        options=NOTES,
    )
    msgs = [
        dict(
            role="system",
            content='按模拟指标选择最值得讨论的两个观察轮次，以及两项最相关的研究局限。仅返回 JSON {"rounds":[两个不同轮号],"notes":[两个不同的 options 键]}。不得增加无依据数字或引语。',
        ),
        dict(role="user", content=json.dumps(inputs, ensure_ascii=False)),
    ]

    max_out = cap.output_limit(p, "report") if hasattr(p, "exception") else 768
    report_spec = cap.policy(p, "report") if hasattr(p, "exception") else {}

    def request():
        obj, out = p._call_json(msgs, max_output_tokens=max_out)
        if obj is None:
            return out

        def allowed(arr, space, typ):
            return (
                type(arr) == list
                and len(arr) == 2
                and all(type(i) == typ and i in space for i in arr)
                and len(set(arr)) == 2
            )

        if (
            type(obj) != dict
            or set(obj) != {"rounds", "notes"}
            or not allowed(obj["rounds"], range(r + 1), int)
            or not allowed(obj["notes"], NOTES, str)
        ):
            out.reason = "invalid_output"
            out.detail = "报告未通过证据校验。"
            out.status = "fallback"
        else:
            out.intent = obj
        return out

    key = payload_digest([x, b, r, report["evidence"], p.model, "report"])
    picked = metered(
        db,
        x,
        b,
        r,
        "report",
        None,
        key,
        p,
        (input_bound(msgs), payload_digest(msgs), msgs),
        request,
    )
    return dict(
        kind="analysis",
        provider=p.vendor,
        model=p.model,
        thinking_policy=report_spec.get("thinking_policy"),
        thinking_effort=report_spec.get("thinking_effort"),
        evidence=report["evidence"],
        task=key,
        rounds=picked["rounds"],
        notes=[NOTES[k] for k in picked["notes"]],
    )
