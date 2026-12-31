"""Local owner export. Materialize the committed lineage in one SQLite read snapshot."""

import io, json, csv, hashlib, secrets, zipfile, random, re
from collections import Counter
from . import society_data as sd
from education.fisherlab import outcomes, recovery
from education.fisherlab.queries import reconstruct_frame, lineage


def encode(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(x):
    return hashlib.sha256(x).hexdigest()


def safe(x):
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (dict, list)):
        x = encode(x)
    if isinstance(x, str):
        x = re.sub(r"sk-[A-Za-z0-9_-]{10,}", "[redacted]", x)
        if x.lstrip().startswith(("=", "+", "-", "@")) and not re.fullmatch(
            r"-\d+(\.\d+)?", x
        ):
            return "'" + x
    return x


base = "experiment_id branch_id "
fields = {
    "person_static": "population_source person_id panel_id alias community_id role age_band education occupation employment urban hukou gender marital bus_user rides care_need weekday_busy evening_free prior_need prior_time channel_pref action_pref cost_sensitivity digital_access verify_tendency expression_threshold peer_sensitivity has_docs has_assistance need time_access population_version",
    "person_round": "person_id round panel_id source_branch_id inherited community_id present aware aware_at received received_total expressed silent expressed_at attitude_bp trust_bp communication action service_state queued blocked_reason completed completed_at applied_at last_action last_stance_dir relay_count model_decision_count source mechanism_refs population_version build",
    "events": "event_id round source_branch_id inherited seq kind channel sender recipient source_event_id evidence logical_at committed_at",
    "receipts": "receipt_id round source_branch_id inherited seq event_id upstream_receipt_id sender recipient kind channel logical_at committed_at",
    "state_changes": "person_id round source_branch_id inherited seq field before after stage decision_id event_id committed_at",
    "decisions": "decision_id round source_branch_id inherited seq person_id communication action source constraints contributions mechanism_refs receipt_ids reply_to status returned_at committed_at",
    "round_metrics": "round source_branch_id inherited metric value numerator denominator scope committed_at",
    "survey_items": "survey_id version round source_branch_id inherited item_id type binding options label anonymous",
    "survey_responses": "survey_id version answer_key item_id value missing_reason skip_reason disposition inclusion_probability weight source",
    "survey_options": "survey_id version answer_key item_id option_no option",
    "interview_threads": "thread_id person_id round snapshot_digest",
    "interview_turns": "thread_id turn_no person_id round question answer source status provider model stance unknown rationale evidence_ids outbound sources created_at",
    "text": "event_id body",
}
fields["person_round"] += (
    " experiment_seed run_id assignment treated post exposure contaminated theory_version mode provider model y missing_reason "
    + " ".join("y_" + k for k in outcomes.SPEC)
)
fields["survey_responses"] += " person_id round"
keys = dict(
    interview_threads="thread_id",
    interview_turns="thread_id turn_no",
    person_static="person_id",
    person_round="person_id round",
    events="event_id",
    receipts="receipt_id",
    state_changes="round seq",
    decisions="decision_id",
    round_metrics="round metric",
    survey_items="survey_id version item_id",
    survey_responses="survey_id version answer_key item_id",
    survey_options="survey_id version answer_key item_id option_no",
    text="event_id",
)
definition = dict(
    person_id="实验内合成居民编号",
    branch_id="所选分支",
    source_branch_id="实际提交分支",
    inherited="继承自祖先",
    panel_id="所选实验及分支内的数值面板号",
    round="已提交时点，0 为基线",
    received="本轮实际收件含服务",
    received_total="累计实际收件含服务",
    aware="截至本轮知晓",
    expressed="当轮公开表达",
    silent="当轮沉默",
    attitude_bp="私下态度",
    trust_bp="动态信任",
    seq="轮内逻辑排序，阶段内按稳定键排列",
    logical_at="模拟轮次及阶段",
    committed_at="数据库提交记录时间",
    returned_at="任务结果入账时间，非传播顺序",
    answer_key="包内匿名随机答卷键",
    before="上一阶段值",
    after="本阶段值",
    weight="入样概率倒数",
    population_version="合成人口分布版本",
    source="作答或决策来源",
    mechanism_refs="引擎保存的机制引用",
)


class Table:
    def __init__(self, name, modern=False):
        self.name = name
        self.columns = (base + fields[name]).split()
        if modern and name == "person_round":
            self.columns.extend(sd.COLUMNS)
        if modern and name == "interview_turns":
            self.columns.extend(["cue", "live", "effective", "task"])
        self.keys = (base + keys[name]).split()
        self.file = io.StringIO(newline="")
        self.writer = csv.writer(self.file)
        self.writer.writerow(self.columns)
        self.seen = set()

    def add(self, row):
        key = tuple(row.get(k) for k in self.keys)
        if any(x is None or x == "" for x in key) or key in self.seen:
            raise ValueError("invalid key " + self.name + str(key))
        self.seen.add(key)
        self.writer.writerow([safe(row.get(k)) for k in self.columns])


def bundle(
    c,
    exp,
    branch,
    *,
    full=True,
    text=False,
    cutoff=None,
    interview=False,
    person=None,
    at=None,
):
    if not c.in_transaction:
        c.execute("BEGIN")
    row = c.execute(
        "select * from fl_worlds where experiment_id=? and branch_id=?", (exp, branch)
    ).fetchone()
    latest = row["head_round"]
    head = latest if cutoff is None else cutoff
    if type(head) != int or not 0 <= head <= latest:
        raise ValueError("invalid cutoff")
    cfg = json.loads(row["locked_config_json"])
    study = cfg.get("research") or outcomes.contract(cfg)
    extra = {}
    if c.execute("select 1 from sqlite_master where name='lab_config'").fetchone():
        extra = json.loads(
            (
                c.execute(
                    "select settings from lab_config where exp=?", (exp,)
                ).fetchone()
                or ["{}"]
            )[0]
        )
    incomplete = bool(
        head == latest
        and c.execute(
            "select 1 from fl_plans where experiment_id=? and branch_id=? and round>? and status!='committed'",
            (exp, branch, latest),
        ).fetchone()
    )
    chain = list(lineage(c, exp, branch, head))
    branches = dict(reversed(chain))
    start = 0 if full or len(chain) == 1 else chain[1][1] + 1
    tables = {
        k: Table(k, "world_plan" in cfg)
        for k in fields
        if (text or k != "text") and (interview or not k.startswith("interview_"))
    }
    common = dict(experiment_id=exp, branch_id=branch)

    def add(name, **data):
        tables[name].add(dict(common, **data))

    events = set()
    receipts = set()
    references = set()
    rc_refs = set()
    totals = Counter()
    previous = {}
    models = set()
    f = reconstruct_frame(c, exp, chain[-1][0], 0)
    version = f["population_audit"].get("version", "baseline-v31")
    extra34 = sd.Evidence(f) if "social" in f else None
    baseline = f["states"]
    private = f["population_audit"].get("source") == "CSS2023_RECORDS"
    panels = {}
    for p in f["profiles"]:
        pid = p["id"]
        number = int(sha(encode([exp, branch, pid]).encode())[:13], 16)
        panels[pid] = number
        add(
            "person_static",
            **dict(
                {
                    k: v
                    for k, v in p.items()
                    if not private
                    or k
                    not in "age_band education occupation employment urban hukou gender marital income_band".split()
                },
                person_id=pid,
                panel_id=number,
                population_version=version,
                population_source=extra.get(
                    "source_id",
                    {
                        "css": "CSS2023_CALIBRATED",
                        "CSS2023_RECORDS": "CSS2023_RECORDS",
                    }.get(f["population_audit"].get("source"), "SYNTHETIC"),
                ),
            ),
        )
    assert len(set(panels.values())) == len(panels)
    for r in range(head + 1):
        src = next(k for k, cap in branches.items() if cap >= r)
        args = exp, src, r
        if r:
            f = reconstruct_frame(c, *args)
        if r < start:
            previous = f["states"]
            totals.update(
                z[0]
                for z in c.execute(
                    "select recipient_id from fl_receipts where experiment_id=? and branch_id=? and round=?",
                    args,
                )
            )
            continue
        ts = c.execute(
            "select created_at from fl_round_deltas where experiment_id=? and branch_id=? and round=?",
            args,
        ).fetchone()
        stamp = (
            ts[0]
            if ts
            else c.execute(
                "select created_at from fl_worlds where experiment_id=? and branch_id=?",
                (exp, src),
            ).fetchone()[0]
            if not r
            else None
        )
        common.update(
            round=r, source_branch_id=src, inherited=src != branch, committed_at=stamp
        )

        def rows(table, order):
            return c.execute(
                f"select * from fl_{table} where experiment_id=? and branch_id=? and round=? order by {order}",
                args,
            )

        choices = {
            x["person_id"]: json.loads(x["choice_json"])
            for x in rows("choices", "person_id")
        }
        jobs = {
            x["person_id"]: x
            for x in rows("jobs", "person_id")
            if x["task_kind"] == "decision" and x["status"] == "APPLIED"
        }
        models.update(
            (x["origin"], x["model"], x["actual_model"]) for x in jobs.values()
        )
        ev = {
            x["event_id"]: dict(x)
            for x in rows("events", "event_id")
            if x["event_id"] not in events
            and not (
                re.match(r"ev-r\d+-", x["event_id"])
                and int(x["event_id"].split("-")[1][1:]) < r
            )
        }
        inbox = list(rows("receipts", "receipt_id"))
        if extra34:
            extra34.append(f, choices, [dict(v) for v in inbox], r, text)
        per = Counter()
        delivered = {}
        service = {}
        for rec in inbox:
            group = service if rec["channel"] == "service" else delivered
            group.setdefault(rec["recipient_id"], []).append(rec["event_id"])

        for x in inbox:
            if x["channel"] == "service" and x["event_id"] not in ev:
                ev[x["event_id"]] = dict(x, target_id=x["recipient_id"], derived=True)
        for i, (eid, x) in enumerate(ev.items(), 1):
            events.add(eid)
            dec = choices.get(x["source_id"], {})
            parent = dec.get("reply_to")
            if parent:
                references.add(parent)
            phase = (
                1 if x["source_id"] == "institution" else 5 if x.get("derived") else 4
            )
            add(
                "events",
                event_id=eid,
                seq=phase * 100000 + i,
                kind=x["kind"],
                channel=x.get("channel", "institution" if phase == 1 else "public"),
                sender=x["source_id"],
                recipient=x["target_id"],
                source_event_id=parent,
                evidence="service_receipt" if x.get("derived") else "event",
                logical_at=f"{r}.{phase}",
            )
            if text:
                add("text", event_id=eid, body=x["text"])
        for i, x in enumerate(inbox, 1):
            pid = x["recipient_id"]
            per[pid] += 1
            totals[pid] += 1
            references.add(x["event_id"])
            receipts.add(x["receipt_id"])
            if x["upstream_receipt_id"]:
                rc_refs.add(x["upstream_receipt_id"])
            phase = 6 if x["channel"] == "service" else 2
            add(
                "receipts",
                seq=phase * 100000 + i,
                receipt_id=x["receipt_id"],
                event_id=x["event_id"],
                sender=x["source_id"],
                recipient=pid,
                kind=x["kind"],
                channel=x["channel"],
                upstream_receipt_id=x["upstream_receipt_id"],
                logical_at=f"{r}.{phase}",
            )
        queue = set(f["queue"])
        delta = Counter()
        for i, p in enumerate(f["profiles"], 1):
            pid = p["id"]
            st = f["states"][pid]
            d = choices.get(pid, {})
            action = d.get("chosen", {})
            comm = action.get("communication")
            refs = d.get("mechanism_refs")
            obs = outcomes.observation(study, pid, r, st, d, baseline[pid])
            if extra34:
                obs.update(sd.cols(f, pid, d, extra34.exposed))
            add(
                "person_round",
                **dict(
                    st,
                    **obs,
                    experiment_seed=row["seed"],
                    run_id=exp + "/" + branch,
                    theory_version=f["policy_digest"],
                    mode=row["mode"],
                    provider=jobs[pid]["origin"] if pid in jobs else None,
                    model=jobs[pid]["actual_model"] if pid in jobs else None,
                    person_id=pid,
                    panel_id=panels[pid],
                    community_id=p["community_id"],
                    present=1,
                    aware=st["aware_at"] is not None,
                    received=per[pid],
                    received_total=totals[pid],
                    expressed=comm != "silent" if comm else None,
                    silent=comm == "silent" if comm else None,
                    communication=comm,
                    action=action.get("service_action"),
                    queued=pid in queue,
                    completed=st["completed_at"] is not None,
                    source=d.get("source"),
                    mechanism_refs=refs,
                    population_version=version,
                    build=row["engine_build_id"],
                ),
            )
            if d:
                rc_refs.update(d.get("relevant_receipt_ids") or [])
                add(
                    "decisions",
                    seq=300000 + i,
                    decision_id=d["decision_id"],
                    person_id=pid,
                    communication=comm,
                    action=action["service_action"],
                    source=d["source"],
                    constraints=d.get("constraint_codes"),
                    contributions=d.get("contributions"),
                    mechanism_refs=refs,
                    receipt_ids=d.get("relevant_receipt_ids"),
                    reply_to=d.get("reply_to"),
                    status="committed",
                    returned_at=jobs[pid]["updated_at"] if pid in jobs else None,
                )
            if r:
                before = previous[pid]
                for phase, label, target in [
                    (2, "before_decision", d.get("before", {})),
                    (4, "after_decision", d.get("after", {})),
                    (7, "round_end", st),
                ]:
                    for field, value in sorted(target.items()):
                        if before.get(field) == value:
                            continue
                        delta[phase] += 1
                        evs = (
                            delivered.get(pid, [])
                            if field == "aware_at"
                            else service.get(pid, [])
                            if field
                            in (
                                "service_state",
                                "applied_at",
                                "completed_at",
                                "blocked_reason",
                            )
                            else []
                        )
                        add(
                            "state_changes",
                            event_id=evs[0] if len(evs) == 1 else None,
                            seq=phase * 100000 + 30000 + delta[phase],
                            person_id=pid,
                            field=field,
                            before=before.get(field),
                            after=value,
                            stage=label,
                            decision_id=d.get("decision_id") if phase == 4 else None,
                        )
                    before = dict(before, **target)
        previous = f["states"]
        for name, val in f["metrics"].items():
            if name == "round":
                continue
            num = (
                f["metrics"].get(name.replace("_rate_bp", "_n"))
                if name.endswith("_rate_bp")
                else val
                if name.endswith("_n")
                else None
            )
            add(
                "round_metrics",
                metric=name,
                value=val,
                numerator=num,
                denominator=len(panels) if num is not None else None,
                scope="population_end",
            )
        for sv in rows("surveys", "survey_id"):
            if sv["status"] == "draft":
                continue
            q = json.loads(sv["questionnaire_json"])
            sid = sv["survey_id"]
            baseq = dict(survey_id=sid, version=sv["version"])
            for it in q["items"]:
                add(
                    "survey_items",
                    **baseq,
                    item_id=it["item_id"],
                    type=it["type"],
                    options=it["options"],
                    binding=it.get("binding"),
                    label=it["prompt"],
                    anonymous=q.get("anonymous", True),
                )
            invites = list(
                c.execute("select * from fl_survey_invites where survey_id=?", (sid,))
            )
            random.SystemRandom().shuffle(invites)
            for inv in invites:
                anon = secrets.token_hex(12)
                prob = inv["inclusion_prob"]
                ans = {
                    a["item_id"]: a
                    for a in c.execute(
                        "select * from fl_survey_answers where survey_id=? and person_id=?",
                        (sid, inv["person_id"]),
                    )
                }
                for it in q["items"]:
                    k = it["item_id"]
                    a = ans.get(k, {})
                    a = dict(a)
                    value = json.loads(a.get("value_json") or "null")
                    key = dict(
                        baseq,
                        answer_key=anon,
                        item_id=k,
                        person_id=None
                        if q.get("anonymous", True)
                        else inv["person_id"],
                    )
                    if isinstance(value, list):
                        for j, z in enumerate(value, 1):
                            add("survey_options", **key, option_no=j, option=z)
                        value = None
                    add(
                        "survey_responses",
                        **key,
                        value=value if it["type"] != "open_text" or text else None,
                        disposition=inv["status"],
                        inclusion_probability=prob,
                        weight=1 / prob if prob else None,
                        source=inv["source"],
                        missing_reason=a.get("missing_reason"),
                        skip_reason=a.get("skip_reason"),
                    )
    transcript = ["# FisherLab · 虚拟访谈（非真实调查）"]
    if interview:
        for th in c.execute(
            "select * from fl_interview_threads where experiment_id=? and branch_id=? and cutoff_round between ? and ? order by person_id,cutoff_round",
            (exp, branch, start, head),
        ):
            pid = th["person_id"]
            rd = th["cutoff_round"]
            tid = th["thread_id"]
            if (person and pid != person) or (at is not None and rd != at):
                continue
            ident = dict(thread_id=tid, person_id=pid, round=rd)
            add("interview_threads", **ident, snapshot_digest=th["snapshot_digest"])
            for turn in c.execute(
                "select * from fl_interview_turns where thread_id=? order by turn_no",
                (tid,),
            ):
                facts = json.loads(turn["facts_json"])
                add(
                    "interview_turns",
                    **ident,
                    **{
                        k: turn[k]
                        for k in (
                            "turn_no",
                            "question",
                            "answer",
                            "source",
                            "created_at",
                        )
                    },
                    evidence_ids=turn["evidence_ids_json"],
                    status="validated",
                    **{
                        k: facts.get(k)
                        for k in (
                            "cue",
                            "live",
                            "effective",
                            "task",
                            "provider",
                            "model",
                            "stance",
                            "unknown",
                            "rationale",
                            "outbound",
                            "sources",
                        )
                    },
                )
                transcript.append(
                    f"## {pid} · {branch} · 第 {rd} 轮 · {turn['turn_no']} · {'实时干预' if facts.get('live') else '历史观察'} {facts.get('cue', '')}\n\n问　{turn['question']}\n\n答　{turn['answer']}\n\n{turn['source']} · {turn['evidence_ids_json']}"
                )
    missing = references - events
    if start:
        for br, cap in branches.items():
            for tn in ("events", "receipts"):
                missing.difference_update(
                    z[0]
                    for z in c.execute(
                        f"select event_id from fl_{tn} where experiment_id=? and branch_id=? and round<=?",
                        (exp, br, min(cap, start - 1)),
                    )
                )
    expected = len(panels) * max(0, head - start + 1)
    if (
        len(tables["person_round"].seen) != expected
        or missing
        or (full and rc_refs - receipts)
    ):
        raise ValueError("incomplete committed history")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
        dictionary = io.StringIO(newline="")
        dw = csv.writer(dictionary)
        dw.writerow(["table_name", "field", "type", "unit", "definition", "null"])
        specs = {}
        checks = {}
        for name, table in tables.items():
            meta = {}
            for col in table.columns:
                unit = (
                    "bp"
                    if col.endswith("_bp")
                    else "轮"
                    if col == "round"
                    or col in ("aware_at", "expressed_at", "applied_at", "completed_at")
                    else ""
                )
                numeric = (
                    col
                    in "experiment_seed treated post exposure contaminated turn_no outbound sources unknown".split()
                    or bool(unit)
                    or col
                    in "panel_id present aware queued completed inherited silent expressed received received_total round seq version option_no anonymous".split()
                )
                dtype = (
                    "integer"
                    if numeric
                    else "decimal"
                    if col == "y"
                    or col.startswith("y_")
                    or col in ("weight", "inclusion_probability")
                    else "string"
                )
                title = sd.COLUMNS.get(col) or definition.get(
                    col, col.replace("_", " ")
                )
                dw.writerow([name, col, dtype, unit, title, "empty_cell_is_null"])
                meta[col] = dict(definition=title, unit=unit or None)
            specs[name] = dict(
                file_token="RUNTIME_STAGE_TOKEN",
                name="FisherLab " + name,
                data_layer="D1",
                access_tier="A0",
                synthetic=True,
                grain="panel",
                key_spec=dict(key_fields=table.keys),
                columns_meta=meta,
                source_note="FisherLab 合成实验，仅供本地授权研究，不能用于真实个体或政策推断。",
            )
            data = table.file.getvalue().encode()
            checks[name] = dict(rows=len(table.seen), sha256=sha(data), key=table.keys)
            z.writestr(name + ".csv", data)
        artifacts = {}

        def emit(name, body):
            content = body.encode("utf8")
            artifacts[name] = sha(content)
            z.writestr(name, content)

        if extra34:
            extra34.export(emit, c, f, exp, branch, head, interview, person, at)
        emit("dictionary.csv", dictionary.getvalue())
        if interview:
            emit("interviews.md", "\n\n".join(transcript))
        emit(
            "research.json",
            encode(
                dict(
                    plan=study,
                    policy=f["policy"],
                    mechanisms=f["locked_plan"],
                    settings=extra,
                    network=cfg["network_kind"],
                    population_source=f["population_audit"].get("source"),
                    raw_data_exported=False,
                )
            ),
        )
        attempts = []
        for br, cap in chain:
            for item in recovery.ledger(c, exp, br):
                if item["round"] < start or item["round"] > cap:
                    continue
                if item["task_kind"] == "survey":
                    item["person_id"] = None
                    item["task_id"] = sha(item["task_id"].encode())
                    for k in ("pid", "slot"):
                        item["meta"].pop(k, None)
                attempts.append(item)
        emit("attempts.json", encode(attempts))
        emit(
            "proofs.json",
            encode(
                [
                    dict(a)
                    for br, cap in chain
                    for a in c.execute(
                        "select branch_id,round,stage,plan_digest,verified,manifest_hash,json_extract(output_json,'$.input_hash') input_hash,json_extract(output_json,'$.output_hash') output_hash from fl_proofs where experiment_id=? and branch_id=? and round between ? and ? order by round,stage",
                        (exp, br, start, cap),
                    )
                ]
            ),
        )
        if head == latest:
            emit(
                "budget.json",
                encode(
                    [
                        dict(a)
                        for a in c.execute(
                            "select * from fl_cash_versions where experiment_id=? order by version",
                            (exp,),
                        )
                    ]
                ),
            )
        if incomplete:
            emit(
                "incomplete.json",
                encode(
                    [
                        dict(a)
                        for a in c.execute(
                            "select person_id,model,status,reason_code,reserved_micro_cny from fl_jobs where experiment_id=? and branch_id=? and round=? and task_kind='decision'",
                            (exp, branch, head + 1),
                        )
                    ]
                ),
            )
        if c.execute("select 1 from sqlite_master where name='lab_results'").fetchone():
            emit(
                "analyses.json",
                encode(
                    [
                        json.loads(x[0])
                        for x in c.execute(
                            "select data from lab_results where exp=? and branch=? and r between ? and ? and kind in ('analysis','repeats')",
                            (exp, branch, start, head),
                        )
                    ]
                ),
            )
        emit(
            "import.do",
            """version 18
clear
set more off
import delimited using "person_round.csv", clear varnames(1) encoding(utf8) bindquote(strict) asdouble
isid experiment_id branch_id person_id round
isid panel_id round
xtset panel_id round
save "virtual_panel.dta", replace
collapse (count) n=panel_id (sum) aware expressed completed (mean) y, by(round)
list, noobs
export delimited using "recomputed.csv", replace
""",
        )
        z.writestr("argoism_import.json", encode(specs["person_round"]))
        z.writestr("table_templates.json", encode(specs))
        z.writestr(
            "manifest.json",
            encode(
                dict(
                    synthetic=True,
                    format="FL33.2",
                    artifacts=artifacts,
                    latest_committed=latest,
                    cutoff="latest" if cutoff is None else "view",
                    incomplete=incomplete,
                    pending_round=latest + 1 if incomplete else None,
                    design_hash=study["digest"],
                    private_background=private,
                    experiment_id=exp,
                    branch_id=branch,
                    ancestor_caps=chain,
                    first_round=start,
                    head=head,
                    build=row["engine_build_id"],
                    seed=row["seed"],
                    population_version=version,
                    population_hash=f["population_hash"],
                    models=sorted(models, key=str),
                    mechanisms=[
                        {k: m.get(k) for k in ("id", "version", "digest")}
                        for m in f["locked_plan"]
                    ],
                    checks=checks,
                    duplicate_keys=0,
                    missing_events=len(missing),
                    external_receipt_refs=len(rc_refs - receipts),
                    missing_rows=0,
                )
            ),
        )
        z.writestr(
            "README.md",
            """FisherLab 本地合成研究数据。请勿据此外推真实政策效果。按 UTF-8 逐表导入，暂存后替换模板 file_token。Argoism 使用 D1 / A0，不自动识别整包。仅限本人授权空间。
第 0 轮为基线，尚无动作。空值表示未发生、未知或不适用，结合 aware、disposition、missing_reason、skip_reason 解读。0 为实际零，1 表示是。匿名键每包重新生成。多选见 survey_options，未选配文本时省略开放答案。
以 panel_id 和 round 设面板。按轮、seq 重放。1 机构发布，2 收件与决策前快照，3 冻结决策，4 表达及决策后快照，5–6 办理事件与回执，7 轮末差分。阶段内逻辑顺序不代表真实先后或因果。无逐事件依据的变化仅为快照差，不填归因。returned_at 为任务记账时间。截断祖先时历史引用可在完整包中查找。""",
        )
    return buf.getvalue()
