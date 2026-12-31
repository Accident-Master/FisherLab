"""Frozen pre-event-profile V3.4 dynamics for already registered worlds only.

These five functions are the pre-upgrade implementation. In particular the
serialized views are inputs to plan_digest and cannot be migrated in place.
Shared proposal prompts and validation still run in social.py.
"""
V = "society-34.1"
from .social import Counter, adjust, clip, defaultdict, digest, draw, environment, events, fit_policy, json, need, normalize_policy, resident_context


def touch(edge):
    return min(10000, 1000 + edge["fam"] * 4 // 10 + edge["trust"] // 2)


def stage(frame, r):
    s = frame["social"]
    p = s["plan"]
    seed = p["seed"]
    ties = s["ties"]
    active = r >= p["at"]
    # Engine sees an effective sparse graph. Only authorized messages cross this boundary.
    adj = {
        i: [j for j in a if draw(seed, r, i, j, "contact") < touch(ties[j][i])]
        for i, a in ties.items()
    }
    rev = {i: [] for i in ties}
    for i in adj:
        for j in adj[i]:
            rev[j].append(i)
    net = dict(frame["network"], out_adj=adj, in_adj=rev)
    msgs = [
        m
        for m in frame["pending_messages"]
        if not m.get("target_id")
        or m["target_id"] in adj[m["sender_id"]]
        or m["target_id"] == "institution"
    ]
    ps = [dict(a) for a in frame["profiles"]]
    if active:
        for a in ps:
            if "prior_need" in a:
                fit_policy(a, frame["policy"])
    f = dict(
        frame,
        network=net,
        profiles=ps,
        pending_messages=msgs,
        locked_plan=frame["locked_plan"] if active else [],
    )
    if r == p["at"]:
        for card in p["cards"]:
            if card["id"] == "zealot" and card.get("enabled", True):
                params = card.get("params", {})
                states = f["states"] = {i: dict(st) for i, st in f["states"].items()}
                for i in events.deterministic_shuffle(
                    sorted(states), seed, "zealot_v1", 0
                )[: len(ps) * params.get("share", 1000) // 10000]:
                    states[i].update(
                        fixed_stance=True,
                        attitude_bp=1500 if params.get("against") else 8500,
                    )
    if not active:
        f["policy"] = normalize_policy(
            dict(title="日常", text="共享生活空间", target_action="日常"), len(ps)
        )
    return f


def freeze(conn, x, b, frame, engine, roster, r):
    s = frame["social"]
    env = environment(frame, r)
    daily = defaultdict(list)
    policy = defaultdict(list)
    for v in engine["deliveries"]:
        policy[v["recipient_id"]].append(v)
    for a in s["pending"]:
        i = a["sender"]
        j = a["target"]
        if j in frame["network"]["out_adj"][i] and len(daily[j]) < 4:
            daily[j].append(a)
    live = defaultdict(list)
    for row in conn.execute(
        "SELECT data FROM lab_results WHERE exp=? AND branch=? AND kind='live34' AND r=? ORDER BY rowid",
        (x, b, r),
    ):
        a = json.loads(row[0])
        live[a["person"]].append(a)
    need(
        all(len(turns) <= 6 for turns in live.values()),
        "每轮每人最多接收六条实时访谈提示",
    )
    bank = {}
    for prof in frame["profiles"]:
        i = prof["id"]
        st = frame["states"][i]
        g = prof["community_id"]
        menu = engine["eligible_actions"][i]
        inbox = policy.get(i, [])
        aware = menu["is_aware"]
        task = dict(
            run=s["stream"],
            round=r,
            person_id=i,
            environment=env[g],
            daily=daily.get(i, []),
            aware=aware,
            policy=frame["policy"]["text"][:600] if aware else None,
            action=frame["policy"]["target_action"] if aware else None,
            incoming=[
                dict(
                    id=a["receipt_id"],
                    sender=a["source_id"],
                    text=a["text"][:240],
                    signal=a.get("stance_dir", 0),
                )
                for a in inbox
            ],
            private=st["attitude_bp"],
            trust=st["trust_bp"],
            service=st["service_state"],
            role=resident_context(prof, st)["constraint"],
            background={
                k: prof.get(k)
                for k in ("age_band", "role", "occupation", "urban")
                if prof.get(k)
            },
            contacts={
                j: [v["fam"], v["trust"]]
                for j, v in sorted(
                    s["ties"][i].items(), key=lambda a: (-a[1]["fam"], a[0])
                )[:16]
            },
            allowed=menu["allowed_comm"],
            service_menu=menu["allowed_service"],
            targets=menu["allowed_targets"][:20],
            memory=(s["mem"].get(i, []) + live.get(i, []))[-6:],
            interventions=[a["id"] for a in live.get(i, [])],
        )
        bank[i] = task
    return dict(
        environment=env,
        bank=bank,
        roster=roster,
        live=dict(live),
        deferred=engine.get("deferred_deliveries", []),
    )


def daily_choice(t, seed):
    i = t["person_id"]
    r = t["round"]
    a = t["daily"]
    e = t["environment"]
    dst = a[0]["sender"] if a else None
    ids = sorted(t["contacts"])
    act = "silent"
    text = ""
    topic = e["topic"]
    ev = []
    if ids and draw(seed, i, r, "speech") < (7400 if a else 3100):
        dst = dst if dst in ids else ids[draw(seed, i, r, "target") % len(ids)]
        topic = a[0]["topic"] if a else topic
        act = (
            ("reply", "challenge", "relay")[draw(i, r, seed, "choice") % 3]
            if a
            else ("ask" if draw(i, r) < 5000 else "chat")
        )
        ev = [a[0]["id"] if a else e["id"]]
        text = {
            "reply": "这个问题我也遇到过。",
            "challenge": "我的感受不太一样。",
            "relay": "刚才有人提到了这件事。",
            "ask": "最近有什么变化吗？",
            "chat": "想听听身边人的经验。",
        }[act]
    return dict(
        topic="daily",
        subject=topic,
        action=act,
        target=dst if act != "silent" else "",
        text=text,
        evidence=ev,
        service="none",
        private=t["private"],
        reason="基于可见收件与日常机会抽签",
        signal=0,
        relation=0,
        run=t["run"],
        round=r,
        person_id=i,
    )


def finalize(frame, views, cdata, proposals, r, original):
    from wfl_engine.fisherlab.dynamics import evolve

    nxt = cdata["next_frame"]
    ds = cdata["delta"]
    states = nxt["states"]
    s = frame["social"]
    p = s["plan"]
    seed = p["seed"]
    ties = {i: dict(a) for i, a in s["ties"].items()}
    rank = {i: dict(v) for i, v in s["rank"].items()}
    log = dict(
        round=r,
        deferred=views["deferred"],
        environment=list(views["environment"].values()),
        announcement=r == p["at"],
        daily=[],
        delivered=[],
        changes=[],
        exposure={},
        peer={},
        slots=views["roster"],
        inputs={},
    )
    pending = []
    mem = {}
    circles = p["circles"]
    touched = defaultdict(set)
    replies = Counter()
    cross = defaultdict(set)
    deny = Counter()

    def contact(i, j, event, act, source, decision=0):
        if j not in ties[i]:
            return
        old = ties[i][j]
        new = adjust(old, act, decision)
        ties[i][j] = new
        log["changes"].append(
            dict(
                person=i,
                other=j,
                event=event,
                action=act,
                before=old,
                after=new,
                source=source,
                version=V,
            )
        )

    def receive(i, j, event, act):
        touched[i].add(j)
        if circles[i][0] != circles[j][0]:
            cross[i].add(circles[j][0])
        contact(j, i, event, act, "delivery")

    for msg in cdata["receipts"]:
        if msg["channel"] == "service":
            continue
        i = msg["source_id"]
        j = msg["recipient_id"]
        if i != "institution":
            receive(i, j, msg["receipt_id"], msg["kind"])
        states[j]["policy_parent"] = msg["receipt_id"]
        if states[j]["aware_at"] == r:
            log["exposure"].setdefault(
                j,
                dict(
                    event=msg["event_id"],
                    receipt=msg["receipt_id"],
                    sender=i,
                    parent=msg.get("upstream_receipt_id"),
                    card=p["policy_digest"],
                    source="direct" if i == "institution" else "indirect",
                    phase=2,
                    measure=7,
                    criterion="附政策卡到达并展示",
                ),
            )
    for d in cdata["decisions"]:
        i = d["person_id"]
        t = views["bank"][i]
        st = states[i]
        old = frame["states"][i]
        ch = d["chosen"]
        entry = proposals.get(i)
        proposal = (entry or {}).get("proposal")
        inbox = t["daily"]
        private = st["attitude_bp"]
        for a in inbox:
            j = a["sender"]
            receive(j, i, a["id"], a["action"])
            log["delivered"].append(dict(a, received=r))
            if frame["states"][j]["aware_at"] is not None:
                log["peer"].setdefault(i, []).append(a["id"])
        a = proposal if proposal else None
        if (
            a is None
            and not entry
            and ch["communication"] == "silent"
            and ch["service_action"] == "none"
        ):
            a = daily_choice(t, seed)
        if not proposal:
            d["rule_proposal"] = a or dict(
                run=t["run"],
                person_id=i,
                round=r,
                topic="policy",
                subject="policy",
                action=ch["communication"],
                target=ch["target_id"],
                text=ch["text"],
                evidence=ch["evidence_ids"],
                service=ch["service_action"],
                private=private,
                reason=ch["reason_code"],
                signal=st["last_stance_dir"] if ch["communication"] != "silent" else 0,
                relation=0,
            )
        if a and a["topic"] == "daily" and a["action"] != "silent":
            event = dict(
                id=f"life-{r}-{i}",
                sender=i,
                target=a["target"],
                topic=a["subject"],
                action=a["action"],
                text=a["text"],
                signal=a["signal"],
                source=d["source"],
                round=r,
                parent=a["evidence"][0] if a["evidence"] else None,
            )
            pending.append(event)
            log["daily"].append(event)
            d["daily"] = event
            st["last_action"] = "daily:" + a["action"]
        if a and a["target"] in ties[i] and a["action"] != "silent":
            j = a["target"]
            contact(i, j, d["decision_id"], a["action"], d["source"], a["relation"])
            if a["action"] in ("reply", "challenge"):
                replies[j] += 1
                deny[j] += int(a["action"] == "challenge")
        elif ch["communication"] == "reply" and ch["target_id"] in ties[i]:
            replies[ch["target_id"]] += 1
        # Daily exchanges change general trust, never imply policy knowledge.
        if inbox:
            st["trust_bp"] = clip(
                old["trust_bp"]
                + sum(-35 if m["action"] == "challenge" else 12 for m in inbox)
            )
        if proposal:
            d["proposal"] = a
            if a["private"] is not None:
                private = a["private"]
                if d.get("private_input"):
                    arg = d["private_input"]
                    arg["base"] = private - arg["prior"]
                    private = evolve(**arg)
            else:
                private = old["attitude_bp"]
        elif t["incoming"]:
            # Received policy signals are weighted by pre-round directed trust.
            extra = sum(
                int(m["signal"])
                * (s["ties"][i].get(m["sender"], {}).get("trust", 5000) - 5000)
                // 100
                for m in t["incoming"]
            )
            if d.get("private_input"):
                arg = d["private_input"]
                arg["base"] += extra
                private = evolve(**arg)
            else:
                private = clip(private + extra)
        if not proposal and not st.get("fixed_stance") and not t["aware"]:
            private = clip(
                old["attitude_bp"]
                + sum(
                    m["signal"] * (s["ties"][i][m["sender"]]["trust"] // 200)
                    for m in inbox
                )
            )
        if st.get("fixed_stance"):
            private = old["attitude_bp"]
        if d.get("private_input") and private != evolve(**d["private_input"]):
            d["private_input"]["base"] = private - d["private_input"]["prior"]
            private = evolve(**d["private_input"])
        d["before"]["attitude_bp"] = original["states"][i]["attitude_bp"]
        if d.get("private_input"):
            arg = d["private_input"]
            for move in d["contributions"]:
                if move["channel"] == "private":
                    move["delta"] = (
                        private - clip(arg["prior"] + arg["base"])
                        if (move["id"] == "zealot") == bool(arg["fixed"])
                        else 0
                    )
        st["private_observed"] = not (
            d.get("source") == "rule_fallback"
            or proposal
            and proposal["private"] is None
        )
        if d.get("rule_proposal"):
            d["rule_proposal"]["private"] = private
        rank[i]["turn"] = private - original["states"][i]["attitude_bp"]
        st["attitude_bp"] = private
        d["after"]["attitude_bp"] = private
        ds["state_diffs"][i] = {
            k: v for k, v in st.items() if original["states"][i].get(k) != v
        }
        if i in log["slots"]:
            rank[i]["last"] = r
            rank[i]["uses"] += 1
            log["slots"][i].update(source=d["source"], task=d["decision_id"])
        d["social_input"] = dict(
            digest=digest(t),
            evidence=[m["id"] for m in inbox + t["incoming"]],
            live=t["interventions"],
            environment=t["environment"]["id"],
        )
        log["inputs"][i] = d["social_input"]
        mem[i] = (
            t["memory"]
            + [
                dict(
                    id=d["decision_id"],
                    round=r,
                    action=st["last_action"],
                    text=(d.get("daily") or ch)["text"][:100],
                )
            ]
        )[-6:]
    for msg in nxt["pending_messages"]:
        i = msg["sender_id"]
        if not msg.get("upstream_receipt_id"):
            msg["upstream_receipt_id"] = states[i].get("policy_parent")
        a = (proposals.get(i) or {}).get("proposal")
        if a:
            msg["stance_dir"] = states[i]["last_stance_dir"] = ds["state_diffs"][i][
                "last_stance_dir"
            ] = a["signal"]
    for i, m in rank.items():
        m.update(
            reach=len(touched[i]),
            respond=replies[i],
            bridge=len(cross[i]),
            dissent=deny[i],
        )
        trusted = sum(
            s["ties"][j].get(i, {}).get("trust", 0) // 500 for j in touched[i]
        )
        m["impact"] = clip(
            m["impact"] * 3 // 4
            + 100 * m["reach"]
            + 200 * m["respond"]
            + 300 * m["bridge"]
            - 150 * m["dissent"]
            + trusted
        )
    for d in cdata["decisions"]:
        d["network_impact"] = rank[d["person_id"]]["impact"]
    log["rank_rule"] = (
        "reach=不同送达对象，respond=回复或反驳，bridge=触及外圈数，dissent=反驳"
    )
    log["changed"] = sum(
        any(old.get(k) != states[i].get(k) for k in ("attitude_bp", "trust_bp"))
        for i, old in original["states"].items()
    )
    log["activity"] = len(pending) + len(nxt["pending_messages"])
    log["backlog"] = log["activity"] + len(nxt["queue"]) + len(views["deferred"])
    log["quiet"] = (
        not views["live"]
        and not s["log"].get("backlog", 0)
        and not any(
            (
                log["backlog"],
                log["changed"],
                log["delivered"],
                cdata["receipts"],
                s["log"].get("activity", 1),
                s["log"].get("changed", 1),
            )
        )
        and r >= p["at"]
    )
    social = dict(s, ties=ties, rank=rank, log=log, pending=pending, mem=mem)
    nxt["social"] = ds["social"] = social
    ds["pending_messages"] = nxt["pending_messages"]
    for data in (cdata, cdata["metrics"]):
        if "silent_model_n" in data:
            data["silent_model_n"] -= sum(m["sender"] in log["slots"] for m in pending)
    cdata["metrics"].update(
        daily_n=len(pending),
        active_n=log["activity"],
        backlog=log["backlog"],
        changed=log["changed"],
        quiet=log["quiet"],
        attitude_mean_bp=sum(st["attitude_bp"] for st in states.values())
        // len(states),
        trust_mean_bp=sum(st["trust_bp"] for st in states.values()) // len(states),
    )
    nxt["metrics"] = cdata["metrics"]
    cdata["next_digest"] = ds["next_digest"] = nxt["digest"] = digest(
        [frame["digest"], states, social, nxt["queue"], nxt["pending_messages"]]
    )
